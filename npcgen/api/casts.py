"""Casts: importing characters from a file, and cast packs."""
import io
import json
import zipfile

from .. import cast, export, morphology, roll
from ..errors import NotFound
from .common import clean_assets, clean_options, submit_all, validated
from .core import ApiError, Raw, current_app, route


def _import_cast_records(body, make_pack=False):
    """Import cast entries. The optional pack path adds a manifest without changing NPC records."""
    data = roll.load_data()
    setting_value, style_value = body.get("setting"), body.get("style")
    setting = setting_value if isinstance(setting_value, str) and setting_value in data["settings"] else next(iter(data["settings"]))
    style = style_value if isinstance(style_value, str) and style_value in data["styles"] else next(iter(data["styles"]))
    text, fmt = body.get("text"), body.get("format")
    envelope = {}
    if make_pack and isinstance(text, str):
        try:
            candidate = json.loads(text.lstrip("\ufeff"))
            if isinstance(candidate, dict):
                envelope = candidate
        except ValueError:
            pass
    try:
        entries = cast.parse_cast(text, fmt)
        drafts, warnings = cast.build_drafts(data, entries, setting, style, body.get("constraints"))
    except (ValueError, TypeError) as e:
        raise ApiError(400, str(e)) from None
    clean_drafts = [validated(data, d) for d in drafts]
    assets = options = None
    if body.get("generate"):
        assets = clean_assets(body.get("assets"), data)
        options = clean_options(body.get("options"), current_app().cfg)
        for draft in clean_drafts:
            reason = morphology.unsupported_reason(draft.get("morphology"), assets)
            if reason:
                raise ApiError(400, reason)
    npcs = []
    pack = None
    try:
        for draft in clean_drafts:
            npcs.append(current_app().lib.create(draft))
        if make_pack:
            supplied = body.get("pack") if isinstance(body.get("pack"), dict) else {}
            embedded = envelope.get("pack") if isinstance(envelope.get("pack"), dict) else {}
            pack_data = {**supplied, **embedded}
            pack_data.setdefault("name", "Imported cast")
            raw_edges = body.get("relationships", envelope.get("relationships", pack_data.get("relationships", [])))
            if not isinstance(raw_edges, list):
                raise ValueError("Cast pack relationships must be a list")

            names = {}
            for index, npc in enumerate(npcs, 1):
                profile = npc["profile"]
                full_name = f'{profile.get("first_name", "")} {profile.get("last_name", "")}'.strip().casefold()
                names.setdefault(full_name, []).append(index - 1)

            def resolve_member(reference, label):
                if isinstance(reference, int) and not isinstance(reference, bool):
                    index = reference - 1  # Relationship references in imported manifests are one-based.
                elif isinstance(reference, str):
                    key = reference.strip().casefold()
                    if key in names:
                        matches = names[key]
                        if len(matches) != 1:
                            raise ValueError(f"{label} name '{reference}' is ambiguous; use its number in the cast, counting from 1")
                        index = matches[0]
                    elif key.isdigit():
                        index = int(key) - 1
                    else:
                        raise ValueError(f"{label} '{reference}' must match an imported character's name or its number in the cast, counting from 1")
                else:
                    raise ValueError(f"{label} must be a character's name or its number in the cast, counting from 1")
                if index < 0 or index >= len(npcs):
                    raise ValueError(f"{label} refers to member {index + 1}, outside this cast")
                return npcs[index]["id"]

            relationships = []
            for pos, edge in enumerate(raw_edges, 1):
                if not isinstance(edge, dict):
                    raise ValueError(f"Relationship {pos} must be an object")
                source = edge.get("from", edge.get("source_id", edge.get("from_index")))
                target = edge.get("to", edge.get("target_id", edge.get("to_index")))
                relationships.append({"from": resolve_member(source, f"Relationship {pos} source"),
                                      "to": resolve_member(target, f"Relationship {pos} target"),
                                      "type": edge.get("type", ""), "notes": edge.get("notes", "")})

            members = []
            for index, (entry, npc) in enumerate(zip(entries, npcs), 1):
                _, control, _, _ = cast.entry_fields(entry, index)
                role = control.get("cast_role", control.get("member_role", control.get("pack_role", "")))
                members.append({"npc_id": npc["id"], "role": str(role).strip(), "notes": ""})
            pack_data.update(members=members, relationships=relationships)
            pack = current_app().cast_packs.create(pack_data, {n["id"] for n in current_app().lib.list()})
    except Exception as e:
        for npc in npcs:
            try:
                current_app().lib.delete(npc["id"], trash=False)      # (made a moment ago by this request: nothing to bring back)
            except Exception:
                pass
        # User-correctable pack shape/reference errors should be ordinary API validation responses.
        if isinstance(e, ValueError):
            raise ApiError(400, str(e)) from None
        raise
    result = {"count": len(npcs), "npc_ids": [n["id"] for n in npcs], "warnings": warnings}
    if pack:
        result["pack"] = pack
    if body.get("generate"):
        result["jobs"] = submit_all(npcs, assets, options)
    return result


@route("POST", "/api/cast")
def import_cast(q, body):
    """Create NPCs from a JSON/CSV cast file; optionally queue image generation for all of them."""
    return _import_cast_records(body)


@route("POST", "/api/cast-packs/import")
def import_cast_pack(q, body):
    """Import a JSON/CSV cast and create a pack. JSON envelopes may also include pack metadata and relationships."""
    return _import_cast_records(body, make_pack=True)


def _cast_pack_npc_ids():
    return {npc["id"] for npc in current_app().lib.list()}


@route("GET", "/api/cast-packs")
def list_cast_packs(q, body):
    return current_app().cast_packs.list()


@route("POST", "/api/cast-packs")
def create_cast_pack(q, body):
    try:
        return current_app().cast_packs.create(body, _cast_pack_npc_ids())
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/cast-packs/([a-z0-9-]+)/export\\.zip")
def export_cast_pack(q, body, pack_id):
    try:
        pack = current_app().cast_packs.get(pack_id)
    except NotFound:
        raise ApiError(404, f"No cast pack with id {pack_id}") from None
    npc_ids = [member["npc_id"] for member in pack["members"]]
    member_zip = current_app().lib.export_zip(npc_ids)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("cast-pack.json", json.dumps(pack, indent=2, ensure_ascii=False))
        with zipfile.ZipFile(io.BytesIO(member_zip), "r") as source:
            for name in source.namelist():
                if name == "index.json":
                    continue
                archive.writestr(f"members/{name}", source.read(name))
    stem = export.slugify(pack["name"]) or "cast-pack"
    return Raw(output.getvalue(), "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-cast-pack.zip"'})


@route("GET", "/api/cast-packs/([a-z0-9-]+)")
def get_cast_pack(q, body, pack_id):
    try:
        return current_app().cast_packs.get(pack_id)
    except NotFound:
        raise ApiError(404, f"No cast pack with id {pack_id}") from None


@route("PUT", "/api/cast-packs/([a-z0-9-]+)")
def update_cast_pack(q, body, pack_id):
    try:
        return current_app().cast_packs.update(pack_id, body, _cast_pack_npc_ids())
    except NotFound:
        raise ApiError(404, f"No cast pack with id {pack_id}") from None
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/cast-packs/([a-z0-9-]+)")
def delete_cast_pack(q, body, pack_id):
    try:
        current_app().cast_packs.delete(pack_id)
    except NotFound:
        raise ApiError(404, f"No cast pack with id {pack_id}") from None
    return {"deleted": pack_id}
