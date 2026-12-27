"""The pixel game kit: everything a pixel-art game loads for one character, in one export.

A game profile says once what a game needs: its palette (a saved palette, by name) and outline, the field sprites' frame,
directions and body (normal, or the small body for field sprites of 32 px or less), the battle poses' frame and
directions, the dialog busts' size, the item icons' size, the layout the kit is written in (Godot 4, plain PNG and JSON,
or RPG Maker MZ) and the engines its real pictures are drawn with. The built-in profiles are in data/game_profiles.json;
a game's own are saved in the library folder (.npcforge-game-profiles.json), as palettes are.

`build` turns one character into the kit: field/, battle/, busts/ and icons/, a kit.json that says what is in it, what is
missing and what to look at, a Godot SpriteFrames per part, and a preview page at 4x. The parts come from the clip, busts
and icons exports (npcgen/export.py), with one figure height for every clip of a part (so the walk and the idle, or every
battle pose, are the same size) and one palette mapping for the whole kit (a colour limit is shared by the part's
pictures, as a sprite's palette is).

RPG Maker MZ's layouts, from its help (Asset Standards) and its engine scripts (RPG Maker MV's, whose sheets MZ kept):
a character sheet with one character to a file ("$name.png") is 3 frames by 4 rows (down, left, right, up), played
2nd, 3rd, 2nd, 1st while walking, with the 2nd standing still; faces are 144x144, eight to a 4x2 sheet; a side-view
battler is a 9x6 grid (576x384 at 64x64) of 18 motions of 3 frames, motion i in column block i // 6 and row i % 6.
"""
import base64
import html
import io
import json
import pathlib
import threading
from datetime import datetime, timezone

from PIL import Image, ImageOps

from . import atomic, engines, export, licences, media, pixelkit, roll
from .anim import FIGURE_H, SMALL
from .errors import NotFound

PROFILE_FILE = roll.DATA_DIR / "game_profiles.json"
STORE_FILE = ".npcforge-game-profiles.json"
NAME_LIMIT = 60
TARGETS = {"godot": "Godot 4: PNG strips and a SpriteFrames per part",
           "png": "PNG sheets with a JSON atlas per clip",
           "rpgmaker": "RPG Maker MZ: a $character sheet, a face sheet and a side-view battler"}
PARTS = ("field", "battle", "busts", "icons")
DIRS = ("down", "left", "right", "up")
SEEN_FROM = {"up": "from behind", "down": "from the front", "left": "from the side", "right": "from the side"}
PREVIEW_SCALE = 4
ENGINE_ROLES = {"portrait": "image", "edit": "edit", "backup": "edit", "items": "image"}

RM_FACE = 144                     # RPG Maker MZ: faces are 144x144, eight to a sheet of 4 columns and 2 rows
RM_FACE_GRID = (4, 2)
RM_SV_GRID = (9, 6)               # a side-view battler: 18 motions of 3 frames, in 3 blocks of 6 rows
RM_ICON_COLUMNS = 16
RM_WALK_PLAY = [1, 2, 1, 0]       # the order RPG Maker plays a character's 3 frames while walking; the 2nd stands still
# Each side-view motion: (name, loops, the clip it is cut from, its 3 frames as quarters of the clip, the way it faces).
# Frames are given for a 4-frame clip and scaled for 6 or 8. A battler faces left (it steps forward to the left); the
# escape runs off to the right. Motions Forge has no clip for are cut from the nearest pose and named as stand-ins.
RM_MOTIONS = [
    ("walk", True, "walk", (0, 1, 2), "left"), ("wait", True, "battle_idle", (0, 1, 2), "left"),
    ("chant", True, "cast", (0, 1, 0), "left"), ("guard", True, "guard", (1, 2, 3), "left"),
    ("damage", False, "hurt", (0, 1, 2), "left"), ("evade", False, "guard", (0, 1, 0), "left"),
    ("thrust", False, "attack", (0, 1, 2), "left"), ("swing", False, "attack", (0, 1, 2), "left"),
    ("missile", False, "attack", (0, 1, 2), "left"), ("skill", False, "attack", (0, 1, 2), "left"),
    ("spell", False, "cast", (1, 2, 3), "left"), ("item", False, "cast", (0, 1, 0), "left"),
    ("escape", True, "walk", (0, 1, 2), "right"), ("victory", True, "battle_idle", (0, 1, 2), "left"),
    ("dying", True, "death", (1, 1, 1), "left"), ("abnormal", True, "hurt", (2, 2, 2), "left"),
    ("sleep", True, "death", (3, 3, 3), "left"), ("dead", True, "death", (3, 3, 3), "left"),
]
RM_STAND_INS = {"evade": "guard", "item": "cast", "victory": "battle_idle", "dying": "death", "abnormal": "hurt", "sleep": "death"}


# ---- profiles -------------------------------------------------------------------------------------------------------------
def builtin_profiles():
    """{name: profile} from data/game_profiles.json, read fresh (as the other data tables are)."""
    return json.loads(PROFILE_FILE.read_text(encoding="utf-8"))["profiles"]


def _frame_text(value, what):
    """'WxH' for a part's frame: a number is a square."""
    w, h, _ = export.frame_size(value, 0)
    if not w:
        raise ValueError(f"{what} needs a frame size, such as 16x24")
    return f"{w}x{h}"


def _names(value, allowed, what, default):
    if value in (None, ""):
        return list(default)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{what} is a list of names")
    unknown = [v for v in value if v not in allowed]
    if unknown:
        raise ValueError(f"{what}: unknown {', '.join(map(repr, unknown))} (known: {', '.join(allowed)})")
    return list(dict.fromkeys(value))


def _number(value, what, low, high, kind=float):
    if value in (None, ""):
        return None
    try:
        if isinstance(value, bool):
            raise ValueError
        number = kind(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} is a number") from None
    if not low <= number <= high:
        raise ValueError(f"{what} is {low} to {high}")
    return number


def clean_profile(raw, data, name=None):
    """A profile checked and filled in with its defaults. ValueError in words for anything that cannot work."""
    if not isinstance(raw, dict):
        raise ValueError("A game profile is an object: {name, target, palette, field, battle, busts, icons, ...}")
    spec = data["animations"]
    name = " ".join(str(name if name is not None else raw.get("name") or "").split())
    if not name or len(name) > NAME_LIMIT or any(ord(c) < 32 for c in name):
        raise ValueError(f"A game profile's name is 1 to {NAME_LIMIT} characters")
    target = raw.get("target") or "godot"
    if target not in TARGETS:
        raise ValueError(f"Unknown target {target!r}: {', '.join(TARGETS)}")
    palette = raw.get("palette") or None
    if palette is not None and not isinstance(palette, str):
        raise ValueError("palette is a saved palette's name")
    max_colors = _number(raw.get("max_colors"), "max_colors", 2, pixelkit.MAX_COLORS, int)
    outline_color = raw.get("outline_color") or None
    if (max_colors or outline_color) and not palette:
        raise ValueError("A colour limit or an outline colour needs a palette")
    if outline_color:
        outline_color = pixelkit.hex_of(pixelkit.parse_color(outline_color))
    out = {"name": name, "target": target, "palette": palette, "max_colors": max_colors,
           "outline": bool(raw.get("outline", True)), "outline_color": outline_color}
    battle_ids = [c for c, v in spec["clips"].items() if v.get("battle")]
    field_ids = [c for c, v in spec["clips"].items() if not v.get("battle")]
    for part in PARTS:
        given = raw.get(part)
        if given is None:
            out[part] = None
            continue
        if not isinstance(given, dict):
            raise ValueError(f"{part} is an object, or null to leave it out")
        if part in ("field", "battle"):
            body = given.get("body") or "normal"
            if body not in ("normal", "small") or (part == "battle" and body == "small"):
                raise ValueError(f"{part}: body is normal" + (" or small" if part == "field" else " (the small body is for field sprites)"))
            allowed = field_ids if part == "field" else battle_ids
            clips = _names(given.get("clips"), allowed, f"{part} clips", ["walk", "idle"] if part == "field" else battle_ids)
            if body == "small":
                others = [c for c in clips if c not in spec["small_body"]["clips"]]
                if others:
                    raise ValueError(f"field: the small body makes {', '.join(spec['small_body']['clips'])}, not {', '.join(others)}")
            directions = _names(given.get("directions"), list(DIRS), f"{part} directions",
                                DIRS if part == "field" else ["up"])
            out[part] = {"frame": _frame_text(given.get("frame") or ("16x24" if part == "field" else "64x96"), part),
                         "body": body, "clips": clips, "directions": [d for d in DIRS if d in directions],
                         "figure_height": _number(given.get("figure_height"), f"{part} figure_height", 4, 1024),
                         "feet_gap": _number(given.get("feet_gap"), f"{part} feet_gap", 0, 1020, int),
                         "fit": bool(given.get("fit"))}
        elif part == "busts":
            out[part] = {"size": _frame_text(given.get("size") or export.BUST_SIZE, "busts"), "mirror": bool(given.get("mirror")),
                         "head_widths": _number(given.get("head_widths"), "busts head_widths", *export.HEAD_WIDTHS_RANGE),
                         "expressions": _names(given.get("expressions"), ["portrait"] + [e["id"] for e in data["expressions"]],
                                               "busts expressions", []) or None}
        else:
            out[part] = {"size": _frame_text(given.get("size") or export.ICON_SIZE, "icons"),
                         "columns": _number(given.get("columns"), "icons columns", 1, 64, int)}
    if target == "rpgmaker":
        if out["field"] and (out["field"]["directions"] != list(DIRS) or "walk" not in out["field"]["clips"]):
            raise ValueError("RPG Maker MZ's character sheet is the walk in all four directions: field needs walk and down, "
                             "left, right, up")
        if out["busts"] and out["busts"]["size"] != f"{RM_FACE}x{RM_FACE}":
            raise ValueError(f"RPG Maker MZ's faces are {RM_FACE}x{RM_FACE}: set busts size to {RM_FACE}x{RM_FACE}")
    picks = raw.get("engines") or {}
    if not isinstance(picks, dict):
        raise ValueError("engines is an object: {portrait, edit, backup, items}")
    unknown = sorted(set(picks) - set(ENGINE_ROLES))
    if unknown:
        raise ValueError(f"engines: unknown {', '.join(unknown)} (known: {', '.join(ENGINE_ROLES)})")
    out["engines"] = {}
    for role, kind in ENGINE_ROLES.items():
        engine = picks.get(role) or None
        table = engines.IMAGE_ENGINES if kind == "image" else engines.EDIT_ENGINES
        if engine is not None and engine not in table:
            raise ValueError(f"engines {role}: {engine!r} is not an {kind} engine ({', '.join(table)})")
        out["engines"][role] = engine
    return out


class ProfileStore:
    """A game's own profiles, saved by name in the library folder (one JSON file the character library never reads)."""

    _lock = threading.Lock()

    def __init__(self, root):
        self.path = pathlib.Path(root) / STORE_FILE

    def _read(self):
        try:
            data = json.loads(atomic.read_text(self.path))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ValueError(f"Could not read the saved game profiles ({self.path.name}): {e}") from None
        return data.get("profiles", {}) if isinstance(data, dict) and isinstance(data.get("profiles"), dict) else {}

    def _write(self, profiles):
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"profiles": profiles}, indent=2), encoding="utf-8")
        atomic.replace(tmp, self.path)

    @staticmethod
    def _find(names, name):
        folded = {k.casefold(): k for k in names}
        return folded.get(" ".join(str(name or "").split()).casefold())

    def list(self, data):
        """Every profile, the built-in ones first: [{name, builtin, saved, profile}]."""
        out = [{"name": k, "builtin": True, "saved": None, "profile": clean_profile(v, data, k)} for k, v in builtin_profiles().items()]
        for k, v in sorted(self._read().items(), key=lambda kv: kv[0].casefold()):
            try:
                profile = clean_profile(v, data, k)
            except ValueError as e:                     # one bad entry (hand-edited, or from a newer Forge) does not hide the rest
                profile = {"name": k, "error": str(e)}
            out.append({"name": k, "builtin": False, "saved": v.get("saved"), "profile": profile})
        return out

    def get(self, name, data):
        """The cleaned profile by name, built-in or saved (case does not matter). KeyError when there is none."""
        builtin = builtin_profiles()
        key = self._find(builtin, name)
        if key is not None:
            return clean_profile(builtin[key], data, key)
        saved = self._read()
        key = self._find(saved, name)
        if key is None:
            raise NotFound(name)
        return clean_profile(saved[key], data, key)

    def save(self, raw, data, name=None):
        profile = clean_profile(raw, data, name)
        if self._find(builtin_profiles(), profile["name"]) is not None:
            raise ValueError(f"{profile['name']!r} is a built-in profile's name: save yours under another name")
        with self._lock:
            saved = self._read()
            key = self._find(saved, profile["name"])
            if key is not None:
                saved.pop(key)                          # saving "mygame" over "MyGame" renames it
            entry = {k: v for k, v in profile.items() if k != "name"}
            entry["saved"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
            saved[profile["name"]] = entry
            self._write(saved)
        return profile

    def delete(self, name):
        if self._find(builtin_profiles(), name) is not None:
            raise ValueError(f"{name!r} is built in and cannot be deleted")
        with self._lock:
            saved = self._read()
            key = self._find(saved, name)
            if key is None:
                raise NotFound(name)
            saved.pop(key)
            self._write(saved)
        return key


def resolve(value, root, data):
    """A cleaned profile from a profile object or a profile's name. ValueError in words when there is none by that name."""
    if isinstance(value, dict):
        return clean_profile(value, data)
    store = ProfileStore(root)
    try:
        return store.get(value, data)
    except KeyError:
        names = ", ".join(p["name"] for p in store.list(data))
        raise ValueError(f"No game profile called {value!r} (there are: {names})") from None


# ---- the kit --------------------------------------------------------------------------------------------------------------
class _Kit:
    """What one build collects: the files, each part's record, what is missing and what to look at."""

    def __init__(self, lib, npc, profile, data, stem, res):
        self.lib, self.npc, self.profile, self.data, self.stem, self.res = lib, npc, profile, data, stem, res
        self.files, self.parts, self.missing, self.notes, self.groups, self.preview = {}, {}, [], [], [], []
        self.palette = pixelkit.PaletteStore(lib.root).palette(profile["palette"]) if profile["palette"] else None
        self.clips = (npc.get("assets") or {}).get("animations") or {}
        picks = profile["engines"]
        label = {role: (engines.IMAGE_ENGINES if kind == "image" else engines.EDIT_ENGINES)[picks[role]]["label"]
                 for role, kind in ENGINE_ROLES.items() if picks.get(role)}
        self.allowed = {"portrait": [label[r] for r in ("portrait",) if r in label],
                        "edit": [label[r] for r in ("edit", "backup") if r in label],
                        "items": [label[r] for r in ("items",) if r in label]}
        self._engine_notes = {}

    def look(self, palette=None, outline_color=None):
        """The pixel-art options every part is exported with."""
        out = {"outline": self.profile["outline"]}
        if self.palette is not None:
            out["palette"] = palette or self.palette
            if outline_color or self.profile["outline_color"]:
                out["outline_color"] = outline_color or self.profile["outline_color"]
        return out

    def limited(self, make):
        """make(look) -> (result, [png bytes]); with the profile's colour limit, made twice: once in the whole palette, to
        pick the colours the part's pictures need most, then in those colours alone, so every picture of the part shares
        them (as a sprite's palette is shared) and the outline keeps its colour."""
        result, pngs = make(self.look())
        if not (self.palette is not None and self.profile["max_colors"]):
            return result
        images = [Image.open(io.BytesIO(p)).convert("RGBA") for p in pngs]
        outline = None
        if self.profile["outline"]:
            outline = self.profile["outline_color"] or pixelkit.hex_of(self.palette.rgb[self.palette.darkest()])
        _, report = pixelkit.lock(images, self.palette, self.profile["max_colors"], bool(outline), outline)
        if len(report["colors_used"]) < 2:              # a part of one colour: nothing to share
            return result
        subset = pixelkit.Palette(report["colors_used"], self.palette.name)
        return make(self.look(subset, outline))[0]

    def check_engines(self, what, names, role):
        """Note a picture drawn with an engine the profile does not name for it."""
        allowed = self.allowed[role]
        self.groups.append(list(names))
        if not allowed:
            return
        for name in names:
            if name not in allowed and name not in media.UPLOADS:
                self._engine_notes.setdefault((name, " or ".join(allowed)), []).append(what)

    def engine_notes(self):
        return [f"{_join(whats)} {'was' if len(whats) == 1 else 'were'} drawn by {name}, not this profile's {allowed}"
                for (name, allowed), whats in self._engine_notes.items()]

    def add(self, folder, files, drop=()):
        for name, data in files.items():
            if name not in drop:
                self.files[f"{folder}/{name}"] = data


def _join(words):
    words = list(dict.fromkeys(words))
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _clip_label(data, clip_id, small):
    label = data["animations"]["clips"][clip_id]["label"].replace(" (experimental)", "")
    return f"{label[0].lower()}{label[1:]}" + (", small body" if small else "")


def _seen(directions):
    return _join([SEEN_FROM[d] for d in directions])


def _present(kit, part, spec, clip_ids, small=False):
    """[(clip, stored id, meta, directions, label)] for the clips a part has, naming what it lacks."""
    present = []
    for clip_id in clip_ids:
        stored = SMALL + clip_id if small else clip_id
        meta = kit.clips.get(stored)
        label = _clip_label(kit.data, clip_id, small)
        if not meta or not meta.get("files"):
            kit.missing.append(f"No {label} yet: make it in the Animation panel" + (" with the small body" if small else ""))
            continue
        directions = [d for d in spec["directions"] if d in meta["files"]]
        lacking = [d for d in spec["directions"] if d not in meta["files"]]
        if lacking:
            kit.missing.append(f"The {label} has no view {_seen(lacking)} ({', '.join(lacking)}): make it again with "
                               f"{'it' if len(lacking) == 1 else 'them'}")
        if directions:
            present.append((clip_id, stored, meta, directions, label))
    return present


def _figure_height(kit, present, w, h, spec):
    """One figure height for every clip of a part: the profile's, or with `fit` the largest at which nothing in any of them
    is cut off (each clip's figure stands its own height on the working canvas: a battle pose's is smaller)."""
    if not spec["fit"]:
        return spec["figure_height"]
    heights = []
    for _clip, _stored, meta, directions, _label in present:
        boxes = [b for d in directions for rel in meta["files"][d]
                 if (b := export.figure_box(Image.open(kit.lib.resolve(kit.npc["id"], rel)).convert("RGBA")))]
        heights.append(export.layout(w, h, boxes, spec["figure_height"], spec["feet_gap"], True,
                                     meta.get("figure_h") or FIGURE_H)["figure_height"])
    return min(heights)


def _clip_notes(kit, meta, label, directions):
    shown = [d for d in (meta.get("experimental_directions") or []) if d in directions]
    if shown:
        kit.notes.append(f"The {label} {_seen(shown)} is experimental: not yet judged to read on 5 of 6 test characters")
    if meta.get("stale"):
        kit.notes.append(f"The {label} is out of date (what it was drawn from has changed): make it again")
    if meta.get("front") == "sprite" and "down" in directions:
        kit.notes.append(f"The {label}'s front still stands in the sprite's A-pose (it was made before the relaxed front "
                         f"view): make it again")


def _export_clips(kit, present, w, h, spec, preset, look, figure_height):
    """{stored id: (files, atlas)} for each clip, exported at one figure height in `look`."""
    out = {}
    for _clip, stored, _meta, directions, _label in present:
        options = {"frame": f"{w}x{h}", "dirs": directions, "figure_height": figure_height,
                   "feet_gap": spec["feet_gap"], "name": kit.stem, **look}
        files = export.build(kit.lib, kit.npc, stored, preset, options)
        out[stored] = (files, json.loads(files[f"{kit.stem}_{stored}.json"]))
    return out


def _pngs(groups):
    return [data for files in groups for name, data in files.items() if name.endswith(".png")]


def _clip_part(kit, part):
    """The field or battle part in Godot's or plain PNG's layout."""
    spec = kit.profile[part]
    small = spec["body"] == "small"
    present = _present(kit, part, spec, spec["clips"], small)
    if not present:
        return
    w, h, _ = export.frame_size(spec["frame"], 0)
    figure_height = _figure_height(kit, present, w, h, spec)
    preset = "godot" if kit.profile["target"] == "godot" else "atlas"

    def make(look):
        built = _export_clips(kit, present, w, h, spec, preset, look, figure_height)
        return {"built": built, "files": {n: d for files, _ in built.values() for n, d in files.items()}}, \
            _pngs(files for files, _ in built.values())

    built = kit.limited(make)["built"]
    record = {"frame": [w, h], "body": spec["body"], "directions": spec["directions"], "clips": {}}
    anims, warnings = [], []
    for clip_id, stored, meta, directions, label in present:
        files, atlas = built[stored]
        kit.add(part, files, drop=("preview.html", f"{kit.stem}.tres"))
        figure = atlas.get("figure") or {}
        record.setdefault("figure_height", figure.get("figure_height"))
        record.setdefault("feet_gap", figure.get("feet_gap"))
        record.setdefault("anchor", atlas["anchor"])
        warnings += [f"The {label}: {w_}" for w_ in figure.get("warnings", [])]
        names = {}
        for name, a in atlas["animations"].items():
            short = clip_id + name[len(stored):]            # the small body's small_walk_down plays as walk_down
            names[short] = name
            anims.append({"name": short, "godot_name": short, "image": f"{part}/{a['image']}", "x": a["x"], "y": a["y"], "w": w,
                          "h": h, "frames": a["frames"], "fps": a["fps"], "loop": atlas["loop"]})
        used = {d: licences.animation_engines(meta, d) for d in directions}
        for d, drawn_by in used.items():
            kit.check_engines(f"the {label} {SEEN_FROM[d]}", drawn_by, "edit")
        _clip_notes(kit, meta, label, directions)
        record["clips"][clip_id] = {"stored_as": stored, "label": label, "directions": directions, "frames": meta["frames"],
                                    "fps": meta["fps"], "loop": meta["loop"], "json": f"{part}/{kit.stem}_{stored}.json",
                                    "images": sorted({f"{part}/{a['image']}" for a in atlas["animations"].values()}),
                                    "animations": names,
                                    "experimental_directions": [d for d in meta.get("experimental_directions") or [] if d in directions],
                                    "engines": used}
        if atlas.get("palette"):
            record["palette"] = atlas["palette"]
    kit.notes += list(dict.fromkeys(warnings))
    if kit.profile["target"] == "godot":
        tres = f"{part}/{kit.stem}_{part}.tres"
        kit.files[tres] = export._tres([{**a, "image": a["image"].split("/", 1)[1]} for a in anims], f"{kit.res}/{part}").encode()
        record["spriteframes"] = tres
    kit.parts[part] = record
    kit.preview.append((part.capitalize(), anims))


def _busts_part(kit):
    spec = kit.profile["busts"]
    faces = export._faces(kit.npc)
    if "portrait" not in faces:
        kit.missing.append("No portrait yet: the dialog faces are cut from the portrait and its expressions")
        return
    if len(faces) == 1:
        kit.notes.append("Only the portrait has a dialog face: make expressions for more")
    wanted = spec["expressions"]
    if wanted:
        lacking = [e for e in wanted if e not in faces]
        if lacking:
            kit.missing.append(f"No {_join(lacking)} picture for a dialog face: make {'it' if len(lacking) == 1 else 'them'} "
                               f"in the Expressions panel")
        wanted = [e for e in wanted if e in faces]
        if not wanted:                                   # none of the faces asked for yet: not every face instead
            return
    rpg = kit.profile["target"] == "rpgmaker"
    options = {"size": spec["size"], "mirror": spec["mirror"] and not rpg, "head_widths": spec["head_widths"],
               "expressions": wanted, "name": kit.stem, "res_path": f"{kit.res}/busts"}

    def make(look):
        files = export.build_busts(kit.lib, kit.npc, {**options, **look})
        return {"files": files}, [d for n, d in files.items() if n.endswith(".png") and "_bust_" in n]

    try:
        files = kit.limited(make)["files"]
    except ValueError as error:
        if not str(error).startswith("No bust could be made"):
            raise
        kit.missing.append(str(error))                   # no face could be cut out: the other parts are kept
        return
    record = json.loads(files[f"{kit.stem}_busts.json"])
    for face, why in record["skipped"].items():
        kit.missing.append(f"No {face} dialog face: {why}")
    kit.notes += record["warnings"]
    for face in record["order"]:
        meta, edit = faces[face]
        kit.check_engines(f"the {face} picture", [licences.picture_engine(meta, edit=edit)], "edit" if edit else "portrait")
    w, h = record["frame"]
    if rpg:
        _rpg_faces(kit, files, record, w, h)
        return
    kit.add("busts", files, drop=("preview.html",))
    kit.parts["busts"] = {"frame": [w, h], "order": record["order"], "mirrored": record["mirrored"],
                          "sheet": f"busts/{record['sheet']}", "json": f"busts/{kit.stem}_busts.json",
                          **({"spriteframes": f"busts/{kit.stem}_busts.tres"} if kit.profile["target"] == "godot" else {}),
                          **({"palette": record["palette"]} if record.get("palette") else {})}
    kit.preview.append(("Dialog faces", [{"name": c, "image": f"busts/{record['sheet']}", "x": cell["x"], "y": cell["y"], "w": w, "h": h,
                                   "frames": 1, "fps": 1, "loop": False} for c, cell in record["busts"].items()]))


def _icons_part(kit, store, items):
    spec = kit.profile["icons"]
    if not items:
        kit.notes.append("No item icons: pick items (their main pictures in the Items tab) to add them")
        return
    rpg = kit.profile["target"] == "rpgmaker"
    columns = spec["columns"] or (RM_ICON_COLUMNS if rpg else None)
    stem = f"{kit.stem}-icons"
    options = {"size": spec["size"], "columns": columns, "name": stem}

    def make(look):
        files = export.build_icons(kit.lib, store, items, {**options, **look})
        return {"files": files}, [d for n, d in files.items() if n.endswith("_icon.png")]

    try:
        files = kit.limited(make)["files"]
    except ValueError as error:
        if not str(error).startswith("No icon could be made"):
            raise
        kit.missing.append(str(error))                   # no picked item has a picture to cut an icon from: the other
        return                                           # parts are kept
    record = json.loads(files[f"{stem}.json"])
    for slug, why in record["skipped"].items():
        kit.missing.append(f"No {slug} icon: {why}")
    by_id = {item["id"]: item for item in items}
    for slug in record["order"]:
        hero = (by_id[record["icons"][slug]["item_id"]].get("assets") or {}).get("hero") or {}
        kit.check_engines(f"the {slug} item picture", [licences.picture_engine(hero)], "items")
    kit.add("icons", files)
    w, h = record["frame"]
    kit.parts["icons"] = {"frame": [w, h], "order": record["order"], "columns": record["columns"],
                          "sheet": f"icons/{record['sheet']}", "json": f"icons/{stem}.json"}
    if rpg:
        kit.parts["icons"]["note"] = f"RPG Maker MZ's IconSet.png holds {RM_ICON_COLUMNS} icons to a row: paste these into it"
    kit.preview.append(("Item icons", [{"name": s, "image": f"icons/{record['sheet']}", "x": c["x"], "y": c["y"], "w": w, "h": h,
                                   "frames": 1, "fps": 1, "loop": False} for s, c in record["icons"].items()]))


# ---- RPG Maker MZ ---------------------------------------------------------------------------------------------------------
def _cells(png, w, h):
    """[[frame, ...] per row] cut from a grid sheet."""
    sheet = Image.open(io.BytesIO(png)).convert("RGBA")
    return [[sheet.crop((x, y, x + w, y + h)) for x in range(0, sheet.width, w)] for y in range(0, sheet.height, h)]


def _pick(count, quarters):
    """Frame indices for a clip of `count` frames from indices given for a 4-frame clip."""
    return [min(count - 1, round(q * count / 4)) for q in quarters]


def _rpg_field(kit):
    spec = kit.profile["field"]
    small = spec["body"] == "small"
    others = [c for c in spec["clips"] if c != "walk"]
    if others:
        kit.notes.append(f"RPG Maker MZ's character sheet holds the walk only: the {_join(others)} {'is' if len(others) == 1 else 'are'} not in it")
    present = _present(kit, "field", spec, ["walk"], small)
    if not present or present[0][3] != list(DIRS):
        return
    _clip, stored, meta, _dirs, label = present[0]
    w, h, _ = export.frame_size(spec["frame"], 0)
    figure_height = _figure_height(kit, present, w, h, spec)

    def make(look):
        built = _export_clips(kit, present, w, h, spec, "atlas", look, figure_height)
        return {"built": built, "files": built[stored][0]}, _pngs([built[stored][0]])

    files, atlas = kit.limited(make)["built"][stored]
    _keep_palette_reports(kit, "characters", files)
    rows = _cells(files[f"{kit.stem}_{stored}.png"], w, h)
    picks = _pick(meta["frames"], (0, 1, 2))
    sheet = Image.new("RGBA", (3 * w, 4 * h), (0, 0, 0, 0))
    for r, row in enumerate(rows):
        for c, i in enumerate(picks):
            sheet.paste(row[i], (c * w, r * h))
    engines_ = sorted({n for d in DIRS for n in licences.animation_engines(meta, d)})
    image = f"characters/${kit.stem}.png"
    kit.files[image] = media.png(sheet, models=engines_, optimize=True)
    for d in DIRS:
        kit.check_engines(f"the {label} {SEEN_FROM[d]}", licences.animation_engines(meta, d), "edit")
    _clip_notes(kit, meta, label, list(DIRS))
    kit.notes += [f"The {label}: {w_}" for w_ in (atlas.get("figure") or {}).get("warnings", [])]
    kit.parts["field"] = {"frame": [w, h], "body": spec["body"], "image": image, "rows": list(DIRS),
                          "frames_from_clip": picks, "played": RM_WALK_PLAY, "figure_height": atlas["figure"]["figure_height"],
                          "feet_gap": atlas["figure"]["feet_gap"], **({"palette": atlas["palette"]} if atlas.get("palette") else {}),
                          "note": f"The {meta['frames']}-frame walk's two steps and its passing step; RPG Maker plays them "
                                  "2nd, 3rd, 2nd, 1st, and stands on the 2nd"}
    kit.preview.append(("Field (RPG Maker character sheet)", [
        {"name": d, "image": image, "cells": [[c * w, r * h] for c in RM_WALK_PLAY], "w": w, "h": h, "fps": meta["fps"], "loop": True}
        for r, d in enumerate(DIRS)]))


def _keep_palette_reports(kit, folder, files):
    """An RPG Maker sheet is packed from the clips' exports: keep their palette reports beside it, so what the palette
    had no colour for is named in kit.json as it is for a Godot kit."""
    for name, data in files.items():
        if name.endswith("_palette.json"):
            kit.files[f"{folder}/{name}"] = data


def _rpg_faces(kit, files, record, w, h):
    columns, rows = RM_FACE_GRID
    per_sheet = columns * rows
    faces, sheets = {}, []
    for start in range(0, len(record["order"]), per_sheet):
        chunk = record["order"][start:start + per_sheet]
        sheet = Image.new("RGBA", (columns * w, rows * h), (0, 0, 0, 0))
        name = f"faces/{kit.stem}.png" if not start else f"faces/{kit.stem}_{start // per_sheet + 1}.png"
        for i, face in enumerate(chunk):
            sheet.paste(Image.open(io.BytesIO(files[record["busts"][face]["file"]])).convert("RGBA"), (i % columns * w, i // columns * h))
            faces[face] = {"file": name, "index": i}
        kit.files[name] = media.png(sheet, models=record["provenance"]["engines"], optimize=True)
        sheets.append(name)
    if record.get("palette"):
        kit.files[f"faces/{kit.stem}_palette.json"] = files[f"{kit.stem}_busts_palette.json"]
    kit.parts["busts"] = {"frame": [w, h], "sheets": sheets, "faces": faces, "order": record["order"],
                          "note": "RPG Maker MZ's face index counts across the top row, then the bottom row"}
    kit.preview.append(("Faces (RPG Maker)", [{"name": f, "image": c["file"], "x": c["index"] % columns * w,
                                               "y": c["index"] // columns * h, "w": w, "h": h, "frames": 1, "fps": 1, "loop": False}
                                              for f, c in faces.items()]))


def _rpg_battler(kit):
    spec = kit.profile["battle"]
    wanted = list(dict.fromkeys(m[2] for m in RM_MOTIONS))
    have = [c for c in wanted if c in spec["clips"] or c == "walk"]
    present = []
    for clip_id in have:                                 # quietly: a missing pose is named once, below, with its stand-in
        meta = kit.clips.get(clip_id)
        if meta and meta.get("files"):
            sides = [d for d in ("left", "right") if d in meta["files"]]
            if sides:
                present.append((clip_id, clip_id, meta, sides, _clip_label(kit.data, clip_id, False)))
    if not any(p[0] != "walk" for p in present):
        kit.missing.append("No battle poses yet: make them in the Animation panel, seen from the side")
        return
    w, h, _ = export.frame_size(spec["frame"], 0)
    figure_height = _figure_height(kit, present, w, h, spec)

    def make(look):
        built = _export_clips(kit, present, w, h, spec, "atlas", look, figure_height)
        return {"built": built, "files": {n: d for files, _ in built.values() for n, d in files.items()}}, \
            _pngs(files for files, _ in built.values())

    built = kit.limited(make)["built"]
    frames = {}
    for clip_id, stored, meta, sides, label in present:
        files, atlas = built[stored]
        _keep_palette_reports(kit, "sv_actors", files)
        rows = _cells(files[f"{kit.stem}_{stored}.png"], w, h)
        frames[clip_id] = {d: rows[i] for i, d in enumerate(sides)}
        for d, side in list(frames[clip_id].items()):
            other = "right" if d == "left" else "left"
            frames[clip_id].setdefault(other, [ImageOps.mirror(f) for f in side])
        for d in sides:
            kit.check_engines(f"the {label} {SEEN_FROM[d]}", licences.animation_engines(meta, d), "edit")
        _clip_notes(kit, meta, label, sides)
        kit.notes += [f"The {label}: {w_}" for w_ in (atlas.get("figure") or {}).get("warnings", [])]
    columns, rows_ = RM_SV_GRID
    sheet = Image.new("RGBA", (columns * w, rows_ * h), (0, 0, 0, 0))
    motions, stood_in, anims = {}, [], []
    fallback = "battle_idle" if "battle_idle" in frames else next(iter(frames))
    image = f"sv_actors/{kit.stem}.png"
    for index, (motion, loop, clip_id, quarters, facing) in enumerate(RM_MOTIONS):
        source = clip_id if clip_id in frames else fallback
        cut = frames[source][facing]
        picks = _pick(len(cut), quarters)
        x0, y = index // rows_ * 3 * w, index % rows_ * h
        for c, i in enumerate(picks):
            sheet.paste(cut[i], (x0 + c * w, y))
        motions[motion] = {"index": index, "loops": loop, "from": source, "frames": picks, "facing": facing,
                           "stand_in": source != clip_id or motion in RM_STAND_INS}
        if source != clip_id:
            stood_in.append(f"{motion} (no {_clip_label(kit.data, clip_id, False)} yet)")
        anims.append({"name": motion, "image": image, "cells": [[x0 + c * w, y] for c in ([0, 1, 2, 1] if loop else [0, 1, 2])],
                      "w": w, "h": h, "fps": 4, "loop": loop})
    used = sorted({n for _c, _s, meta, sides, _l in present for d in sides for n in licences.animation_engines(meta, d)})
    kit.files[image] = media.png(sheet, models=used, optimize=True)
    if stood_in:
        kit.missing.append(f"The side-view battler stands in the {fallback.replace('_', ' ')} for {_join(stood_in)}: make those poses")
    stand_ins = ", ".join(f"{motion} from the {clip.replace('_', ' ')}" for motion, clip in RM_STAND_INS.items())
    kit.parts["battle"] = {"frame": [w, h], "image": image, "grid": list(RM_SV_GRID), "motions": motions,
                           "figure_height": built[present[0][1]][1]["figure"]["figure_height"],
                           "note": "Each motion is 3 frames; RPG Maker plays a looping one 1st, 2nd, 3rd, 2nd and the others "
                                   "1st, 2nd, 3rd. The battler faces left (it steps forward to the left) and runs off to the "
                                   "right when it escapes (assumed from how the engine moves it: not stated in the help). "
                                   f"Motions Forge has no pose for are cut from the nearest one: {stand_ins}"}
    kit.preview.append(("Side-view battler (RPG Maker)", anims))


# ---- the build ------------------------------------------------------------------------------------------------------------
PART_OF_FOLDER = {"characters": "field", "sv_actors": "battle", "faces": "busts"}     # RPG Maker's folders, named as the parts
def build(lib, npc, profile, data=None, store=None, items=None, name=None, res_path=None):
    """{filename: bytes}: one character's kit in a game profile (a profile object or a profile's name). `store` and `items`
    (item records from npcgen/itemstore.py) add item icons. Raises ValueError in words when the profile cannot be used
    or the character has nothing the kit can hold."""
    return _build(lib, npc, profile, data, store, items, name, res_path)[0]


def look(lib, npc, profile, data=None, store=None, items=None):
    """What the page shows before the download, with the kit made as `build` makes it: {"kit": kit.json's record,
    "preview": {"scale", "parts": [{title, anims: [{name, image, w, h, fps, cells}]}]}, "images": {image: a data: URL}}."""
    files, parts = _build(lib, npc, profile, data, store, items)
    preview = _preview_data(parts)
    images = {a["image"]: "data:image/png;base64," + base64.b64encode(files[a["image"]]).decode()
              for part in preview["parts"] for a in part["anims"]}
    return {"kit": json.loads(files["kit.json"]), "preview": preview, "images": images}


def _build(lib, npc, profile, data=None, store=None, items=None, name=None, res_path=None):
    data = data or roll.load_data()
    profile = resolve(profile, lib.root, data)
    full = f'{npc["profile"]["first_name"]} {npc["profile"]["last_name"]}'.strip()
    stem = export.slugify(name or full.replace(" ", "-"))
    kit = _Kit(lib, npc, profile, data, stem, export._resource_path(res_path, f"res://{stem}"))
    rpg = profile["target"] == "rpgmaker"
    if profile["field"]:
        _rpg_field(kit) if rpg else _clip_part(kit, "field")
    if profile["battle"]:
        _rpg_battler(kit) if rpg else _clip_part(kit, "battle")
    if profile["busts"]:
        _busts_part(kit)
    if profile["icons"]:
        _icons_part(kit, store, items)
    if not kit.parts:
        raise ValueError(f"Nothing to put in the {profile['name']} kit yet: " + "; ".join(kit.missing))
    kit.notes += kit.engine_notes()
    seen = set()
    for name_, data_ in list(kit.files.items()):                   # what the palette had no colour for, once per part and colour
        if name_.endswith("_palette.json"):
            part = PART_OF_FOLDER.get(name_.split("/")[0], name_.split("/")[0])
            for warning in json.loads(data_)["report"]["warnings"]:
                key = (part, warning.split(" of the figure, ", 1)[-1].split(" (", 1)[0])
                if key not in seen:
                    seen.add(key)
                    kit.notes.append(f"{part.capitalize()}: {warning}")
    rating = licences.picture_report(kit.groups, "kit pictures")
    used = sorted({e for group in kit.groups for e in group})
    record = {
        "kit": 1, "character": full, "npc_id": npc["id"], "style": npc.get("style"), "profile": profile,
        "target": profile["target"], "palette": ({"name": kit.palette.name, "colors": kit.palette.hexes} if kit.palette else None),
        "parts": kit.parts, "missing": kit.missing, "notes": list(dict.fromkeys(kit.notes)),
        "provenance": {"generator": "NPC Forge", "ai_generated": media.ai_made(used), "engines": used, "models": rating["models"],
                       "verdict": rating["verdict"], "unknown": rating["unknown"],
                       "note": ("AI-generated. " if media.ai_made(used) else "") + "Review for suitability before shipping."},
        "files": sorted(kit.files) + ["kit.json", "preview.html"],
    }
    kit.files["kit.json"] = json.dumps(record, indent=2).encode()
    kit.files["preview.html"] = _preview(f"{full}: {profile['name']} kit", kit.preview, record)
    return kit.files, kit.preview


_PREVIEW = """<!doctype html>
<meta charset="utf-8"><title>__TITLE__</title>
<style>
body{font:14px system-ui,sans-serif;background:#f4f1ea;color:#1d2330;margin:24px}
h1{font-size:18px;margin:0 0 4px}h2{font-size:15px;margin:22px 0 8px}p,li{color:#5b6472}p{margin:0 0 12px}
.grid{display:flex;flex-wrap:wrap;gap:12px}.cell{background:#fff;border:1px solid #e2dccf;border-radius:10px;padding:8px;text-align:center;font-size:12px}
canvas{display:block;image-rendering:pixelated;background:repeating-conic-gradient(#e6e0d2 0 25%,#f3efe6 0 50%) 50%/16px 16px}
</style>
<h1>__TITLE__</h1><p>At 4x, each animation at its own frame rate. Made with NPC Forge.</p>
__LISTS__
<div id="parts"></div>
<script>
const DATA = __DATA__;
const cache = {};
const load = src => cache[src] || (cache[src] = new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = src; }));
for (const part of DATA.parts) {
  const h = document.createElement('h2'); h.textContent = part.title; document.getElementById('parts').append(h);
  const grid = document.createElement('div'); grid.className = 'grid'; document.getElementById('parts').append(grid);
  for (const a of part.anims) {
    const cell = document.createElement('div'); cell.className = 'cell';
    const c = document.createElement('canvas'); c.width = a.w * DATA.scale; c.height = a.h * DATA.scale;
    cell.append(c, a.name); grid.append(cell);
    const ctx = c.getContext('2d'); ctx.imageSmoothingEnabled = false;
    load(a.image).then(img => { let f = 0; const draw = () => { const [x, y] = a.cells[f]; ctx.clearRect(0, 0, c.width, c.height);
      ctx.drawImage(img, x, y, a.w, a.h, 0, 0, c.width, c.height); f = (f + 1) % a.cells.length; };
      draw(); if (a.cells.length > 1) setInterval(draw, 1000 / a.fps); });
  }
}
</script>
"""


def _preview_data(parts):
    return {"scale": PREVIEW_SCALE, "parts": [
        {"title": t, "anims": [{"name": a["name"], "image": a["image"], "w": a["w"], "h": a["h"], "fps": a["fps"],
                                "cells": a.get("cells") or [[a["x"] + i * a["w"], a["y"]] for i in range(a["frames"])]} for a in anims]}
        for t, anims in parts]}


def _preview(title, parts, record):
    data = _preview_data(parts)
    lists = "".join(f"<h2>{html.escape(head)}</h2><ul>" + "".join(f"<li>{html.escape(line)}</li>" for line in lines) + "</ul>"
                    for head, lines in (("Missing", record["missing"]), ("To look at", record["notes"])) if lines)
    return (_PREVIEW.replace("__TITLE__", html.escape(title)).replace("__LISTS__", lists)
            .replace("__DATA__", export._script_json(data)).encode())


def summary(files):
    """Lines for the command line: what the kit holds, what is missing and what to look at."""
    record = json.loads(files["kit.json"])
    lines = [f'{record["character"]}: the {record["profile"]["name"]} kit ({TARGETS[record["target"]].split(":")[0]})']
    for part, info in record["parts"].items():
        w, h = info["frame"]
        what = ", ".join(info.get("clips") or info.get("order") or info.get("motions") or [info.get("image", "")])
        lines.append(f"  {part}: {w}x{h}" + (f", {what}" if what else ""))
    lines += [f"  missing: {m}" for m in record["missing"]]
    lines += [f"  look at: {n}" for n in record["notes"]]
    return lines
