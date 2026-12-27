"""Validation of generation requests, shared by the web server and the CLI. Raises ValueError with readable messages."""
import base64
import binascii
import copy
import io
import re

from PIL import Image, ImageOps

from . import anim as animation
from . import bodymaker
from . import cleanup3d
from . import engines
from . import hardware
from . import head3d
from . import import3d
from . import living
from . import media
from . import prompts
from . import rig3d
from . import sheet as sheet_module
from . import three_d
from .jobs import DEFAULT_OPTIONS
from .voice import batch as voice_batch

DIRECTION_ORDER = ("down", "left", "right", "up")
MAX_PHOTO_DIMENSION = 2048          # a safety net; the browser already crops/downscales before it ever uploads
_DATA_URL_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,")


def _object(value, label):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _list(value, label):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{label} must be a list")
    return value


def _boolean(raw, key, default=False):
    if key not in raw:
        return default
    if not isinstance(raw[key], bool):
        raise ValueError(f"{key} must be true or false")
    return raw[key]


def _unique_known(values, known):
    """Keep known values in request order, once. Duplicate requests must not duplicate expensive GPU work."""
    out = []
    for value in values:
        if isinstance(value, str) and value in known and value not in out:
            out.append(value)
    return out


def clean_animations(raw, data):
    """Validate an animation request and add what the job planner needs (the kind of each clip)."""
    raw = _object(raw, "animations")
    spec = data["animations"]
    names = _list(raw.get("clips"), "clips")
    small_names = [c for c in names if isinstance(c, str) and c.startswith(animation.SMALL)]
    if small_names:                                      # the small body's clips by their stored names ('small_walk'), as a regenerate asks
        if len(small_names) != len(names) or raw.get("body") not in (None, "small"):
            raise ValueError("One body per request: ask for the small body's clips ('small_walk') or the normal body's ('walk'), not both")
        names, body = [c[len(animation.SMALL):] for c in names], "small"
    else:
        body = raw.get("body") or "normal"
    if body not in ("normal", "small"):
        raise ValueError(f"Unknown body {body!r}: normal, or small (a big head, about 2.5 heads tall, for field sprites of 32 px or less)")
    clips = _unique_known(names, spec["clips"])
    if not clips:
        raise ValueError("Pick at least one animation clip")
    if body == "small":
        others = [c for c in clips if c not in spec["small_body"]["clips"]]
        if others:
            raise ValueError(f"The small body is for field sprites: it makes {', '.join(spec['small_body']['clips'])}, not "
                             f"{', '.join(others)}. Make those with the normal body")
    sided = [c for c in clips if spec["clips"][c].get("views") == ["side"]]       # the cut-out walk: left and right only
    requested = raw.get("dirs")
    if requested is None:
        requested = ("left", "right") if len(sided) == len(clips) else DIRECTION_ORDER
    else:
        requested = _list(requested, "dirs")
    dirs = [d for d in DIRECTION_ORDER if d in requested]
    if not dirs:
        raise ValueError("Pick at least one direction")
    for clip_id in sided:
        others = [d for d in dirs if d not in ("left", "right")]
        if len(others) == len(dirs) or (others and len(sided) == len(clips)):
            raise ValueError(f"'{clip_id}' has side views only (left and right), so it cannot be made for {' or '.join(others)}: "
                             f"make the AI walk ('walk') for those")
    try:
        if isinstance(raw.get("frames"), bool) or isinstance(raw.get("candidates"), bool):
            raise ValueError
        frames = int(raw.get("frames") or 4)
        candidates = max(1, min(4, int(raw.get("candidates") or 1)))
    except (TypeError, ValueError):
        raise ValueError("Frames and candidates must be numbers") from None
    mirror = _boolean(raw, "mirror_left", True)
    generated = animation.generated_directions(dirs, mirror)
    own_frames = raw.get("clip_frames")                  # a frame count for one clip, e.g. the cut-out walk asked for with the AI walk
    if own_frames is not None and not isinstance(own_frames, dict):
        raise ValueError('clip_frames must be an object, for example {"walk_cutout": 16}')
    stray = sorted(set(own_frames or {}) - {c for c in clips if spec["clips"][c]["kind"] == "rigged"})
    if stray:
        raise ValueError(f"clip_frames is for the cut-out walk when it is in clips, not for {', '.join(map(str, stray))}")
    out = {}
    for clip_id in clips:
        clip = spec["clips"][clip_id]
        if clip["kind"] == "rigged":
            counts = animation.frame_counts(clip)
            others = [c for c in clips if spec["clips"][c]["kind"] == "generated"]
            own = (own_frames or {}).get(clip_id)
            if own is not None:
                if isinstance(own, bool) or not isinstance(own, int) or own not in counts:
                    raise ValueError(f"'{clip_id}' has no {own}-frame version (available: {', '.join(map(str, counts))})")
                count = own
            elif frames in counts:
                count = frames
            elif raw.get("frames") is None or others:    # the frame count was for the other clips: this one takes its own default
                count = clip["default_frames"]
            else:
                raise ValueError(f"'{clip_id}' has no {frames}-frame version (available: {', '.join(map(str, counts))})")
            gait = raw.get("gait") or clip["default_gait"]
            if not isinstance(gait, str) or gait not in clip["gaits"]:
                raise ValueError(f"Unknown gait {gait!r}: {', '.join(clip['gaits'])}")
            out.setdefault("clip_frames", {})[clip_id] = count
            out.setdefault("clip_dirs", {})[clip_id] = ["right"]          # drawn facing right; left is its mirror
            out["gait"] = gait
            continue
        if clip.get("guide"):                            # its poses are drawn, not worded: the same counts serve every direction
            if frames not in animation.frame_counts(clip):
                raise ValueError(f"'{clip_id}' has no {frames}-frame version (available: {', '.join(map(str, animation.frame_counts(clip)))})")
            continue
        if clip["kind"] == "generated":
            for d in generated:
                for weapon in clip.get("weapon_poses") or [None]:            # the attack is worded per weapon: every one must have it
                    have = animation.pose_table(spec, clip, d, weapon)
                    if str(frames) not in have:
                        raise ValueError(f"'{clip_id}' has no {frames}-frame version for {spec['directions'][d]['group']} views "
                                         f"(available: {', '.join(sorted(have, key=int)) or 'none'})")
    weapons = [w for w in spec.get("weapons", {}) if not w.startswith("_")]
    weapon = raw.get("weapon") or "auto"
    if weapon != "auto" and weapon not in weapons:
        raise ValueError(f"Unknown weapon {weapon!r}: auto (from the character's appearance), {', '.join(weapons)}")
    if any(spec["clips"][c].get("battle") for c in clips):              # every battle pose names the weapon
        out["weapon"] = weapon
    if any(spec["clips"][c].get("stance") for c in clips):              # the battle idle stands in a drawn ready stance
        out["ready_views"] = [animation.READY + d for d in generated]
    relaxed = any(spec["clips"][c].get("relaxed_front") or (spec["clips"][c].get("battle") and "relaxed" in spec["battle_refs"]["down"])
                  for c in clips)                                       # the idle's front, and the battle poses' front reference
    if body == "small":                                                 # its own front stands relaxed: no relaxed view to draw
        out["body"], relaxed = "small", False
    if raw.get("redraw") is not None:
        out["redraw"] = _redraw(raw["redraw"], body, generated, "down" in generated and relaxed, out)
    return {"clips": clips, "dirs": dirs, "frames": frames, "candidates": candidates, "mirror_left": mirror,
            "kinds": {c: spec["clips"][c]["kind"] for c in clips}, "front_relaxed": "down" in generated and relaxed, **out}


def _redraw(raw, body, generated, relaxed, out):
    """The reference views to draw again even though they exist (an animation request's 'redraw'): each must be one this request
    draws, as the job planner lists them. The small body's are 'small_<direction>' (or the direction alone)."""
    small = body == "small"
    rigged = [d for dirs in out.get("clip_dirs", {}).values() for d in dirs if d not in generated]
    drawn = ([animation.SMALL + "down"] if small else []) + ([animation.FRONT_RELAXED] if relaxed else []) + \
        [(animation.SMALL + d if small else d) for d in generated + rigged if d != "down"] + out.get("ready_views", [])
    views = []
    for name in _list(raw, "redraw"):
        if not isinstance(name, str):
            raise ValueError("redraw is a list of view names")
        view = animation.SMALL + name if small and not name.startswith(animation.SMALL) else name
        if view not in drawn:
            hint = (": the front is the sprite itself (make the sprite again, or redraw front_relaxed, the front with the arms at "
                    "the sides)" if view == "down" else "")
            raise ValueError(f"redraw: {name!r} is not a view this request draws{hint} (it draws: {', '.join(drawn) or 'none'})")
        views.append(view)
    return list(dict.fromkeys(views))


def clean_sheet(raw, data):
    """Validate a model-sheet request: which views to (re)draw, and the pose the full-body views stand in."""
    raw = _object(raw, "sheet")
    requested = raw.get("views")
    requested = _list(requested, "views") if requested is not None else sheet_module.VIEWS
    views = [v for v in sheet_module.VIEWS if v in requested]
    if not views:
        raise ValueError("Pick at least one model-sheet view")
    spec = data["sheet"]
    pose = raw.get("pose") or spec["default_pose"]
    if not isinstance(pose, str) or pose not in spec["poses"]:
        raise ValueError("Unknown pose: " + str(pose))
    return {"views": views, "pose": pose}


def clean_head(raw):
    """A detailed-head request: false (none), true (all four close-ups, then the model) or {"views": [...], "model": bool}
    for a part of it: one close-up drawn again, or the model rebuilt from the close-ups the head already has."""
    if raw is None or raw is False or raw == {}:
        return False
    if raw is True:
        return True
    raw = _object(raw, "head_3d")
    requested = raw.get("views")
    views = [v for v in head3d.VIEWS if v in (_list(requested, "views") if requested is not None else head3d.VIEWS)]
    model = _boolean(raw, "model", True)
    if not views and not model:
        raise ValueError("Pick a close-up to draw, or the head model")
    return {"views": views, "model": model}


def clean_assets(raw, data):
    raw = _object(raw, "assets")
    known = {e["id"] for e in data["expressions"]}
    assets = {
        "portrait": _boolean(raw, "portrait"),
        "sprite": _boolean(raw, "sprite"),
        "model_3d": _boolean(raw, "model_3d"),
        "rig_3d": _boolean(raw, "rig_3d"),
        "import_3d": clean_import(raw.get("import_3d")),  # a model made elsewhere, from one of ComfyUI's folders (npcgen/import3d.py)
        "body_3d": bodymaker.clean_request(raw.get("body_3d")),   # a designed body from the Body Designer, rigged and animated (npcgen/bodymaker.py)
        "head_3d": clean_head(raw.get("head_3d")),        # a detailed head: four close-ups and a separate model (npcgen/head3d.py)
        "refine_3d": _boolean(raw, "refine_3d"),
        "sharp_face": _boolean(raw, "sharp_face"),        # the clean-up with head close-ups (npcgen/headdetail.py)
        "smooth_eyes": _boolean(raw, "smooth_eyes"),      # the clean-up with the eye rings smoothed (npcgen/eyes.py)
        "match_hair": _boolean(raw, "match_hair"),        # the clean-up painting hair only from hair (npcgen/hairmask.py)
        "clean_hands": _boolean(raw, "clean_hands"),      # the clean-up with five-finger hands (npcgen/hands3d.py)
        "attach_head": _boolean(raw, "attach_head"),      # the clean-up with the detailed head's face laid over the model's (npcgen/headgraft.py)
        "check_3d": _boolean(raw, "check_3d"),            # a before/after check of the clean-up (npcgen/check3d.py)
        "best_3d": _boolean(raw, "best_3d"),              # the whole chain that came out best, ticked for each character (npcgen/best3d.py)
        "expressions": _unique_known(_list(raw.get("expressions"), "expressions"), known),
    }
    animations = raw.get("animations")
    if animations is not None and animations is not False and animations != {}:
        assets["animations"] = clean_animations(animations, data)
    sheet = raw.get("sheet")
    if sheet is not None and sheet is not False and sheet != {}:
        assets["sheet"] = clean_sheet(sheet, data)
    if _boolean(raw, "living"):
        assets["living"] = living.living_ids(data)       # the expressions it needs; the job adds only the missing ones
    voice = raw.get("voice")
    if voice is not None and voice is not False and voice != {}:
        assets["voice"] = voice_batch.clean_request(voice)    # each character's own voice job is built at submit time
    if assets["import_3d"] and (assets["model_3d"] or assets["best_3d"]):
        raise ValueError("Import a 3D model or generate one, not both")
    if assets["body_3d"] and (assets["model_3d"] or assets["best_3d"] or assets["import_3d"] or assets["rig_3d"] or assets["refine_3d"]):
        raise ValueError("A designed body is a 3D model with its own rig: ask for it on its own")
    if not (assets["portrait"] or assets["sprite"] or assets["model_3d"] or assets["import_3d"] or assets["body_3d"] or assets["rig_3d"] or assets["head_3d"]
            or assets["refine_3d"]
            or assets["sharp_face"] or assets["smooth_eyes"] or assets["match_hair"] or assets["clean_hands"] or assets["attach_head"] or assets["check_3d"] or assets["best_3d"] or assets["expressions"]
            or assets.get("animations") or assets.get("sheet") or assets.get("living") or assets.get("voice")):
        raise ValueError("Pick at least one asset to generate")
    return assets


def clean_import(raw):
    """A request to import a 3D model: {"model_file": a GLB in one of ComfyUI's folders, "clean": true | false | "auto" (close
    its holes and simplify it in ComfyUI), "detail": low | medium | high (how many faces that leaves)}, or None for no import.
    `clean` is settled by import3d.prepare once the file has been looked at."""
    if raw is None or raw is False or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ValueError("import_3d must be an object")
    clean = raw.get("clean", "auto")
    if clean not in (True, False, "auto"):
        raise ValueError("import_3d.clean must be true, false or \"auto\"")
    return {"model_file": import3d.canonical(raw.get("model_file")), "clean": clean, "detail": three_d.clean_quality(raw.get("detail"))}


def _opened_upright(data):
    """The picture in some uploaded bytes, turned the way it is meant to be seen. ValueError when there is none."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))      # phone photos carry EXIF rotation; PIL does not auto-apply it
        image.load()
    except Exception:
        raise ValueError("That does not look like a valid image") from None
    return image


def _within(image, side):
    if max(image.size) > side:
        image.thumbnail((side, side), Image.LANCZOS)
    return image


def clean_picture(data):
    """A finished picture from the owner's computer, as (PNG bytes, whether parts of it are see-through). Its shape and its
    transparency stay; only one larger than MAX_PHOTO_DIMENSION is made smaller. ValueError for a file that is not a picture."""
    image = _opened_upright(data)
    clear = "A" in image.getbands() or "transparency" in image.info
    image = _within(image.convert("RGBA" if clear else "RGB"), MAX_PHOTO_DIMENSION)
    if clear and image.getchannel("A").getextrema()[0] == 255:
        image, clear = image.convert("RGB"), False
    return media.png(image, models=[], ai_generated=False), clear


def clean_photo(raw):
    """A client-submitted data URL (or bare base64), decoded into normalised, EXIF-corrected PNG bytes.

    Raises ValueError on anything that is not a real, decodable image -- the same contract every other clean_*
    helper in this module has, so npcgen/api can turn it into a 400 the same way it does for the rest.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("No image data was sent")
    text = _DATA_URL_RE.sub("", raw.strip())
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("Photo data is not valid base64") from None
    if not data:
        raise ValueError("No image data was sent")
    image = _within(_opened_upright(data).convert("RGB"), MAX_PHOTO_DIMENSION)
    return media.png(image, ai_generated=False), list(image.size)


EDIT_PARTS = ("setting", "style", "freeform", "morphology")      # beside the profile and the appearance, which are merged field by field


def merge_edit(saved, was, mine):
    """An edit of a character that was changed somewhere else since the editor opened it: (the character with both changes, [the
    fields both changed, to different things]). `was` is the character as the editor opened it, `mine` as it wants to save it.
    A field only one side changed takes that change; one that both changed keeps `mine` and is named."""
    merged, clashes = copy.deepcopy(mine), []

    def settle(into, now, before, key):
        if now.get(key) == before.get(key) or now.get(key) == into.get(key):
            return                                                  # nobody else changed it, or to the same thing
        if into.get(key) != before.get(key):
            clashes.append(key.replace("_", " "))
        elif key in now:
            into[key] = copy.deepcopy(now[key])
        else:
            into.pop(key, None)

    for key in EDIT_PARTS:
        if key in was and key in saved:                             # (an older record has not all of them, and the editor fills them in)
            settle(merged, saved, was, key)
    for part in ("profile", "appearance"):
        now, before = saved.get(part) or {}, was.get(part) if isinstance(was.get(part), dict) else {}
        for key in sorted({*now, *before, *merged[part]}):
            settle(merged[part], now, before, key)
    return merged, clashes


def default_options(cfg):
    """The options a request that does not name them gets: the built-in ones, with whatever config.json's "options" section sets
    over them. A PC that has not the Qwen models, or wants the built-in MOSS-Image back, names its engines there once, instead of in every
    request (the built-in defaults are Qwen-Image 2512 and Qwen-Image-Edit 2511 with no quiet fallback: a picture they cannot draw fails
    with its reason). Between the two come the engines the tier of ComfyUI's card starts with (npcgen/hardware.py: Z-Image Turbo on 16 GB)."""
    options = dict(DEFAULT_OPTIONS)
    options.update(hardware.default_engines())
    for key, value in ((cfg or {}).get("options") or {}).items():
        if key in options:
            options[key] = value
    return options


def _engine(raw, base, key, kind):
    """The engine a request names for `key`, the configured default when it names none. An id that is not an engine of this
    kind is an error: it used to become the built-in engine without a word, which a typo in a commercial project turned into pictures
    it could not use."""
    table, other = (engines.IMAGE_ENGINES, engines.EDIT_ENGINES) if kind == "image" else (engines.EDIT_ENGINES, engines.IMAGE_ENGINES)
    given = raw.get(key)
    value = base[key] if given is None or given == "" else given
    value = engines.RENAMED.get(value, value) if isinstance(value, str) else value     # (mage: the built-in engine before 1.2)
    if isinstance(value, str) and value in table:
        return value
    if isinstance(value, str) and value in other:
        raise ValueError(f"{key}: '{value}' is {'an edit' if kind == 'image' else 'an image'} engine, not {'an image' if kind == 'image' else 'an edit'} "
                         f"engine. {key} takes one of: {', '.join(table)}")
    raise ValueError(f"{key}: unknown {kind} engine {value!r}. {key} takes one of: {', '.join(table)}")


def clean_options(raw, cfg):
    raw = _object(raw, "options")
    base = default_options(cfg)
    opt = {**base, **{k: v for k, v in raw.items() if k in base}}
    for key in ("transparent_sprite", "transparent_portrait", "save_candidates", "reroll", "engine_fallback", "wait_for_comfy"):
        opt[key] = _boolean(raw, key, bool(base[key]))
    if not isinstance(opt["quality"], str) or opt["quality"] not in cfg["quality"]:
        opt["quality"] = "standard"
    if opt["sprite_mode"] not in ("auto", "match", "independent"):
        opt["sprite_mode"] = "auto"
    if opt["sprite_view"] not in prompts.VIEWS:
        opt["sprite_view"] = "front"
    opt["image_model"] = _engine(raw, base, "image_model", "image")
    opt["edit_model"] = _engine(raw, base, "edit_model", "edit")
    walk = raw.get("walk_model")
    walk = base.get("walk_model", "auto") if walk is None or walk == "" else walk
    opt["walk_model"] = "auto" if walk == "auto" else _engine({"walk_model": walk}, base, "walk_model", "edit")
    opt["portrait_framing"] = prompts.clean_framing(opt["portrait_framing"])
    opt["game_faces"] = cleanup3d.clean_faces(opt["game_faces"])
    opt["three_d_model"] = three_d.clean(opt["three_d_model"])
    opt["three_d_quality"] = three_d.clean_quality(opt["three_d_quality"])
    opt["three_d_face_source"] = three_d.clean_face_source(opt["three_d_face_source"])
    opt["three_d_soften_eyes"] = _boolean(raw, "three_d_soften_eyes", False)
    opt["three_d_glasses_off"] = _boolean(raw, "three_d_glasses_off", False)
    opt["three_d_hunyuan_source"] = three_d.clean_hunyuan_source(opt["three_d_hunyuan_source"])
    opt["three_d_hunyuan_detail"] = three_d.clean_hunyuan_detail(opt["three_d_hunyuan_detail"])
    opt["three_d_idol_source"] = three_d.clean_idol_source(opt["three_d_idol_source"])
    opt["three_d_idol_quality"] = three_d.clean_idol_quality(opt["three_d_idol_quality"])
    opt["rig_skeleton"] = rig3d.clean_skeleton(opt["rig_skeleton"])
    opt["rig_clips"] = rig3d.clean_clips(opt["rig_clips"])
    opt["head_quality"] = head3d.clean_quality(opt["head_quality"])
    opt["head_expression"] = head3d.clean_expression(opt["head_expression"])
    opt["head_match_hair"] = _boolean(raw, "head_match_hair", False)
    if opt["seed"] in (None, ""):
        opt["seed"] = None
    else:
        try:
            if isinstance(opt["seed"], bool):
                raise ValueError
            opt["seed"] = int(opt["seed"]) % (2 ** 32)
        except (TypeError, ValueError):
            raise ValueError("Seed must be a whole number") from None
    return opt
