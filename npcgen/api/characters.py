"""Characters: rolling, saving, their pictures and models, and the trash."""
from .. import atomic, jobs as jobsmod, licences, media, prompts, roll, service
from ..errors import NotFound
from ..library import now
from .common import clean_options, load_npc, refuse_while_working, validated, visible_library
from .core import ApiError, FILE_TYPES, Raw, current_app, route
from .extension_host import check_npc


@route("POST", "/api/roll")
def api_roll(q, body):
    data = roll.load_data()
    setting = body.get("setting")
    if not isinstance(setting, str) or setting not in data["settings"]:
        raise ApiError(400, "Unknown setting")
    style_value = body.get("style")
    style = style_value if isinstance(style_value, str) and style_value in data["styles"] else next(iter(data["styles"]))
    freeform = body.get("freeform")
    if freeform is not None and not str(freeform).strip():
        raise ApiError(400, "Describe the character first")
    try:
        npc = roll.roll_npc(data, setting, body.get("constraints"), body.get("locked"),
                            freeform=str(freeform).strip()[:1500] if freeform is not None else None, adult=body.get("adult") is True)
    except (ValueError, TypeError) as e:
        raise ApiError(400, f"Could not roll with those settings: {e}") from None
    npc["style"] = style
    npc["custom"] = {}
    return check_npc(npc)


@route("GET", "/api/choices")
def api_choices(q, body):
    """What each character-sheet field can be in a setting, for the Advanced options popup (roll.field_choices)."""
    data = roll.load_data()
    setting = q.get("setting", [""])[0]
    if setting not in data["settings"]:
        raise ApiError(404, "Unknown setting")
    return roll.field_choices(data, setting)


@route("POST", "/api/manner")
def api_manner(q, body):
    """Suggest how a character talks and comes across, from their traits: {setting, traits: [...]} -> {speech, demeanor}."""
    data = roll.load_data()
    setting = body.get("setting")
    if not isinstance(setting, str) or setting not in data["settings"]:
        raise ApiError(400, "Unknown setting")
    raw_traits = body.get("traits")
    if not isinstance(raw_traits, (type(None), str, list, tuple)):
        raise ApiError(400, "Traits must be a list or comma-separated text")
    traits = [t[:60] for t in roll.as_list(raw_traits)][:8]
    return roll.roll_manner(data, setting, traits)


@route("POST", "/api/preview")
def api_preview(q, body):
    data = roll.load_data()
    npc = validated(data, body.get("npc") or {})
    if isinstance(body.get("npc_id"), str):
        try:
            npc["assets"] = {"source_photo": current_app().lib.get(body["npc_id"])["assets"].get("source_photo")}
        except NotFound:
            pass
    style = data["styles"][npc["style"]]
    return prompts.preview(npc, style, data["settings"][npc["setting"]], data["expressions"],
                           clean_options(body.get("options"), current_app().cfg))


@route("GET", "/api/npcs")
def list_npcs(q, body):
    """The library. `?project=name` keeps one project's characters (the `custom.project` it tagged them with), `?test=0` leaves
    out scratch characters (`custom.test`), `?test=1` keeps only those."""
    cards = visible_library()
    project = q.get("project", [""])[0]
    if project:
        cards = [n for n in cards if n.get("project") == project]
    test = q.get("test", [""])[0]
    if test in ("0", "1"):
        cards = [n for n in cards if n.get("test") == (test == "1")]
    return cards


@route("GET", "/api/search")
def search_library(q, body):
    """Look for `?q=words` in what is written about the characters: their bio, manner, looks, description and dialogue. Answers
    {"words", "found": {id: {"words", "parts": [{"label", "text", "words"}]}}}: which of the words each character has, and where."""
    return current_app().lib.search(q.get("q", [""])[0], hidden=roll.hidden_setting_ids())


@route("GET", "/api/npcs/([a-z0-9-]+)/licences")
def npc_licences(q, body, npc_id):
    """Which models made this character's pictures, 3D model and voice, what each is licensed for, and the worst of them as the verdict."""
    return licences.check(load_npc(npc_id))


@route("GET", "/api/trash")
def list_trash(q, body):
    """The characters deleted from the library, newest first. They can be brought back for 30 days."""
    return current_app().lib.trashed()


@route("POST", "/api/trash/([a-z0-9-]+)/restore")
def restore_npc(q, body, npc_id):
    try:
        return current_app().lib.restore(npc_id)
    except NotFound:
        raise ApiError(404, "That character is not in the trash") from None
    except ValueError as e:
        raise ApiError(409, str(e)) from None


TRASH_FOLDER = "([a-z0-9][a-z0-9-]+--[0-9]{8}-[0-9]{6}(?:-[0-9]+)?)"      # what GET /api/trash names a trashed character's "folder"


@route("GET", f"/api/trash/{TRASH_FOLDER}/thumb\\.png")
def trash_thumb(q, body, folder):
    try:
        path = current_app().lib.trash_file(folder)
    except NotFound:
        raise ApiError(404, "Not found") from None
    stat = path.stat()
    return Raw(atomic.read_bytes(path), "image/png", {"Cache-Control": "no-cache"}, etag=f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"')


@route("DELETE", f"/api/trash/{TRASH_FOLDER}")
def remove_trashed_npc(q, body, folder):
    """Remove one trashed character for good (it cannot be brought back after this)."""
    try:
        current_app().lib.purge_trashed(folder)
    except NotFound:
        raise ApiError(404, "That character is not in the trash") from None
    return {"removed": folder}


@route("POST", "/api/trash/empty")
def empty_trash(q, body):
    """Remove everything in the trash for good."""
    return {"removed": current_app().lib.empty_trash()}


@route("POST", "/api/npcs")
def create_npc(q, body):
    data = roll.load_data()
    return current_app().lib.create(validated(data, body))


@route("GET", "/api/npcs/([a-z0-9-]+)")
def get_npc(q, body, npc_id):
    return load_npc(npc_id)


@route("PUT", "/api/npcs/([a-z0-9-]+)")
def update_npc(q, body, npc_id):
    """Change a character's sheet; what was made from it is marked out of date unless `keep_fresh` names it. With `was`, the character
    as the editor opened it, an edit made somewhere else meanwhile is kept too, field by field; a field changed in both places is
    a 409 that names it, and `"keep_mine": true` saves this one's."""
    existing = load_npc(npc_id)
    clean = validated(roll.load_data(), body)
    was = body.get("was")
    if was is not None and not isinstance(was, dict):
        raise ApiError(400, "was must be the character as you opened it")
    before = existing.get("profile") or {}
    if clean["profile"]["age"] != before.get("age"):
        clean["profile"].pop("age_source", None)            # an age set by hand is no longer a rolled one
    elif before.get("age_source") and "age_source" not in clean["profile"]:
        clean["profile"]["age_source"] = before["age_source"]   # (a caller that does not know the field changes nothing)
    if existing.get("adult") is True and clean["profile"]["age"] < roll.ADULT_AGE:
        raise ApiError(400, f"This character was made as a grown adult, so the age must be {roll.ADULT_AGE} or more")
    fields = ("setting", "style", "freeform", "morphology", "profile", "appearance")
    # An edit changes what every picture and model was made from, so each is marked stale. `keep_fresh` names the kinds the
    # caller knows this edit does not touch, which stay as they are (a description fixed for the portrait only, say).
    keep_fresh = body.get("keep_fresh") or []
    if not isinstance(keep_fresh, list) or any(k not in jobsmod.STALE_KINDS for k in keep_fresh):
        raise ApiError(400, "keep_fresh must be a list of: " + ", ".join(jobsmod.STALE_KINDS))

    def apply(npc):
        edited, clashes = service.merge_edit(npc, was, clean) if was is not None else (clean, [])
        if clashes and body.get("keep_mine") is not True:
            raise ApiError(409, f"This character was changed somewhere else since you opened it, in the same place: {', '.join(clashes)}.")
        profile_changed = npc.get("profile") != edited.get("profile")
        changed = any(npc.get(k) != edited.get(k) for k in fields)
        for k in fields:
            npc[k] = edited[k]
        if changed:
            jobsmod.mark_assets_stale(npc, keep_fresh)
        if npc.get("dialogue") and profile_changed:
            npc["dialogue"]["stale"] = True
        if npc.get("voice") and profile_changed:           # only a hint: a voice you picked is never replaced by itself
            npc["voice"]["sheet_changed"] = True
    return current_app().lib.update(npc_id, apply)


@route("POST", "/api/npcs/([a-z0-9-]+)/fresh")
def mark_fresh(q, body, npc_id):
    """Say that some pictures and models are still right after an edit, which takes their 'out of date' flag off without making them again: body {"kinds": [...]} (the same kinds as
    `keep_fresh`). The files are not touched. Returns the character."""
    load_npc(npc_id)
    kinds = (body or {}).get("kinds")
    if not isinstance(kinds, list) or not kinds or any(k not in jobsmod.STALE_KINDS for k in kinds):
        raise ApiError(400, "kinds must be a list of: " + ", ".join(jobsmod.STALE_KINDS))
    return current_app().lib.update(npc_id, lambda npc: jobsmod.clear_stale(npc, kinds))


@route("DELETE", "/api/npcs/([a-z0-9-]+)")
def delete_npc(q, body, npc_id):
    load_npc(npc_id)
    current_app().lib.delete(npc_id)
    current_app().cast_packs.remove_npc(npc_id)
    current_app().faces.forget(npc_id)
    current_app().dressings.forget_npc(npc_id)
    return {"deleted": npc_id}


@route("DELETE", "/api/npcs/([a-z0-9-]+)/assets/(portrait|sprite|model_3d|rig_3d|head_3d|expressions|animations|sheet|living|source_photo|voice|voice_lines)(?:/([a-zA-Z0-9_-]+))?")
def delete_asset(q, body, npc_id, kind, key):
    load_npc(npc_id)
    if kind in ("expressions", "animations", "voice_lines") and not key:
        raise ApiError(400, f"Name the {kind[:-1]} to delete")
    if kind == "voice" and key:
        raise ApiError(400, "A voice is deleted as a whole; delete a single take or line instead")
    if kind == "sheet" and key:
        raise ApiError(400, "A model sheet is deleted as a whole; re-roll a single view instead")
    if kind == "living" and key:
        raise ApiError(400, "A living portrait is deleted as a whole; redo an expression to change one frame")
    try:
        return current_app().lib.delete_asset(npc_id, kind, key)
    except NotFound:
        raise ApiError(404, "That asset does not exist") from None


PICTURE_SLOT = "(portrait|sprite|expressions/[a-z0-9_-]+|sheet/[a-z0-9_]+)"        # the pictures that keep their earlier versions (library.SLOT_RE)


def _refuse_while_drawing(npc_id):
    if current_app().jobs.busy_npc(npc_id):
        raise ApiError(409, "This character has pictures queued or being drawn. Wait for the queue to finish with it, then try again.")


@route("POST", f"/api/npcs/([a-z0-9-]+)/assets/{PICTURE_SLOT}/candidates/([a-f0-9]+)/select")
def select_asset_candidate(q, body, npc_id, kind, candidate_id):
    """Bring back an earlier version of a picture (or a saved variant): the picture it replaces is kept in turn."""
    _refuse_while_drawing(npc_id)
    try:
        return current_app().lib.select_asset_candidate(npc_id, kind, candidate_id)
    except NotFound:
        raise ApiError(404, "That earlier version does not exist") from None


@route("DELETE", f"/api/npcs/([a-z0-9-]+)/assets/{PICTURE_SLOT}/candidates/([a-f0-9]+)")
def delete_asset_candidate(q, body, npc_id, kind, candidate_id):
    """Remove one earlier version of a picture for good. The picture in use is not touched."""
    _refuse_while_drawing(npc_id)
    try:
        return current_app().lib.delete_asset_candidate(npc_id, kind, candidate_id)
    except NotFound:
        raise ApiError(404, "That earlier version does not exist") from None


@route("POST", "/api/npcs/([a-z0-9-]+)/model-history/([a-f0-9]{12})/restore")
def restore_model_version(q, body, npc_id, entry_id):
    """Bring back an earlier 3D model, with its skeleton and everything else it had: the model in use is kept in its place."""
    load_npc(npc_id)
    refuse_while_working(npc_id)
    try:
        return current_app().lib.restore_model(npc_id, entry_id)
    except NotFound:
        raise ApiError(404, "That earlier 3D model does not exist") from None
    except ValueError as exc:
        raise ApiError(409, str(exc)) from None


@route("DELETE", "/api/npcs/([a-z0-9-]+)/model-history/([a-f0-9]{12})")
def delete_model_version(q, body, npc_id, entry_id):
    """Remove one earlier 3D model for good. The model in use is not touched."""
    load_npc(npc_id)
    refuse_while_working(npc_id)
    try:
        return current_app().lib.delete_model_version(npc_id, entry_id)
    except NotFound:
        raise ApiError(404, "That earlier 3D model does not exist") from None


@route("POST", "/api/npcs/([a-z0-9-]+)/model-upload")
def upload_model(q, body, npc_id):
    """Use a .glb from the owner's computer as this character's 3D model, exactly as it is (the raw bytes, `?name=` says what the file is called). The model it replaces is kept among the earlier ones."""
    check_npc(load_npc(npc_id))
    refuse_while_working(npc_id)
    data = body.get("glb")
    if not isinstance(data, bytes) or not data:
        raise ApiError(400, "Send the .glb file itself, with the content type " + MODEL_UPLOAD_TYPE)
    try:
        return jobsmod.use_uploaded_model(current_app().lib, npc_id, data, (q.get("name") or [""])[0])
    except ValueError as exc:
        raise ApiError(400, str(exc)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/portrait-upload")
def upload_portrait(q, body, npc_id):
    """Use a finished picture from the owner's computer as the portrait, as it is (the raw bytes; `?name=` says what the file is called, `ai=1` that AI made it, which is also read from the file). The portrait it replaces is kept among the earlier versions."""
    check_npc(load_npc(npc_id))
    _refuse_while_drawing(npc_id)
    data = body.get("picture")
    if not isinstance(data, bytes) or not data:
        raise ApiError(400, "Send the picture file itself, with the content type " + PICTURE_UPLOAD_TYPE)
    try:
        png, clear = service.clean_picture(data)
    except ValueError as exc:
        raise ApiError(400, f"{exc}. Choose a PNG, JPEG or WebP picture.") from None
    ai = q.get("ai") == ["1"] or media.says_ai(data)
    return jobsmod.use_uploaded_picture(current_app().lib, npc_id, png, clear, (q.get("name") or [""])[0], ai)


@route("POST", "/api/npcs/([a-z0-9-]+)/photo")
def upload_photo(q, body, npc_id):
    """Attach (or replace) the real photo a portrait will be edited from. The existing portrait, if any, is kept
    but marked stale -- it was made without this photo, so a re-roll should not silently start reusing it."""
    check_npc(load_npc(npc_id))
    try:
        png, size = service.clean_photo(body.get("image"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    lib = current_app().lib
    lib.write_asset(npc_id, "source_photo.png", png)

    def apply(npc):
        assets = npc.setdefault("assets", {})
        assets["source_photo"] = {"file": "source_photo.png", "created": now(), "size": size}
        if "portrait" in assets:
            assets["portrait"]["stale"] = True
    return lib.update(npc_id, apply)


@route("GET", "/api/npcs/([a-z0-9-]+)/files/(.+)")
def npc_file(q, body, npc_id, rel):
    try:
        path = current_app().lib.resolve(npc_id, rel)
    except NotFound:
        raise ApiError(404, "Not found") from None
    if not path.is_file() or path.suffix.lower() not in FILE_TYPES:
        raise ApiError(404, "Not found")
    stat = path.stat()
    ctype = FILE_TYPES[path.suffix.lower()]
    return Raw(atomic.read_bytes(path), ctype, {"Cache-Control": "no-cache"}, etag=f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"')


PICTURE_UPLOAD_TYPE = "application/x-npcforge-picture"
MODEL_UPLOAD_TYPE = "application/x-npcforge-glb"
