"""Items: making them, fitting them to a character, and wearing them."""
import json
import re

from .. import atomic, equip, facefit, items
from ..errors import NotFound
from .bodies import scanned_face
from .common import load_npc
from .core import ApiError, FILE_TYPES, Raw, current_app, route


def load_item(item_id):
    try:
        return current_app().items.get(item_id)
    except NotFound:
        raise ApiError(404, f"No item with id {item_id}") from None


@route("GET", "/api/items")
def list_items(q, body):
    return current_app().items.list()


@route("POST", "/api/items")
def create_item(q, body):
    try:
        fields = items.clean_item(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return current_app().items.create(fields)


@route("GET", "/api/items/([a-z0-9-]+)")
def get_item(q, body, item_id):
    return load_item(item_id)


@route("PUT", "/api/items/([a-z0-9-]+)")
def update_item(q, body, item_id):
    load_item(item_id)
    try:
        fields = items.clean_item(body)
        return current_app().items.edit(item_id, fields)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/items/([a-z0-9-]+)")
def delete_item(q, body, item_id):
    load_item(item_id)
    app = current_app()
    if app.jobs.busy_item(item_id):
        raise ApiError(409, "This item is being made: cancel its job first")
    app.items.delete(item_id)
    app.dressings.forget_item(item_id)
    return {"deleted": item_id}


@route("DELETE", "/api/items/([a-z0-9-]+)/assets/(hero|views|high|model_3d)")
def delete_item_asset(q, body, item_id, kind):
    load_item(item_id)
    app = current_app()
    if app.jobs.busy_item(item_id):
        raise ApiError(409, "This item is being made: cancel its job first")
    try:
        return app.items.delete_asset(item_id, kind)
    except NotFound:
        raise ApiError(404, "That part has not been made") from None


@route("POST", "/api/items/recipe-preview")
def preview_recipe(q, body):
    """The GLB of glasses or of a garment's pattern from a recipe, without saving anything (the editor's live view): body {"family", "kind", "recipe", "faces"}."""
    try:
        fields = items.clean_item({**(body or {}), "family": (body or {}).get("family") or "eyewear"})
        made = items.recipe_maker(fields["family"])
        if made is None:
            raise ValueError("Only glasses and fitted clothes are built from a recipe")
        glb, info = made.build(fields["recipe"], faces=fields["faces"])
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(glb, "model/gltf-binary", {"Cache-Control": "no-store", "X-Item-Info": json.dumps(info, separators=(",", ":"))})


@route("POST", "/api/items/recipe-from-text")
def recipe_from_text(q, body):
    """The designer's controls set from a few words (glasses or fitted clothes): body {"text", "family", "kind", "recipe"} -> {"recipe": the whole recipe, "changed": [fields], "understood": [...]}."""
    body = body or {}
    text = body.get("text")
    if not isinstance(text, str) or len(text) > items.DESCRIPTION_LIMIT:
        raise ApiError(400, f"Give the words as text of at most {items.DESCRIPTION_LIMIT} characters")
    try:
        current = items.clean_item({"family": body.get("family") or "eyewear", "kind": body.get("kind"), "recipe": body.get("recipe")}).get("recipe")
        made = items.recipe_maker(body.get("family") or "eyewear")
        if current is None or made is None:
            raise ValueError("Only glasses and fitted clothes are built from a recipe")
        changes, said = made.from_description(text, current)
        merged = made.clean_recipe({**current, **changes})
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {"recipe": merged, "changed": sorted(changes), "understood": said}


@route("POST", "/api/items/([a-z0-9-]+)/fit")
def fit_item(q, body, item_id):
    """Where a pair of glasses goes on a character's face: body {"npc": id, "nudge": {up, forward, tilt, size}}; the saved fit's nudge when none is
    sent. Returns the pair's position, rotation and scale in the character's own space, a report, and the saved fit if there is one."""
    load_item(item_id)
    npc_id = body.get("npc")
    if not isinstance(npc_id, str):
        raise ApiError(400, "Say which character to fit them to: {\"npc\": its id}")
    load_npc(npc_id)
    scan = scanned_face(npc_id)
    try:
        return {"npc": npc_id, **current_app().items.fit(item_id, npc_id, scan, body.get("nudge"))}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("PUT", "/api/items/([a-z0-9-]+)/fits/([a-z0-9-]+)")
def save_item_fit(q, body, item_id, npc_id):
    """Keep a nudge as this pair's fit on a character: body {"nudge": {...}}. Returns the item."""
    load_item(item_id)
    load_npc(npc_id)
    try:
        return current_app().items.save_fit(item_id, npc_id, body.get("nudge"), (current_app().faces.load(npc_id) or {}).get("source"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/items/([a-z0-9-]+)/fits/([a-z0-9-]+)")
def forget_item_fit(q, body, item_id, npc_id):
    load_item(item_id)
    try:
        return current_app().items.forget_fit(item_id, npc_id)
    except NotFound:
        raise ApiError(404, "No fit is saved for that character") from None


@route("POST", "/api/items/([a-z0-9-]+)/dress")
def dress_item(q, body, item_id):
    """Put fitted clothes on a designed body: body {"npc": id, "force": bool}. The fit takes about half a minute, so it runs on a thread of its own and this returns its status at
    once; the page asks for the status again until it is done. With no force, a fit that is kept and still good for this garment and this body is left as it is."""
    load_item(item_id)
    npc_id = (body or {}).get("npc")
    if not isinstance(npc_id, str):
        raise ApiError(400, "Say which character to put it on: {\"npc\": its id}")
    load_npc(npc_id)
    try:
        return current_app().dressings.request(item_id, npc_id, force=bool(body.get("force")))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/items/([a-z0-9-]+)/dress/([a-z0-9-]+)")
def dress_status(q, body, item_id, npc_id):
    """Where the fit of this garment to this character is: none, queued, running, done (with what was kept), error or cancelled."""
    load_item(item_id)
    load_npc(npc_id)
    return current_app().dressings.status(item_id, npc_id)


@route("DELETE", "/api/items/([a-z0-9-]+)/dress/([a-z0-9-]+)")
def dress_cancel(q, body, item_id, npc_id):
    """Stop this fit, whether it is waiting or running."""
    load_item(item_id)
    load_npc(npc_id)
    return current_app().dressings.cancel(item_id, npc_id)


@route("GET", "/api/items/([a-z0-9-]+)/worn/([a-z0-9-]+)\\.glb")
def worn_item(q, body, item_id, npc_id):
    """The character's model with the item on it as a GLB. Glasses: under the head joint, at the saved fit, or at the nudge in the query (up and forward in millimetres, tilt in degrees,
    size as a multiplier) when any is given. Fitted clothes: the fit kept for this character (409 when there is none yet), with the item's colour and cloth if they were changed after it."""
    item = load_item(item_id)
    load_npc(npc_id)
    if items.maker(item.get("family")) == "garment":
        try:
            glb, info = current_app().dressings.worn(item_id, npc_id)
        except ValueError as e:
            raise ApiError(409, str(e)) from None
        return Raw(glb, "model/gltf-binary", {"Content-Disposition": f'attachment; filename="{npc_id}-{item_id}.glb"', "Cache-Control": "no-store",
                                              "X-Dress": json.dumps({"stale": info["stale"], "recoloured": info["recoloured"]}, separators=(",", ":"))})
    if current_app().items.equip_how(item):
        return _equipped_response(item_id, npc_id, q)
    scan = scanned_face(npc_id)
    nudge = {}
    for key in facefit.NUDGE_DEFAULT:
        if key in q:
            try:
                nudge[key] = float(q[key][0])
            except ValueError:
                raise ApiError(400, f"The nudge {key} must be a number") from None
    try:
        glb, info = current_app().items.worn(item_id, npc_id, scan, nudge or None)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(glb, "model/gltf-binary", {"Content-Disposition": f'attachment; filename="{npc_id}-{item_id}.glb"', "Cache-Control": "no-store",
                                          "X-Fit": json.dumps(info["attach"], separators=(",", ":"))})


def _equip_query(q):
    """The slot and the nudge a request names in its query (`slot`, and `up`, `forward` and `side` in metres, `turn` and `tilt` in degrees, `size` as a multiplier):
    (slot or None, nudge dict or None when it names none)."""
    nudge = {}
    for key in equip.NUDGE_DEFAULT:
        if key in q:
            try:
                nudge[key] = float(q[key][0])
            except ValueError:
                raise ApiError(400, f"The nudge {key} must be a number") from None
    return (q.get("slot", [""])[0] or None), (nudge or None)


def _equip_header(report):
    """What a game needs of an equip, as the X-Equip header: for each item its slot, bone, scale and the attach block."""
    return json.dumps({"items": [{k: v for k, v in entry.items() if k != "nudge"} for entry in report["items"]], "notes": report["notes"], "model": report["model"]},
                      separators=(",", ":"))


def _equipped_response(item_id, npc_id, q):
    slot, nudge = _equip_query(q)
    try:
        glb, report = current_app().items.equipped(npc_id, [{"item": item_id, "slot": slot, "nudge": nudge}])
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(glb, "model/gltf-binary", {"Content-Disposition": f'attachment; filename="{npc_id}-{item_id}.glb"', "Cache-Control": "no-store",
                                          "X-Equip": _equip_header(report)})


@route("POST", "/api/items/([a-z0-9-]+)/equip")
def equip_item(q, body, item_id):
    """Where a held item or a hat goes on a character, worked out without building a file: body {"npc": id, "slot": "hand_r" | "hand_l" | "head", "nudge": {...}}; slot and nudge
    default to what is kept for that character, else the kind's usual slot and the neutral nudge. Answers {"slot", "bone", "attach": {bone, translation, rotation, scale}, "scale",
    "nudge", "saved", "notes", "model"}: the attach block is the transform of the item's origin in the bone's own space, which is all a game needs to hang the item itself."""
    load_item(item_id)
    npc_id = (body or {}).get("npc")
    if not isinstance(npc_id, str):
        raise ApiError(400, "Say which character: {\"npc\": its id}")
    load_npc(npc_id)
    try:
        return current_app().items.equip_placement(item_id, npc_id, body.get("slot") or None, body.get("nudge"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("PUT", "/api/items/([a-z0-9-]+)/equips/([a-z0-9-]+)")
def save_item_equip(q, body, item_id, npc_id):
    """Keep a slot and nudge as this item's way of being carried or worn by a character: body {"slot", "nudge"}. Nothing is put on the character; returns the item."""
    load_item(item_id)
    load_npc(npc_id)
    try:
        return current_app().items.save_equip(item_id, npc_id, (body or {}).get("slot") or None, (body or {}).get("nudge"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/items/([a-z0-9-]+)/equips/([a-z0-9-]+)")
def forget_item_equip(q, body, item_id, npc_id):
    load_item(item_id)
    try:
        return current_app().items.forget_equip(item_id, npc_id)
    except NotFound:
        raise ApiError(404, "Nothing is kept for that character") from None


@route("GET", "/api/npcs/([a-z0-9-]+)/equipped\\.glb")
def equipped_npc(q, body, npc_id):
    """The character's model with several items on it, each at what is kept for this character: ?items=sword,shield:hand_l,hat (an item's id, then optionally :slot). A slot
    can carry one item: two for the same slot are refused (409 is for a character without a skeleton)."""
    load_npc(npc_id)
    parts = []
    for token in (q.get("items", [""])[0] or "").split(","):
        token = token.strip()
        if not token:
            continue
        item_id, _, slot = token.partition(":")
        if not re.fullmatch(r"[a-z0-9-]+", item_id):
            raise ApiError(400, f"Not an item id: {item_id}")
        load_item(item_id)
        parts.append({"item": item_id, "slot": slot or None})
    if not parts:
        raise ApiError(400, "Name the items: ?items=<id>[:slot],<id>[:slot]")
    try:
        glb, report = current_app().items.equipped(npc_id, parts)
    except equip.EquipError as e:
        raise ApiError(409 if "skeleton" in str(e) else 400, str(e)) from None
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(glb, "model/gltf-binary", {"Content-Disposition": f'attachment; filename="{npc_id}-equipped.glb"', "Cache-Control": "no-store", "X-Equip": _equip_header(report)})


@route("POST", "/api/items/([a-z0-9-]+)/make")
def make_item(q, body, item_id):
    """Queue the steps an item needs: body {"request": {"make", "finish", "redo"}, "options": {...}} (npcgen/items.py). An item built from a
    recipe (glasses) has no steps: its model is built again on the spot and its picture drawn again, and the item comes back."""
    item = load_item(item_id)
    app = current_app()
    if items.is_recipe(item):
        return {"job": None, "item": app.items.build_recipe(item_id)}
    if app.jobs.busy_item(item_id):
        raise ApiError(409, "This item is already being made")
    try:
        options = items.clean_options(body.get("options"), app.cfg)
        return {"job": app.jobs.submit_item(item_id, body.get("request"), options)}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/items/([a-z0-9-]+)/files/(.+)")
def item_file(q, body, item_id, rel):
    try:
        path = current_app().items.resolve(item_id, rel)
    except NotFound:
        raise ApiError(404, "Not found") from None
    if not path.is_file() or path.suffix.lower() not in FILE_TYPES or path.name == "item.json":
        raise ApiError(404, "Not found")
    stat = path.stat()
    return Raw(atomic.read_bytes(path), FILE_TYPES[path.suffix.lower()], {"Cache-Control": "no-cache"},
               etag=f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"')


@route("GET", "/api/items/([a-z0-9-]+)/export\\.zip")
def export_item(q, body, item_id):
    """One item as a ZIP: its record, pictures and 3D model."""
    load_item(item_id)
    return Raw(current_app().items.export_zip(item_id), "application/zip", {"Content-Disposition": f'attachment; filename="{item_id}.zip"'})
