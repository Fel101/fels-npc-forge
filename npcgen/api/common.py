"""Checks and look-ups that several of the route files share."""
from .. import bodymaker, morphology, roll, service
from ..errors import NotFound
from ..voice import authoring as voice_authoring, batch as voice_batch
from .core import ApiError, current_app
from .extension_host import check_npc


def load_npc(npc_id):
    try:
        npc = current_app().lib.get(npc_id)
    except NotFound:
        raise ApiError(404, f"No NPC with id {npc_id}") from None
    if morphology.clean(npc.get("morphology")) is None:
        npc["morphology"] = morphology.infer(npc, roll.load_data())
    if notice := bodymaker.extension_notice(npc):
        npc["body_extension_notice"] = notice
    return voice_authoring.annotate(npc)


def clean_assets(raw, data):
    try:
        return service.clean_assets(raw, data)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


def clean_options(raw, cfg):
    try:
        return service.clean_options(raw, cfg)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


def validated(data, npc):
    try:
        clean = roll.normalize(data, npc)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return check_npc(clean)


def submit_all(npcs, assets, options):
    """Queue a job for each character, but only if every one of them passes the checks: otherwise nothing is queued.

    A "voice" request is built per character (npcgen/voice/batch.py: the voice its sheet suggests, takes, its dialogue), and a
    character with nothing left to make (a voice already picked, no pictures asked for) gets no job."""
    for npc in npcs:
        check_npc(npc)
        reason = morphology.unsupported_reason(npc.get("morphology"), assets) or bodymaker.refuses(npc, assets)
        if reason:
            raise ApiError(400, reason)
    if not assets.get("voice"):
        return [current_app().jobs.submit(n, assets, options) for n in npcs]
    lib, out = current_app().lib, []
    for n in npcs:
        mine = {k: v for k, v in assets.items() if k != "voice"}
        try:
            voice = voice_batch.job_assets(lib, lib.get(n["id"]), assets["voice"],current_app().cfg)
        except ValueError as e:
            raise ApiError(400, f'{n["profile"].get("first_name", "NPC")}: {e}') from None
        if voice:
            mine["voice"] = voice
        if any(mine.get(k) for k in ("portrait", "sprite", "model_3d", "import_3d", "body_3d", "rig_3d", "head_3d", "refine_3d", "sharp_face", "smooth_eyes", "match_hair", "clean_hands", "attach_head", "check_3d", "best_3d", "expressions",
                                     "animations", "sheet", "living", "voice")):
            out.append(current_app().jobs.submit(lib.get(n["id"]), mine, options))
    return out


def visible_library():
    """The library without the characters of a section that is switched off."""
    hidden = roll.hidden_setting_ids()
    library = current_app().lib.list()
    return [n for n in library if n.get("setting") not in hidden] if hidden else library


def refuse_while_working(npc_id):
    if current_app().jobs.busy_npc(npc_id):
        raise ApiError(409, "This character has work queued or running. Wait for the queue to finish with it, then try again.")
