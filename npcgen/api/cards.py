"""Character cards (.charx, .png) for other programs, and sending one to Altera."""
from .. import character_card, config as cfgmod, engines, fels_suite, gpu
from ..voice.lab_client import LabError
from .common import load_npc
from .core import ApiError, Raw, current_app, route
from .extension_host import check_npc


def _card_npc(npc_id):
    npc = check_npc(load_npc(npc_id))
    if not character_card.allowed(npc):
        raise ApiError(400, "Cards export characters from Forge's core settings. Open a character from a core setting and try again.")
    if not (npc.get("assets", {}).get("portrait") or {}).get("file"):
        raise ApiError(400, "Make a portrait for this character, then export its card.")
    return npc


@route("GET", "/api/npcs/([a-z0-9-]+)/card-options")
def card_options(q, body, npc_id):
    """Options for the card dialog: inbox availability and the saved Cast voice's sharing requirements."""
    npc = _card_npc(npc_id)
    selection = character_card.known_origin(character_card.voice_selection(npc)) or {}
    cast_voice = None
    if selection.get("identity_id"):
        consent = character_card.consent_for(selection) if character_card.needs_permission(selection) else None
        cast_voice = {"name": selection["name"], "consent_for": consent}
    return {"altera_inbox": character_card.inbox_ready(), "cast_voice": cast_voice}


def _free_gpu_for_voice_lab():
    """A CHARX card's Cast voice carries a line Voice Lab speaks for it. With One model at a time, NPC Forge keeps ComfyUI's
    models, and the GPU to itself, for gpu.unload_idle_seconds after a picture, and Voice Lab will not load a model meanwhile.
    So when no job is running NPC Forge lets go first, as it does before it sends speech to Voice Lab (docs/models.md)."""
    app = current_app()
    with app.jobs.lock:
        if app.jobs.current is not None or not app.jobs.queue.empty():
            return
    engines.release(app.comfy)
    gpu.release_comfy(app.comfy)


def _card_bytes(npc, form, *, include_voice=True, permission=False):
    if form == "charx" and include_voice and (character_card.voice_selection(npc) or {}).get("identity_id"):
        _free_gpu_for_voice_lab()
    try:
        return character_card.build(current_app().lib, npc, form, include_voice=include_voice, permission=permission)
    except LabError as error:
        raise ApiError(502, str(error)) from None
    except ValueError as error:
        raise ApiError(400, str(error)) from None


def _card_download(data, npc_id, form):
    mime = "image/png" if form == "png" else "application/zip"
    return Raw(data, mime, {"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{npc_id}.{form}"'})


@route("GET", r"/api/npcs/([a-z0-9-]+)/card\.(charx|png)", own_page_only=True)
def download_card(q, body, npc_id, form):
    """Download a CCv3 CHARX or PNG. Set voice=0 to omit the voice. GET never grants permission to include a person's recording."""
    npc = _card_npc(npc_id)
    return _card_download(_card_bytes(npc, form, include_voice=q.get("voice") != ["0"]), npc_id, form)


@route("POST", r"/api/npcs/([a-z0-9-]+)/card\.charx")
def export_card(q, body, npc_id):
    """Download CHARX or send it to Altera (send: true). include_voice defaults to true. permission: true requires consent_for from card-options."""
    npc = _card_npc(npc_id)
    for field in ("send", "include_voice", "permission"):
        if field in body and type(body[field]) is not bool:
            raise ApiError(400, f"{field} must be true or false.")
    send = body.get("send", False)
    if send and not character_card.inbox_ready():
        raise ApiError(409, "Altera's inbox is unavailable. Start Altera or download the CHARX card.")
    permission = body.get("permission", False)
    if permission:
        selection = character_card.voice_selection(npc)
        if not selection or body.get("consent_for") != character_card.consent_for(selection):
            raise ApiError(409, "The saved voice changed. Reopen Export character card and review the voice before sharing.")
    data = _card_bytes(npc, "charx", include_voice=body.get("include_voice", True), permission=permission)
    if not send:
        return _card_download(data, npc_id, "charx")
    try:
        if not character_card.inbox_ready():
            raise FileNotFoundError
        fels_suite.inbox_write("altera", cfgmod.APP_ID, f"{npc_id}.charx", data)
    except OSError:
        raise ApiError(409, "Altera's inbox could not accept the card. Start Altera or download the CHARX card.") from None
    return {"sent": True}
