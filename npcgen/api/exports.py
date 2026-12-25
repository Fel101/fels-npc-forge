"""Files for a game: characters, animations, busts, icons, palettes and the pixel game kit."""
import base64
import threading

from .. import anim, export, gamekit, pixelkit, roll
from ..comfy import ComfyError
from ..errors import NotFound
from .common import refuse_while_working, load_npc, visible_library
from .core import ApiError, Raw, current_app, route
from .items import load_item


@route("GET", "/api/export.zip")
def export_zip(q, body):
    ids = q.get("ids", [""])[0]
    wanted = [i["id"] for i in visible_library()] if ids == "all" else [i for i in ids.split(",") if i]
    if not wanted:
        raise ApiError(400, "Nothing to export")
    return Raw(current_app().lib.export_zip(wanted), "application/zip", {"Content-Disposition": 'attachment; filename="npcs.zip"'})


@route("GET", "/api/npcs/([a-z0-9-]+)/export/([a-z0-9_]+)/([a-z0-9_]+)\\.zip")
def export_animation(q, body, npc_id, clip_id, preset_id):
    """A finished animation as an engine-ready ZIP (sheet(s), atlas JSON, engine resource, preview page). ?frame=128 is a square
    frame; ?frame=16x24 (width x height) fits the figure to the frame, with figure_height (pixels), feet_gap (rows under the
    feet) and fit=1 (shrink until nothing is cut off). In a game's own palette with ?palette=<saved name> or
    ?palette_colors=1a1c2c,f4f4f4,... (and max_colors, outline=1, outline_color): a palette report comes with it."""
    npc = load_npc(npc_id)
    one = _first(q)
    options = {"dirs": [d for d in one("dirs", "").split(",") if d], "name": one("name"), "res_path": one("res_path")}
    try:
        if one("feet_gap"):
            options["feet_gap"] = int(one("feet_gap"))
        if one("frame"):
            options["frame"] = one("frame")                         # 128, or width x height such as 16x24
        if one("figure_height"):
            options["figure_height"] = float(one("figure_height"))
        options["fit"] = one("fit") == "1"
        files = export.build(current_app().lib, npc, clip_id, preset_id, {**options, **_look_query(one)})
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    stem = export.slugify(f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    return Raw(export.to_zip(files), "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-{clip_id}-{preset_id}.zip"'})


def _first(q):
    """one(name, default): a query parameter's first value."""
    return lambda name, default=None: q.get(name, [default])[0]


def _look_query(one):
    """The pixel-art look every picture export shares, from the query: pixelate=0|1, colors, outline=1, palette=<saved name>
    or palette_colors=1a1c2c,f4f4f4,..., max_colors, outline_color. Raises ValueError (and KeyError: no such palette)."""
    options = {"outline": one("outline") == "1"}
    for key in ("colors", "max_colors"):
        if one(key):
            options[key] = int(one(key))
    if one("pixelate") in ("0", "1"):
        options["pixelate"] = one("pixelate") == "1"
    if one("palette"):                                              # a saved palette's name
        options["palette"] = pixelkit.PaletteStore(current_app().lib.root).palette(one("palette"))
    elif one("palette_colors"):                                     # or the colours themselves: "1a1c2c,f4f4f4,..."
        options["palette"] = pixelkit.Palette(pixelkit.parse_palette(one("palette_colors").replace(",", " ")), "custom")
    if one("outline_color"):
        options["outline_color"] = one("outline_color")
    return options


@route("GET", "/api/npcs/([a-z0-9-]+)/busts\\.zip")
def export_busts(q, body, npc_id):
    """Dialog busts (head and shoulders) from the portrait and each expression as a ZIP: one PNG each, a sheet, a JSON record,
    a Godot SpriteFrames (an animation per expression) and a preview page. ?size=48, or width x height such as 64x96;
    expressions=portrait,happy,... (default all); head_widths (default 1.5); mirror=1 (a flipped set too); name; res_path; and
    the look as for an animation: pixelate, colors, outline, palette or palette_colors, max_colors, outline_color."""
    npc = load_npc(npc_id)
    one = _first(q)
    options = {"size": one("size"), "name": one("name"), "res_path": one("res_path"), "mirror": one("mirror") == "1",
               "expressions": [e for e in one("expressions", "").split(",") if e]}
    try:
        if one("head_widths"):
            options["head_widths"] = float(one("head_widths"))
        files = export.build_busts(current_app().lib, npc, {**options, **_look_query(one)})
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    stem = export.slugify(f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    return Raw(export.to_zip(files), "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-busts.zip"'})


@route("GET", "/api/items/icons\\.zip")
def export_icons(q, body):
    """Game icons from items' main pictures as a ZIP: one PNG each, a sheet and a JSON record. ?ids=a,b,c (or all); size=32, or
    width x height; margin (pixels kept clear round the item, default 1); angle=auto (long upright things such as swords go to
    the diagonal) or degrees; columns; name; and the look: pixelate, colors, outline, palette or palette_colors, max_colors,
    outline_color."""
    one = _first(q)
    store = current_app().items
    chosen = _chosen_items(one("ids", ""))
    options = {"size": one("size"), "angle": one("angle"), "name": one("name")}
    try:
        for key in ("margin", "columns"):
            if one(key):
                options[key] = int(one(key))
        files = export.build_icons(current_app().lib, store, chosen, {**options, **_look_query(one)})
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(export.to_zip(files), "application/zip", {"Content-Disposition": 'attachment; filename="icons.zip"'})


@route("GET", "/api/palettes")
def list_palettes(q, body):
    """The game palettes saved in this library, for the export's palette option: [{name, colors (hex), source, saved}]."""
    try:
        return {"palettes": pixelkit.PaletteStore(current_app().lib.root).list(), "max_colors": pixelkit.MAX_COLORS}
    except ValueError as e:
        raise ApiError(500, str(e)) from None


@route("POST", "/api/palettes")
def save_palette(q, body):
    """Save a game's palette by name: body {"name", and "text" (a .hex, .gpl or .pal file's text, or pasted hex codes) or
    "data_base64" (a .png or .gif palette picture), and "source" (where it came from, shown in the list)}."""
    body = body if isinstance(body, dict) else {}
    try:
        if body.get("data_base64"):
            try:
                data = base64.b64decode(str(body["data_base64"]), validate=True)
            except ValueError:
                raise ValueError("data_base64 is not base64") from None
            if len(data) > 4_000_000:
                raise ValueError("A palette picture is at most 4 MB")
            colors = pixelkit.parse_palette(data)
        else:
            text = str(body.get("text") or "")
            if len(text) > 200_000:
                raise ValueError("A palette file is at most 200 KB of text")
            colors = pixelkit.parse_palette(text)
        return pixelkit.PaletteStore(current_app().lib.root).save(body.get("name"), colors, body.get("source") or "")
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/palettes")
def delete_palette(q, body):
    """Delete a saved palette: ?name=MyGame"""
    name = q.get("name", [""])[0]
    try:
        return {"deleted": pixelkit.PaletteStore(current_app().lib.root).delete(name)}
    except NotFound:
        raise ApiError(404, f"No saved palette called {name!r}") from None


def _chosen_items(ids):
    """Item records from ?ids=a,b,c (or all)."""
    store = current_app().items
    if ids == "all":
        return [store.get(c["id"]) for c in store.list()]
    return [load_item(i) for i in dict.fromkeys(i for i in (ids or "").split(",") if i)]


@route("GET", "/api/npcs/([a-z0-9-]+)/kit\\.zip")
def export_game_kit(q, body, npc_id):
    """One character's pixel game kit in a game profile, as a ZIP: field/ (the walk and idle in the profile's directions),
    battle/ (the battle poses), busts/ (dialog faces), icons/ (from items' main pictures), kit.json (sizes, anchors, frame rates,
    palette, engines and provenance, and what is missing and what to look at), a Godot SpriteFrames per part and preview.html
    at 4x; for RPG Maker MZ, a $character sheet, a face sheet and a side-view battler instead. ?profile=<name> (built in or
    saved: GET /api/game-profiles; default "16-bit, 32x48"); items=a,b,c or all (icons); name (the files' stem); res_path."""
    npc = load_npc(npc_id)
    one = _first(q)
    try:
        files = gamekit.build(current_app().lib, npc, one("profile") or "16-bit, 32x48", store=current_app().items,
                              items=_chosen_items(one("items")), name=one("name"), res_path=one("res_path"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    stem = export.slugify(one("name") or f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    return Raw(export.to_zip(files), "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-kit.zip"'})


@route("GET", "/api/npcs/([a-z0-9-]+)/kit")
def look_at_game_kit(q, body, npc_id):
    """The pixel game kit as the page shows it before the download: the same kit as kit.zip, made the same way (a few
    seconds), as {"kit": kit.json's record (parts, missing, notes, provenance), "preview": {scale, parts: [{title, anims:
    [{name, image, w, h, fps, cells}]}]}, "images": {image: a data: URL}}. ?profile and items as for kit.zip."""
    npc = load_npc(npc_id)
    one = _first(q)
    try:
        return gamekit.look(current_app().lib, npc, one("profile") or "16-bit, 32x48", store=current_app().items,
                            items=_chosen_items(one("items")))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/game-profiles")
def list_game_profiles(q, body):
    """The game profiles for the pixel game kit, the built-in ones first: {"profiles": [{name, builtin, saved, profile}], "targets"}.
    A saved one that no longer reads has {"name", "error"} as its profile."""
    try:
        return {"profiles": gamekit.ProfileStore(current_app().lib.root).list(roll.load_data()), "targets": gamekit.TARGETS}
    except ValueError as e:
        raise ApiError(500, str(e)) from None


@route("POST", "/api/game-profiles")
def save_game_profile(q, body):
    """Save a game's profile by name: body {"name", "target" (godot, png or rpgmaker), "palette" (a saved palette's name),
    "max_colors", "outline", "outline_color", "field" {frame, body (normal or small), clips, directions, figure_height,
    feet_gap, fit}, "battle" {frame, clips, directions, figure_height, feet_gap, fit}, "busts" {size, mirror, head_widths,
    expressions}, "icons" {size, columns}, "engines" {portrait, edit, backup, items}}; a part set to null is left out. Answers
    with the profile as it was saved, its defaults filled in."""
    body = body if isinstance(body, dict) else {}
    try:
        return gamekit.ProfileStore(current_app().lib.root).save(body, roll.load_data())
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/game-profiles")
def delete_game_profile(q, body):
    """Delete a saved game profile: ?name=MyGame (a built-in one cannot be deleted)."""
    name = q.get("name", [""])[0]
    try:
        return {"deleted": gamekit.ProfileStore(current_app().lib.root).delete(name)}
    except NotFound:
        raise ApiError(404, f"No saved game profile called {name!r}") from None
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/animations/([a-z0-9_]+)/redraw")
def redraw_animation(q, body, npc_id, clip_id):
    """Draw a cut-out walk again from its saved pieces, with another gait or frame count: body {"gait": "old", "frames": 32} (either may be
    left out). It needs no ComfyUI and takes a few seconds (about 17 s for 32 frames), so it answers when the walk is drawn, with the
    clip's entry. Refused (409) while the character has work queued or running, and (400) for a clip drawn frame by frame."""
    npc = load_npc(npc_id)
    data = roll.load_data()
    clip = data["animations"]["clips"].get(clip_id)
    if clip is None:
        raise ApiError(404, f"No animation clip '{clip_id}'")
    if clip["kind"] != "rigged":
        raise ApiError(400, f"Only the cut-out walk ('walk_cutout') is drawn again with another gait or frame count; '{clip_id}' is drawn "
                            "frame by frame: make it again instead")
    if not (npc.get("assets", {}).get("animations", {}).get(clip_id) or {}).get("rig"):
        raise ApiError(404, f"This character has no cut-out walk yet: make '{clip_id}' first")
    body = body or {}
    gait, frames = body.get("gait"), body.get("frames")
    if gait is not None and not isinstance(gait, str):
        raise ApiError(400, "gait must be one of " + ", ".join(clip["gaits"]))
    if frames is not None and (isinstance(frames, bool) or not isinstance(frames, int)):
        raise ApiError(400, "frames must be one of " + ", ".join(map(str, anim.frame_counts(clip))))
    refuse_while_working(npc_id)
    if not _REDRAWING.acquire(blocking=False):
        raise ApiError(409, "Another walk is being drawn again: try again in a few seconds")
    try:
        current_app().jobs.animator.reassemble(npc_id, data, clip_id, gait=gait, frames=frames)
    except ComfyError as e:
        raise ApiError(400, str(e)) from None
    finally:
        _REDRAWING.release()
    return {"npc_id": npc_id, "clip": clip_id, "animation": current_app().lib.get(npc_id)["assets"]["animations"][clip_id]}


_REDRAWING = threading.Lock()       # one redraw at a time: it is quick, and two on one character would write the same frames


@route("GET", "/api/npcs/([a-z0-9-]+)/sheet\\.zip")
def export_sheet(q, body, npc_id):
    """A finished model sheet as a ZIP: one PNG per view, the stitched sheet and a JSON record."""
    npc = load_npc(npc_id)
    try:
        files = export.build_sheet(current_app().lib, npc, {"name": q.get("name", [None])[0]})
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    stem = export.slugify(f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    return Raw(export.to_zip(files), "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-model-sheet.zip"'})
