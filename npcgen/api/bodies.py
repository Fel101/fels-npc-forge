"""A character's designed body and the scan of their face, which items are fitted to."""
from .. import bodymaker, facefit, facescan
from ..errors import NotFound
from .common import load_npc
from .core import ApiError, current_app, route


def scanned_face(npc_id):
    """The facefit.Scan of a character's face, or the API's answer that there is none yet."""
    try:
        scan = current_app().faces.load(npc_id)
    except NotFound:
        raise ApiError(404, f"No NPC with id {npc_id}") from None
    if scan is None:
        raise ApiError(409, "This character's face has not been scanned yet: find the face first")
    return facefit.Scan(scan)


@route("GET", "/api/npcs/([a-z0-9-]+)/body-3d")
def body_status(q, body, npc_id):
    """What the designed-body card needs for this character: whether the Body tab saved a body for it, the base that suits its gender, and what its
    3D model was designed from (or null)."""
    return bodymaker.status(current_app().lib, load_npc(npc_id))


@route("POST", "/api/npcs/([a-z0-9-]+)/body-3d/colours")
def body_colours(q, body, npc_id):
    """Put new colours on the garments a designed body wears without making the body again: body {"colours": {"shirt": "#3f6ba8", ...}} (only garments it wears). Both of the character's
    files get the new cloth and the card's picture is drawn again (a few seconds). Returns {"changed", "clothes", "preview"}. What the Items tab kept for this body is out of date afterwards."""
    load_npc(npc_id)
    app = current_app()
    if any(job["npc_id"] == npc_id and job["status"] in ("queued", "running") for job in app.jobs.snapshot()):
        raise ApiError(409, "This character has work waiting or running: change the colours when it is done")
    try:
        return bodymaker.recolour(app.cfg, app.lib, npc_id, (body or {}).get("colours"))
    except (ValueError, bodymaker.BodyError) as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/npcs/([a-z0-9-]+)/face")
def face_status(q, body, npc_id):
    """Whether this character's face has been scanned (to fit glasses to it), what is happening now, and a summary of the scan."""
    load_npc(npc_id)
    return current_app().faces.status(npc_id)


@route("POST", "/api/npcs/([a-z0-9-]+)/face/scan")
def face_scan(q, body, npc_id):
    """Scan this character's face on a thread of its own (about 40 seconds): body {"force": bool, "estimate": bool}. With no force a scan
    that is already there for the character's model is kept. Returns the status; the page asks for it again until it is done."""
    load_npc(npc_id)
    try:
        return current_app().faces.request(npc_id, force=bool(body.get("force")), estimate=bool(body.get("estimate")))
    except facescan.FaceScanError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/npcs/([a-z0-9-]+)/face/scan")
def face_scan_cancel(q, body, npc_id):
    """Stop this character's face scan."""
    load_npc(npc_id)
    return current_app().faces.cancel(npc_id)
