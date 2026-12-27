"""Turn a finished animation clip into files a game engine can load.

Everything is built in memory as {filename: bytes}, so the CLI can write it to a folder and the web app can zip it.
Each export carries a provenance block (generator, model, seeds), because engines and stores increasingly ask for it.
"""
import html
import io
import json
import math
import pathlib
import re
import zipfile

import numpy as np
from PIL import Image, ImageOps

from . import crops, licences, media, pixelkit, roll
from .anim import BASELINE, CANVAS, FIGURE_H, _rgb_to_lab, cutout_full
from .sheet import VIEWS

PRESETS = {
    "atlas": {"label": "Generic atlas: PNG grid + JSON + preview page", "layout": "grid", "frame": 256, "dirs": None, "frames": None},
    "grid4": {"label": "4-direction hero sheet: 4x4 grid of 256px, rows down / left / right / up", "layout": "grid", "frame": 256,
                   "dirs": ["down", "left", "right", "up"], "frames": 4, "name": "hero-walk"},
    "godot": {"label": "Godot 4 SpriteFrames: .tres + one PNG strip per animation", "layout": "strips", "frame": 128, "dirs": None, "frames": None},
    "unity": {"label": "Unity sprite atlas: PNG grid + animation metadata JSON", "layout": "grid", "frame": 128, "dirs": None, "frames": None},
    "aseprite": {"label": "Aseprite JSON hash: PNG grid + frame tags and timing", "layout": "grid", "frame": 128, "dirs": None, "frames": None},
}
CUT_OFF_SHARE = 0.002      # more of a view than this outside a width x height frame is reported as cut off
BUST_SIZE = 48             # a dialog face's default size, and an item icon's (16-bit games' icons are often 32x32)
ICON_SIZE = 32
HEAD_WIDTHS_RANGE = (1.0, 4.0)


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-") or "npc"


def _safe_member(name):
    """A relative POSIX archive/output path with no traversal, drive, or control characters."""
    text = str(name).replace("\\", "/")
    path = pathlib.PurePosixPath(text)
    if (not text or path.is_absolute() or text.startswith("//") or re.match(r"^[A-Za-z]:", text)
            or any(part in ("", ".", "..") for part in path.parts) or any(ord(c) < 32 for c in text)):
        raise ValueError(f"Unsafe export file name: {name!r}")
    return path.as_posix()


def _resource_path(value, default):
    """A quoted Godot res:// path that cannot inject another property or leave the project."""
    text = str(value or default).strip().replace("\\", "/").rstrip("/")
    rest = text[6:] if text.startswith("res://") else ""
    if (not rest or '"' in text or any(ord(c) < 32 for c in text)
            or any(part in ("", ".", "..") for part in rest.split("/"))):
        raise ValueError("Godot resource path must be a safe res:// path")
    return text


def _script_json(value):
    """JSON safe to embed in an HTML script element."""
    return json.dumps(value).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _provenance(npc, meta, groups, what):
    engines = sorted({engine for group in groups for engine in group})
    rating = licences.picture_report(groups, what)
    ai = media.ai_made(engines)
    return {"generator": "NPC Forge", "ai_generated": ai, "model": ", ".join(engines) or "Unknown",
            "engines": engines, "models": rating["models"], "verdict": rating["verdict"], "unknown": rating["unknown"],
            "npc_id": npc["id"], "style": npc.get("style"), "created": meta.get("created"),
            "note": ("AI-generated. " if ai else "") + "Review for suitability before shipping."}


def _motion(meta, clip_id, dirs, scale, anchor):
    """How far a cut-out walk travels, at the exported frame size: a game moves the sprite `distance_per_frame` each time
    the frame changes (`distance_per_loop` a loop), along `direction_x` for the animation playing, and the planted foot
    stays put. `scale` is frame pixels per working-canvas pixel. None for a clip drawn walking on the spot."""
    motion = meta.get("motion") or {}
    if not motion.get("distance_per_loop"):
        return None
    loop = motion["distance_per_loop"] * scale * CANVAS / (motion.get("canvas") or CANVAS)
    return {"distance_per_loop": round(loop, 3), "distance_per_frame": round(loop / meta["frames"], 4),
            "loop_seconds": motion["loop_seconds"], "pixels_per_second": round(loop / motion["loop_seconds"], 3),
            "baseline": anchor[1], "direction_x": {f"{clip_id}_{d}": (-1 if d == "left" else 1) for d in dirs}}


def pixelate_set(frames, colors=24, outline=False):
    """Snap frames to ONE shared small palette with hard alpha, like hand-made pixel art.

    The palette must be shared by every frame of a clip: quantising each frame on its own gives slightly different
    colours per frame, which shimmers when the animation plays. Optionally adds a 1px dark outline.
    """
    arrays = [np.asarray(f.convert("RGBA")) for f in frames]
    opaque = sum(int(np.count_nonzero(a[..., 3] >= 128)) for a in arrays)
    if not opaque:
        return list(frames)
    # Pillow only needs a representative image to derive the shared palette. Feeding it every pixel can otherwise create
    # several hundred MB of temporary arrays for a 1024px multi-direction export.
    palette_samples = 262_144
    stride = max(1, int(np.ceil(opaque / palette_samples)))
    samples = []
    for a in arrays:
        visible = a[a[..., 3] >= 128][:, :3]
        if len(visible):
            samples.append(visible[::stride])
    pixels = np.concatenate(samples)[:palette_samples]
    palette = Image.new("P", (1, 1))
    chosen = np.round(shared_palette(pixels, colors)).astype(np.uint8)
    palette.putpalette(np.concatenate([chosen, np.repeat(chosen[:1], 256 - len(chosen), axis=0)]).ravel().tolist())
    out = []
    for a in arrays:
        solid = a[..., 3] >= 128
        rgb = a[..., :3].copy()
        rgb[~solid] = pixels[0]                                     # transparent pixels: any palette colour, alpha hides it
        snapped = np.asarray(Image.fromarray(rgb, "RGB").quantize(palette=palette, dither=Image.Dither.NONE).convert("RGB"))
        result = np.dstack([snapped, np.where(solid, 255, 0).astype(np.uint8)])
        if outline and solid.any():
            p = np.pad(solid, 1)
            edge = ~solid & (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:])
            lum = result[..., 0] * 0.299 + result[..., 1] * 0.587 + result[..., 2] * 0.114        # by hand: see anim._apply on why not `@`
            result[edge] = [*result[solid][np.argmin(lum[solid])][:3], 255]
        out.append(Image.fromarray(result, "RGBA"))
    return out


def _median_cut(rgb, weights, colors):
    """Pillow's median cut over these colours, each repeated by its weight: (colors, 3) RGB."""
    samples = np.repeat(np.round(rgb).astype(np.uint8), np.maximum(1, np.round(weights)).astype(int), axis=0)
    side = int(np.ceil(np.sqrt(len(samples))))
    canvas = np.tile(samples[:1], (side * side, 1))
    canvas[:len(samples)] = samples
    cut = Image.fromarray(canvas.reshape(side, side, 3), "RGB").quantize(colors=colors, method=Image.Quantize.MEDIANCUT,
                                                                         dither=Image.Dither.NONE)
    return np.asarray(cut.getpalette()[:3 * colors], dtype=np.float64).reshape(-1, 3)


def shared_palette(pixels, colors, rounds=12):
    """Up to `colors` RGB colours (a float array) for these (N, 3) RGB pixels.

    A plain median cut shares the palette out by pixel count, so a robe that fills most of the figure takes most of the
    colours and a small face is snapped to the nearest robe shade (an elf's skin came out olive at 24 colours). Here each
    distinct colour (to 5 bits a channel) counts by the square root of how many pixels have it, and the median cut's
    colours are then moved to the weighted means of the colours nearest them in Lab, where distance follows what the eye
    sees. On eight characters' walks at 24 colours this halved the error on skin and lowered it overall.
    """
    px = pixels.astype(np.int64)
    key = ((px[:, 0] >> 3) << 10) | ((px[:, 1] >> 3) << 5) | (px[:, 2] >> 3)
    _, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)
    rgb = np.zeros((len(counts), 3))
    np.add.at(rgb, inverse.ravel(), px)
    rgb /= counts[:, None]
    if len(rgb) <= colors:
        return rgb
    weights = np.sqrt(counts)
    start = _median_cut(rgb, weights, colors)
    lab, centres = _rgb_to_lab(rgb), _rgb_to_lab(start)
    nearest = None
    for _ in range(rounds):
        cross = lab[:, 0:1] * centres[:, 0] + lab[:, 1:2] * centres[:, 1] + lab[:, 2:3] * centres[:, 2]   # not `@`: anim._apply
        distance = (centres ** 2).sum(1)[None, :] - 2 * cross                  # each colour's own |lab|^2 does not change the nearest
        moved = distance.argmin(1)
        if nearest is not None and np.array_equal(moved, nearest):
            break
        nearest = moved
        for k in range(len(centres)):
            member = nearest == k
            if member.any():
                centres[k] = (lab[member] * weights[member, None]).sum(0) / weights[member].sum()
    out = start.copy()
    for k in range(len(centres)):                                # each colour as the weighted mean of its members' RGB
        member = nearest == k
        if member.any():
            out[k] = (rgb[member] * weights[member, None]).sum(0) / weights[member].sum()
    return out


def pixelate(im, colors=24, outline=False):
    return pixelate_set([im], colors, outline)[0]


def downscale(im, size, pixel, box=None):
    """Shrink a working-resolution frame to `size` (pixels, or (width, height)), from `box` of it (default: all of it;
    a box past its edges is transparent there). Pillow premultiplies RGBA when resizing, so there are no dark fringes."""
    w, h = (size, size) if isinstance(size, int) else size
    if box is not None:
        x0, y0, x1, y1 = box
        left, top = max(0, math.ceil(-x0)), max(0, math.ceil(-y0))
        right, bottom = max(0, math.ceil(x1 - im.width)), max(0, math.ceil(y1 - im.height))
        if left or top or right or bottom:
            padded = Image.new("RGBA", (im.width + left + right, im.height + top + bottom), (0, 0, 0, 0))
            padded.paste(im, (left, top))
            im, box = padded, (x0 + left, y0 + top, x1 + left, y1 + top)
    return im.resize((w, h), Image.BOX if (pixel or max(w, h) <= 96) else Image.LANCZOS, box=box)


def frame_size(value, default):
    """(width, height, fitted) from an export's frame option. One number keeps the framing exports have always had: the
    whole working canvas shrunk to a square, the figure 86% of its height. Width x height ("16x24", or a pair) fits the
    figure to the frame instead (see `layout`)."""
    if value in (None, ""):
        return default, default, False
    text = (f"{value[0]}x{value[1]}" if isinstance(value, (list, tuple)) and len(value) == 2
            else str(value).strip().lower().replace("\u00d7", "x").replace(" ", ""))
    if re.fullmatch(r"\d+", text):
        n = max(16, min(1024, int(text)))
        return n, n, False
    m = re.fullmatch(r"(\d+)x(\d+)", text)
    if not m or not all(8 <= int(v) <= 1024 for v in m.groups()):
        raise ValueError(f"A frame size is a number of pixels, or width x height such as 16x24 with each side 8 to 1024 "
                         f"(not {value!r})")
    return int(m[1]), int(m[2]), True


def _pixel_style(npc):
    return npc.get("style") in ("pixel", "pixel8")


def _look(lib, options, auto):
    """(palette, pixel, colors, outline) from an export's options, refusing the ones that cannot work together. `auto` is
    whether to pixelate when the options do not say; a palette always pixelates."""
    palette = pixelkit.resolve(options["palette"], lib.root) if options.get("palette") else None     # a game's own palette
    pixel = auto if options.get("pixelate") is None else bool(options["pixelate"])
    if palette is not None and options.get("pixelate") is False:
        raise ValueError("A palette is for pixel art: leave pixelating on to use one")
    if options.get("outline_color") and palette is None:
        raise ValueError("An outline colour needs a palette: the outline is otherwise the darkest colour in the figure")
    if options.get("max_colors") and palette is None:
        raise ValueError("A colour limit needs a palette: without one, the number of colours sets how many Forge picks")
    return palette, pixel or palette is not None, max(4, min(64, int(options.get("colors") or 24))), bool(options.get("outline"))


def _snap(frames, options, palette, pixel, colors, outline):
    """(frames, palette report or None): every frame in the game's palette with one mapping, or in one small palette of
    their own (so nothing shimmers between them), or as they are when not pixelating."""
    if palette is not None:
        return pixelkit.lock(frames, palette, options.get("max_colors"), outline, options.get("outline_color"))
    if pixel:
        return pixelate_set(frames, colors, outline), None
    return list(frames), None


def _palette_record(palette, report):
    return {"palette": {"name": palette.name, "colors": palette.hexes}, "report": report}


def figure_box(im):
    """The figure's extent (alpha 128 or more) in a working frame, in working-canvas pixels, or None if it is empty."""
    box = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0).getbbox()
    k = CANVAS / im.width
    return None if box is None else tuple(v * k for v in box)


def layout(width, height, boxes=(), figure_height=None, feet_gap=None, fit=False, standing=FIGURE_H):
    """Where the working canvas goes in a width x height frame: {"scale", "box", "anchor", "figure_height", "feet_gap"}.

    Forge draws every clip with the figure standing `standing` tall (FIGURE_H; a battle clip's figure_h, smaller to leave
    room for a raised weapon or a fall), its feet on BASELINE and its torso on the canvas's centre line, so one scale
    (figure_height / standing) makes the hero the same size in every clip and direction: a kit at one figure height lines
    up walking and fighting. The feet stand `feet_gap` rows above the bottom of the frame
    (default 1, a row for an outline) and the figure is `figure_height` tall (default: what is left, less a row at the
    top). With `fit`, the scale shrinks until every box in `boxes` (the figure's extent in each working frame: pass every
    clip of a kit to keep one scale) is inside the frame with a row to spare; it never grows."""
    gap = 1 if feet_gap in (None, "") else int(feet_gap)
    if not 0 <= gap <= height - 4:
        raise ValueError(f"The space under the feet must be 0 to {height - 4} pixels in a {width}x{height} frame")
    room = height - gap                                              # rows from the top of the frame down to the feet
    tall = room - 1 if figure_height in (None, "") else float(figure_height)
    if not 4 <= tall <= room:
        raise ValueError(f"The figure height must be 4 to {room} pixels in a {width}x{height} frame with {gap} under the feet")
    scale = tall / standing
    if fit:
        middle = CANVAS / 2
        for x0, y0, x1, y1 in boxes:
            if y0 < BASELINE:
                scale = min(scale, (room - 1) / (BASELINE - y0))
            for reach in (middle - x0, x1 - middle):
                if reach > 0:
                    scale = min(scale, (width / 2 - 1) / reach)
    half = width / 2 / scale
    return {"scale": scale, "box": (CANVAS / 2 - half, BASELINE - room / scale, CANVAS / 2 + half, BASELINE + gap / scale),
            "anchor": [width // 2, room], "figure_height": round(scale * standing, 2), "feet_gap": gap}


def _outside(im, box):
    """(opaque pixels of a working frame outside `box`, opaque pixels in all)."""
    solid = np.asarray(im.getchannel("A")) >= 128
    k = im.width / CANVAS
    x0, y0, x1, y1 = (max(0, round(v * k)) for v in box)
    total = int(np.count_nonzero(solid))
    return total - int(np.count_nonzero(solid[y0:y1, x0:x1])), total


def _tres(anims, res_path):
    texture = {}                                                     # one texture per picture, named after its first animation
    for a in anims:
        texture.setdefault(a["image"], f'tex_{a["godot_name"]}')
    ext = [f'[ext_resource type="Texture2D" path="{res_path}/{image}" id="{tex}"]' for image, tex in texture.items()]
    sub = [f'[sub_resource type="AtlasTexture" id="AtlasTexture_{a["godot_name"]}_{i}"]\natlas = ExtResource("{texture[a["image"]]}")\n'
           f'region = Rect2({a["x"] + i * a["w"]}, {a["y"]}, {a["w"]}, {a["h"]})\n' for a in anims for i in range(a["frames"])]
    blocks = []
    for a in anims:
        frames = ", ".join('{\n"duration": 1.0,\n"texture": SubResource("AtlasTexture_%s_%d")\n}' % (a["godot_name"], i) for i in range(a["frames"]))
        blocks.append('{\n"frames": [%s],\n"loop": %s,\n"name": &"%s",\n"speed": %.1f\n}' % (frames, "true" if a["loop"] else "false", a["godot_name"], a["fps"]))
    return (f'[gd_resource type="SpriteFrames" load_steps={1 + len(ext) + len(sub)} format=3]\n\n' + "\n".join(ext) + "\n\n"
            + "\n".join(sub) + "\n[resource]\nanimations = [" + ", ".join(blocks) + "]\n")


def _unity_manifest(anims, size, image, pixel, anchor, provenance):
    """Unity-friendly atlas metadata using bottom-left texture rects and bottom-centre sprite pivots. `size` is the
    frame's (width, height)."""
    sprites, animations = [], []
    w, h = size
    sheet_height = len(anims) * h
    for animation in anims:
        frame_names = []
        for i in range(animation["frames"]):
            sprite_name = f'{animation["name"]}_{i:03d}'
            frame_names.append(sprite_name)
            sprites.append({
                "name": sprite_name,
                "rect": {"x": animation["x"] + i * w, "y": sheet_height - animation["y"] - h, "width": w, "height": h},
                "pivot": {"x": 0.5, "y": 1 - anchor[1] / h}, "border": {"left": 0, "bottom": 0, "right": 0, "top": 0},
            })
        animations.append({"name": animation["name"], "direction": animation["name"].rsplit("_", 1)[-1],
                           "frames": frame_names, "frameRate": animation["fps"], "loop": animation["loop"]})
    return {
        "format": "NPCForgeUnityAtlas", "version": 1, "texture": image, "frameSize": {"width": w, "height": h},
        "textureSize": {"width": (anims[0]["frames"] * w if anims else 0), "height": sheet_height},
        "rectOrigin": "bottom-left",
        "pixelsPerUnit": 100, "filterMode": "Point" if pixel else "Bilinear", "anchor": {"x": anchor[0], "y": anchor[1]},
        "sprites": sprites, "animations": animations, "provenance": provenance,
    }


def _aseprite_json(anims, size, image, count, directions, loop, fps, provenance):
    """Aseprite's JSON array layout, with every animation direction represented as a frame tag. `size` is the frame's
    (width, height)."""
    frames, tags = {}, []
    w, h = size
    frame_index = 0
    for row, animation in enumerate(anims):
        start = frame_index
        for i in range(count):
            name = f"frame_{frame_index:04d}"
            rect = {"x": i * w, "y": row * h, "w": w, "h": h}
            frames[name] = {
                "frame": rect, "rotated": False, "trimmed": False,
                "spriteSourceSize": {"x": 0, "y": 0, "w": w, "h": h},
                "sourceSize": {"w": w, "h": h}, "duration": max(1, round(1000 / fps)),
            }
            frame_index += 1
        tags.append({"name": animation["name"], "from": start, "to": frame_index - 1,
                     "direction": "forward", "color": "#8080ffff"})
    return {
        "frames": frames,
        "meta": {"app": "NPC Forge", "version": "1.0", "image": image, "format": "RGBA8888",
                 "size": {"w": count * w, "h": len(directions) * h}, "scale": "1",
                 "frameTags": tags, "layers": [], "slices": [],
                 "npcforge": {"provenance": provenance,
                              "animations": [{"name": animation["name"], "direction": direction, "frames": count,
                                              "fps": fps, "loop": loop}
                                             for animation, direction in zip(anims, directions)]}},
    }


_PREVIEW = """<!doctype html>
<meta charset="utf-8"><title>__TITLE__</title>
<style>
body{font:14px system-ui,sans-serif;background:#f4f1ea;color:#1d2330;margin:24px}
h1{font-size:18px;margin:0 0 4px}p{color:#5b6472;margin:0 0 16px}
.grid{display:flex;flex-wrap:wrap;gap:14px}.cell{background:#fff;border:1px solid #e2dccf;border-radius:10px;padding:10px;text-align:center}
canvas{display:block;image-rendering:pixelated;background:repeating-conic-gradient(#e6e0d2 0 25%,#f3efe6 0 50%) 50%/16px 16px}
</style>
<h1>__TITLE__</h1><p>Animations play at their own frame rate. Made with NPC Forge. __MODELS__</p>
<div class="grid" id="g"></div>
<script>
const DATA = __DATA__;
const cache = {};
const load = src => cache[src] || (cache[src] = new Promise(r => { const i = new Image(); i.onload = () => r(i); i.src = src; }));
const scale = Math.max(1, Math.round(192 / Math.max(DATA.frame[0], DATA.frame[1])));
for (const a of DATA.anims) {
  const cell = document.createElement('div'); cell.className = 'cell';
  const c = document.createElement('canvas'); c.width = a.w * scale; c.height = a.h * scale;
  cell.append(c, a.name); document.getElementById('g').append(cell);
  const ctx = c.getContext('2d'); ctx.imageSmoothingEnabled = false;
  load(a.image).then(img => { let f = 0; const draw = () => { ctx.clearRect(0, 0, c.width, c.height);
    ctx.drawImage(img, a.x + f * a.w, a.y, a.w, a.h, 0, 0, c.width, c.height); f = (f + 1) % a.frames; };
    draw(); setInterval(draw, 1000 / a.fps); });
}
</script>
"""


def build(lib, npc, clip_id, preset_id, options=None, models=None):
    """Return {filename: bytes} for one clip of one NPC. Raises ValueError with a readable message."""
    options = options or {}
    if preset_id not in PRESETS:
        raise ValueError(f"Unknown export preset '{preset_id}' (available: {', '.join(PRESETS)})")
    preset = PRESETS[preset_id]
    meta = npc.get("assets", {}).get("animations", {}).get(clip_id)
    if not meta or not meta.get("files"):
        raise ValueError(f"This NPC has no finished '{clip_id}' animation yet")
    if preset["dirs"] and meta.get("kind") == "rigged":             # the hero sheet's layout (RPG Maker's): 4 frames in 4 directions
        raise ValueError(f"The {preset['label'].split(':')[0]} preset needs {preset['frames']} frames in each of "
                         f"{', '.join(preset['dirs'])}, and the cut-out walk has side views only ({', '.join(meta['order'])}) with "
                         f"{meta['frames']} frames: export it with the Generic atlas, Godot, Unity or Aseprite preset")
    dirs = options.get("dirs") or preset["dirs"] or meta["order"]
    missing = [d for d in dirs if d not in meta["files"]]
    if missing:
        raise ValueError(f"'{clip_id}' has no frames for: {', '.join(missing)} (it has {', '.join(meta['order'])})")
    count = meta["frames"]
    if preset["frames"] and count != preset["frames"]:
        raise ValueError(f"The {preset['label'].split(':')[0]} preset needs {preset['frames']} frames per direction; this clip has {count}")
    w, h, fitted = frame_size(options.get("frame"), preset["frame"])
    fit = bool(options.get("fit"))
    fitted = fitted or fit or any(options.get(k) not in (None, "") for k in ("figure_height", "feet_gap"))
    palette, pixel, colors, outline = _look(lib, options, _pixel_style(npc) and max(w, h) <= 128)   # auto: small pixel-art frames
    name = slugify(options.get("name") or preset.get("name") or f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    stem = name if preset_id == "grid4" else f"{name}_{clip_id}"

    paths = {d: [lib.resolve(npc["id"], rel) for rel in meta["files"][d]] for d in dirs}
    if fitted:                                                       # the figure fitted to a width x height frame
        boxes = [b for d in dirs for p in paths[d] if (b := figure_box(Image.open(p).convert("RGBA")))] if fit else []
        place = layout(w, h, boxes, options.get("figure_height"), options.get("feet_gap"), fit, meta.get("figure_h") or FIGURE_H)
    else:                                                            # the whole working canvas, as exports always were
        place = {"scale": w / CANVAS, "anchor": [w // 2, round(BASELINE / CANVAS * w)]}
    frames, cut_off = {}, {}
    for d in dirs:
        frames[d], outside, total = [], 0, 0
        for p in paths[d]:
            im = Image.open(p).convert("RGBA")
            if fitted:
                o, n = _outside(im, place["box"])
                outside, total = outside + o, total + n
            frames[d].append(downscale(im, (w, h), pixel, place.get("box")))
        cut_off[d] = round(outside / total, 4) if total else 0.0
    used = {d: licences.animation_engines(meta, d) for d in dirs}
    provenance = _provenance(npc, meta, list(used.values()), "animation frames")
    provenance["seeds"] = {d: v.get("seed") for d, v in meta.get("directions", {}).items() if isinstance(v, dict)}
    flat, report = _snap([f for d in dirs for f in frames[d]], options, palette, pixel, colors, outline)
    frames = {d: flat[i * count:(i + 1) * count] for i, d in enumerate(dirs)}
    files, anims = {}, []
    if preset["layout"] == "grid":
        sheet = Image.new("RGBA", (count * w, len(dirs) * h), (0, 0, 0, 0))
        for row, d in enumerate(dirs):
            for i, f in enumerate(frames[d]):
                sheet.paste(f, (i * w, row * h))
            anims.append({"name": f"{clip_id}_{d}", "image": f"{stem}.png", "x": 0, "y": row * h, "w": w, "h": h,
                          "frames": count, "fps": meta["fps"], "loop": meta["loop"], "godot_name": f"{clip_id}_{d}"})
        files[f"{stem}.png"] = media.png(sheet, models=provenance["engines"], optimize=True)
    else:
        for d in dirs:
            strip = Image.new("RGBA", (count * w, h), (0, 0, 0, 0))
            for i, f in enumerate(frames[d]):
                strip.paste(f, (i * w, 0))
            image = f"{stem}.png" if len(dirs) == 1 else f"{stem}_{d}.png"
            files[image] = media.png(strip, models=used[d], optimize=True)
            anims.append({"name": f"{clip_id}_{d}", "image": image, "x": 0, "y": 0, "w": w, "h": h, "frames": count,
                          "fps": meta["fps"], "loop": meta["loop"], "godot_name": clip_id if len(dirs) == 1 else f"{clip_id}_{d}"})

    atlas = {
        "clip": clip_id, "frame": [w, h], "columns": count, "fps": meta["fps"], "loop": meta["loop"],
        "anchor": place["anchor"],
        "mirrored": meta.get("mirrored", {}), "pixelated": pixel,
        "animations": {a["name"]: {"image": a["image"], "x": a["x"], "y": a["y"], "frames": a["frames"], "fps": a["fps"],
                                    "rects": [[a["x"] + i * w, a["y"], w, h] for i in range(a["frames"])]} for a in anims},
        "provenance": provenance,
    }
    if fitted:                                                       # the scale, to export the rest of a kit to match
        atlas["figure"] = {"figure_height": place["figure_height"], "scale": round(place["scale"], 6),
                           "feet_gap": place["feet_gap"], "fitted": fit, "cut_off": cut_off,
                           "warnings": [f"{share:.1%} of the {d} view is outside the {w}x{h} frame: lower the figure height, "
                                        f"or fit the figure to the frame" for d, share in cut_off.items() if share > CUT_OFF_SHARE]}
    motion = _motion(meta, clip_id, dirs, place["scale"], atlas["anchor"])
    if motion:
        atlas["motion"] = motion
    if report is not None:
        atlas["palette"] = {"name": palette.name, "colors": report["colors_used"], "outline": report["outline"]}
        files[f"{stem}_palette.json"] = json.dumps(_palette_record(palette, report), indent=2).encode()
    if preset_id == "unity":
        manifest = _unity_manifest(anims, (w, h), f"{stem}.png", pixel, atlas["anchor"], provenance)
        if motion:
            manifest["motion"] = motion
    elif preset_id == "aseprite":
        manifest = _aseprite_json(anims, (w, h), f"{stem}.png", count, dirs, meta["loop"], meta["fps"], provenance)
        if motion:
            manifest["meta"]["npcforge"]["motion"] = motion
    else:
        manifest = atlas
    files[f"{stem}.json"] = json.dumps(manifest, indent=2).encode()
    if preset_id == "godot":
        res = _resource_path(options.get("res_path"), f"res://{name}")
        files[f"{name}.tres"] = _tres(anims, res).encode()
    title = f'{(npc["profile"]["first_name"] + " " + npc["profile"]["last_name"]).strip()}: {meta["label"]}'
    files["preview.html"] = _preview(title, (w, h), anims, provenance["engines"], "Animations play at their own frame rate.")
    return files


def build_sheet(lib, npc, options=None):
    """{filename: bytes} for a finished model sheet: every view as its own PNG, the stitched sheet and a JSON record.

    The views are white-background panels of one size, with the figures at the same height on the same baseline, so
    they can be dropped into a 3D-modelling or image-to-3D workflow as they are.
    """
    meta = npc.get("assets", {}).get("sheet")
    if not meta or not meta.get("views"):
        raise ValueError("This NPC has no model sheet yet")
    name = slugify((options or {}).get("name") or f'{npc["profile"]["first_name"]}-{npc["profile"]["last_name"]}')
    order = [v for v in VIEWS if v in meta["views"]]
    used = {v: [licences.picture_engine(meta["views"][v], edit=True)] for v in order}
    provenance = _provenance(npc, meta, list(used.values()), "model-sheet views")
    files = {f"{name}_{v}.png": media.label(lib.read_asset(npc["id"], meta["views"][v]["file"]), used[v]) for v in order}
    if meta.get("file"):
        composite = lib.read_asset(npc["id"], meta["file"])
        models = media.source_models(composite) or ([] if meta.get("stale") else provenance["engines"])
        files[f"{name}_sheet.png"] = media.label(composite, models)
    record = {
        "character": f'{npc["profile"]["first_name"]} {npc["profile"]["last_name"]}'.strip(), "panel": meta.get("panel"),
        "pose": meta.get("pose"), "order": order, "report": meta.get("report"),
        "views": {v: {"file": f"{name}_{v}.png", "seed": meta["views"][v].get("seed"), "from": meta["views"][v].get("from"),
                      "prompt": meta["views"][v].get("prompt")} for v in order},
        "provenance": provenance,
    }
    files[f"{name}_sheet.json"] = json.dumps(record, indent=2).encode()
    return files


def _preview(title, frame, anims, models, note):
    data = {"frame": list(frame), "anims": [{k: a[k] for k in ("name", "image", "x", "y", "w", "h", "frames", "fps")} for a in anims]}
    model_note = f"Models used: {', '.join(models)}." if models else "Model unrecorded."
    return (_PREVIEW.replace("Animations play at their own frame rate.", note).replace("__MODELS__", html.escape(model_note))
            .replace("__TITLE__", html.escape(title)).replace("__DATA__", _script_json(data)).encode())


def _faces(npc, wanted=None):
    """{name: (picture's record, drawn by an edit)} for the portrait and each finished expression, in Forge's order of
    expressions; `wanted` picks some of them, in its order."""
    assets = npc.get("assets") or {}
    order = [e["id"] for e in roll.load_data()["expressions"]]
    found = {}
    if (assets.get("portrait") or {}).get("file"):
        found["portrait"] = (assets["portrait"], False)
    made = assets.get("expressions") or {}
    for name in sorted(made, key=lambda e: order.index(e) if e in order else len(order)):
        if (made[name] or {}).get("file"):
            found[name] = (made[name], True)
    if wanted:
        missing = [w for w in wanted if w not in found]
        if missing:
            raise ValueError(f"No {', '.join(missing)} picture to make a bust from (this character has: "
                             f"{', '.join(found) or 'none yet'})")
        found = {w: found[w] for w in dict.fromkeys(wanted)}
    return found


def build_busts(lib, npc, options=None):
    """{filename: bytes}: a dialog bust from the portrait and from each expression, one PNG each, a sheet of them, a JSON
    record of where each one is on the sheet, a Godot SpriteFrames (one animation per expression) and a preview page.

    Options: `size` (48, or width x height such as 64x96), `expressions` (names; default all, the portrait included),
    `head_widths` (how wide the bust is, default 1.5 heads), `mirror` (a second, flipped set for a dialog box on the
    other side), and the clip export's look: `palette`, `max_colors`, `outline`, `outline_color`, `pixelate`, `colors`.
    One crop size and one palette mapping serve the whole set, so the face stays put and keeps its colours when a dialog
    changes expression. Raises ValueError with a readable message."""
    options = options or {}
    w, h, _ = frame_size(options.get("size"), BUST_SIZE)
    heads = options.get("head_widths")
    heads = crops.HEAD_WIDTHS if heads in (None, "") else float(heads)
    if not HEAD_WIDTHS_RANGE[0] <= heads <= HEAD_WIDTHS_RANGE[1]:
        raise ValueError(f"A bust is {HEAD_WIDTHS_RANGE[0]:g} to {HEAD_WIDTHS_RANGE[1]:g} head widths across "
                         f"(the default is {crops.HEAD_WIDTHS:g})")
    palette, pixel, colors, outline = _look(lib, options, _pixel_style(npc) and max(w, h) <= 128)
    faces = _faces(npc, options.get("expressions"))
    if not faces:
        raise ValueError("This character has no portrait yet: make one first")
    pictures, skipped = {}, {}
    for face, (meta, _edit) in faces.items():
        path = lib.resolve(npc["id"], meta["file"])
        if not path.exists():
            skipped[face] = "its picture file is missing"
            continue
        im = Image.open(path).convert("RGBA")
        if not crops.has_transparency(im):                          # a picture whose backdrop was never keyed out
            im = cutout_full(path.read_bytes(), _pixel_style(npc))
            if im is None:
                skipped[face] = "its backdrop could not be cut out"
                continue
        pictures[face] = im
    names = list(pictures)
    boxes, flat = crops.bust_plan([pictures[n] for n in names], (w, h), heads)
    flat, boxes = dict(zip(names, flat)), dict(zip(names, boxes))
    for face in [n for n in names if boxes[n] is None]:
        skipped[face] = "its picture is empty"
        names.remove(face)
    if not names:
        raise ValueError("No bust could be made: " + "; ".join(f"{k}: {v}" for k, v in skipped.items()))
    cut = [face for face in names if flat[face]]
    warnings = ([f"The {face} picture cuts off the top of the head, so its bust is flat on top" for face in cut] if len(cut) == 1
                else [f"The {', '.join(cut[:-1])} and {cut[-1]} pictures cut off the top of the head, so their busts are flat on top"]
                if cut else [])
    small, report = _snap([downscale(pictures[n], (w, h), pixel, boxes[n]) for n in names], options, palette, pixel,
                          colors, outline)
    busts = dict(zip(names, small))
    used = {n: [licences.picture_engine(faces[n][0], edit=faces[n][1])] for n in names}
    provenance = _provenance(npc, faces[names[0]][0], list(used.values()), "portraits and expressions")
    provenance["seeds"] = {n: faces[n][0].get("seed") for n in names}
    full = f'{npc["profile"]["first_name"]} {npc["profile"]["last_name"]}'.strip()
    name = slugify(options.get("name") or full.replace(" ", "-"))
    mirror = bool(options.get("mirror"))
    rows = [("", busts)] + ([("_mirrored", {n: ImageOps.mirror(b) for n, b in busts.items()})] if mirror else [])
    sheet_name = f"{name}_busts.png"
    sheet = Image.new("RGBA", (len(names) * w, len(rows) * h), (0, 0, 0, 0))
    files, cells, anims = {}, {}, []
    for r, (suffix, row) in enumerate(rows):
        for c, face in enumerate(names):
            sheet.paste(row[face], (c * w, r * h))
            file = f"{name}_bust_{face}{suffix}.png"
            files[file] = media.png(row[face], models=used[face], optimize=True)
            cells[face + suffix] = {"file": file, "x": c * w, "y": r * h, "w": w, "h": h, "expression": face,
                                    "mirrored": bool(suffix)}
            anims.append({"name": face + suffix, "godot_name": face + suffix, "image": sheet_name, "x": c * w, "y": r * h,
                          "w": w, "h": h, "frames": 1, "fps": 1, "loop": False})
    files[sheet_name] = media.png(sheet, models=provenance["engines"], optimize=True)
    record = {"character": full, "frame": [w, h], "head_widths": heads, "order": names, "mirrored": mirror,
              "pixelated": pixel, "sheet": sheet_name, "busts": cells, "skipped": skipped, "warnings": warnings,
              "provenance": provenance}
    if report is not None:
        record["palette"] = {"name": palette.name, "colors": report["colors_used"], "outline": report["outline"]}
        files[f"{name}_busts_palette.json"] = json.dumps(_palette_record(palette, report), indent=2).encode()
    files[f"{name}_busts.json"] = json.dumps(record, indent=2).encode()
    files[f"{name}_busts.tres"] = _tres(anims, _resource_path(options.get("res_path"), f"res://{name}")).encode()
    files["preview.html"] = _preview(f"{full}: busts", (w, h), anims, provenance["engines"],
                                     "One bust per expression, from the portrait and its expressions.")
    return files


def build_icons(lib, store, chosen, options=None):
    """{filename: bytes}: an icon from each item's main picture, one PNG each, a sheet of them and a JSON record of where
    each one is on the sheet. `chosen` is a list of item records from `store` (npcgen/itemstore.py).

    Options: `size` (32, or width x height), `margin` (empty pixels kept round the item, default 1: room for an outline),
    `angle` ("auto" turns long upright things such as swords and staves to the diagonal; or degrees counter-clockwise,
    0 for as drawn), `columns` of the sheet, `name` (the sheet's file name, default "icons"), and the look as for busts
    (`palette`, `max_colors`, `outline`, `outline_color`, `pixelate`, `colors`); icons of 64 px or less are pixelated
    unless told not to be. One palette mapping serves every icon on the sheet. Raises ValueError with a readable message."""
    from . import items as item_data                                # (items imports the 3D modules: only when icons are made)
    options = options or {}
    w, h, _ = frame_size(options.get("size"), ICON_SIZE)
    margin = 1 if options.get("margin") in (None, "") else int(options["margin"])
    if not 0 <= margin <= min(w, h) // 4:
        raise ValueError(f"The margin must be 0 to {min(w, h) // 4} pixels in a {w}x{h} icon")
    angle = options.get("angle")
    if angle in (None, "", "auto"):
        angle = "auto"
    else:
        try:
            angle = float(angle)
        except (TypeError, ValueError):
            raise ValueError(f"The angle is auto or a number of degrees (not {angle!r})") from None
    palette, pixel, colors, outline = _look(lib, options, max(w, h) <= 64)
    if not chosen:
        raise ValueError("No items to make icons from")
    pictures, records, skipped, used = {}, {}, {}, {}
    for item in chosen:
        slug = slugify(item.get("name") or item["id"])
        while slug in records or slug in skipped:
            slug += "-2"
        hero = (item.get("assets") or {}).get("hero") or {}
        if not hero.get("file") or not store.resolve(item["id"], hero["file"]).exists():
            skipped[slug] = ("it is made from measurements, with no main picture" if item_data.is_recipe(item)
                             else "it has no main picture yet")
            continue
        cut = crops.cut_out(Image.open(store.resolve(item["id"], hero["file"])))
        if cut is None:
            skipped[slug] = "its main picture's backdrop is not plain enough to cut out"
            continue
        upright = item_data.kind_spec(item).get("pose") == "upright"
        turned = crops.icon_angle(cut, item.get("kind"), upright) if angle == "auto" else angle
        cut = crops.turn(cut, turned)
        small = downscale(cut, (w, h), pixel, crops.icon_box(cut, (w, h), margin))
        pictures[slug] = crops.solid_from(small) if pixel else small
        used[slug] = [licences.picture_engine(hero)]
        records[slug] = {"item_id": item["id"], "name": item.get("name"), "kind": item.get("kind"), "angle": turned,
                         "seed": hero.get("seed")}
    names = list(pictures)
    if not names:
        raise ValueError("No icon could be made: " + "; ".join(f"{k}: {v}" for k, v in skipped.items()))
    small, report = _snap([pictures[n] for n in names], options, palette, pixel, colors, outline)
    columns = max(1, min(len(names), int(options.get("columns") or 8)))
    stem = slugify(options.get("name") or "icons")
    sheet = Image.new("RGBA", (columns * w, math.ceil(len(names) / columns) * h), (0, 0, 0, 0))
    files, cells = {}, {}
    for i, (slug, icon) in enumerate(zip(names, small)):
        x, y = i % columns * w, i // columns * h
        sheet.paste(icon, (x, y))
        file = f"{slug}_icon.png"
        files[file] = media.png(icon, models=used[slug], optimize=True)
        cells[slug] = {"file": file, "x": x, "y": y, "w": w, "h": h, **records[slug]}
    rating = licences.picture_report(list(used.values()), "item pictures")
    engines = sorted({e for group in used.values() for e in group})
    provenance = {"generator": "NPC Forge", "ai_generated": True, "model": ", ".join(engines) or "Unknown",
                  "engines": engines, "models": rating["models"], "verdict": rating["verdict"], "unknown": rating["unknown"],
                  "item_ids": [records[n]["item_id"] for n in names],
                  "note": "AI-generated. Review for suitability before shipping."}
    files[f"{stem}.png"] = media.png(sheet, models=engines, optimize=True)
    record = {"frame": [w, h], "margin": margin, "columns": columns, "pixelated": pixel, "sheet": f"{stem}.png",
              "order": names, "icons": cells, "skipped": skipped, "provenance": provenance}
    if report is not None:
        record["palette"] = {"name": palette.name, "colors": report["colors_used"], "outline": report["outline"]}
        files[f"{stem}_palette.json"] = json.dumps(_palette_record(palette, report), indent=2).encode()
    files[f"{stem}.json"] = json.dumps(record, indent=2).encode()
    return files


def to_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(_safe_member(name), media.label(data))
    return buf.getvalue()


def write_dir(files, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    root = out_dir.resolve()
    for name, data in files.items():
        target = (root / _safe_member(name)).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"Unsafe export file name: {name!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(media.label(data))
    return sorted(files)
