"""What a character says: templates, a local text model (npcgen/writer.py), edits and exports."""
from .. import dialogue, export, roll, writer
from ..voice import pack as voice_pack_mod
from .common import load_npc, validated
from .core import ApiError, Raw, current_app, route


@route("POST", "/api/npcs/([a-z0-9-]+)/dialogue/generate")
def generate_dialogue(q, body, npc_id):
    npc = load_npc(npc_id)
    pack = dialogue.generate(npc)
    updated = current_app().lib.update(npc_id, lambda record: record.update(dialogue=pack))
    return {"dialogue": updated["dialogue"]}


@route("GET", "/api/writer")
def writer_status(q, body):
    """The text models LM Studio has: `model` (the one that writes unless a request names another, or null), `models` and `missing`."""
    return writer.availability(current_app().cfg)


def _writer_model(body):
    model = body.get("model") if isinstance(body, dict) else None
    if model is not None and not (isinstance(model, str) and len(model) <= 200):
        raise ApiError(400, "model must be the name of a text model in LM Studio")
    return model or None


@route("POST", "/api/npcs/([a-z0-9-]+)/dialogue/write")
def write_dialogue(q, body, npc_id):
    """Queue a job in which a local text model writes the dialogue: body {"model": ...}, or one line of it again: {"line": its id}.
    The lines are replaced when it is done; until then, and when it fails, the old ones stay."""
    npc, jobs = load_npc(npc_id), current_app().jobs
    model, line = _writer_model(body), body.get("line") if isinstance(body, dict) else None
    if line is not None and writer.find_line(npc, line)[1] is None:
        raise ApiError(404, "That line is not in this character's dialogue")
    if jobs.writing(npc_id, line):
        raise ApiError(409, "This dialogue is already being written")
    return {"job": jobs.submit_writing("write_dialogue" if line is None else "write_line", npc, model, line)}


@route("POST", "/api/write/sheet")
def write_sheet(q, body):
    """Queue a job in which a local text model fills in what a described character's sheet leaves open: body {"npc": the character,
    saved or not, "model": ...}. Nothing is saved: the finished step's `result` holds the fields to put in the sheet."""
    npc = validated(roll.load_data(), body.get("npc") if isinstance(body.get("npc"), dict) else {})
    if not npc["freeform"] or not str(npc["appearance"].get("extra") or "").strip():
        raise ApiError(400, "Only a character made from a description has a sheet to fill in")
    return {"job": current_app().jobs.submit_writing("write_sheet", npc, _writer_model(body))}


@route("PUT", "/api/npcs/([a-z0-9-]+)/dialogue")
def save_dialogue(q, body, npc_id):
    """Save the dialogue pack: body {"dialogue": {...}}. With `was`, its lines as the editor opened them, a pack that was changed
    somewhere else meanwhile is a 409, and `"keep_mine": true` saves this one."""
    load_npc(npc_id)
    try:
        payload = body.get("dialogue", body) if isinstance(body, dict) else body
        pack = dialogue.validate(payload)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    pack["npc_id"] = npc_id
    was = body.get("was") if isinstance(body, dict) and "dialogue" in body and body.get("keep_mine") is not True else None

    def apply(record):
        lines = (record.get("dialogue") or {}).get("lines")
        if was is not None and lines != was and lines != pack["lines"]:
            raise ApiError(409, "The dialogue was changed somewhere else since you opened it.")
        written = sorted({*((record.get("dialogue") or {}).get("models") or []), *pack.get("models", [])})
        record.update(dialogue={**pack, **({"models": written} if written else {})})      # (which text models wrote it is kept for the licence list)
    updated = current_app().lib.update(npc_id, apply)
    return {"dialogue": updated["dialogue"]}


@route("GET", "/api/npcs/([a-z0-9-]+)/dialogue/export/(json|ink|yarn)")
def export_dialogue(q, body, npc_id, format_id):
    npc = load_npc(npc_id)
    if not npc.get("dialogue"):
        raise ApiError(404, "This NPC has no dialogue pack yet")
    voiced = {line_id: meta["file"] for line_id, _, _, meta in voice_pack_mod.voiced_lines(npc)}    # up-to-date voiced lines
    content, content_type, extension = dialogue.render(npc["dialogue"], format_id, voiced)
    stem = export.slugify(f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    return Raw(content.encode("utf-8"), content_type,
               {"Content-Disposition": f'attachment; filename="{stem}-dialogue.{extension}"'})
