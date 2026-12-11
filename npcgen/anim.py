"""Animation sets: consistent multi-frame clips made from one character.

How it works
------------
1. The character's full-body sprite is the *front* reference. Canonical side and back views are generated from it once.
2. Each frame is its own edit, with a pose phrase ("left leg forward, right leg back...") and the sprite plus the canonical
   view as references. Using both keeps the look stable while still letting the pose change (measured, see
   data/animations.json). Optionally several candidates are drawn per frame and the best one is kept.
3. Frames are cut out, scaled to a common figure height and anchored at the feet and torso centre on a square canvas.
   Battle clips (attack, hurt, cast, fall, guard, the battle idle) stand smaller and keep one scale per direction instead,
   so a raised weapon or a fall keeps its size (align_fixed).
4. Each clip gets a report: did the legs really move, did the head keep its shape, did the palette hold.
"""
import io
import itertools
import math
import random
import re
import statistics
import types

import numpy as np
from PIL import Image, ImageOps

from . import cutout_walk, engines, licences, media, pose, posekeys, prompts
from .comfy import ComfyError
from .keying import grey_image, remove_background
from .library import now

CANVAS = 512        # working size of aligned frames (square). Exports resample from this.
FIGURE_H = 440      # standing height of the figure on that canvas
BASELINE = 480      # y of the feet
FRONT_RELAXED = "front_relaxed"   # a front reference view with the arms at the sides. The sprite stands in an A-pose, which the
                                  # walk's puppets and scoring, the rig and 3D need, but a game's standing front must not hold
                                  # its arms out: the idle's front is made from this view (animations/views/front_relaxed.png)
READY = "ready_"                  # the battle idle's views: the character in a ready stance (animations/views/ready_<direction>.png)
SMALL = "small_"                  # the small-sprite body ('small_body' in data/animations.json): its views are 'small_<direction>'
                                  # ('small_down', its front, drawn from the portrait) and its clips 'small_<clip>', beside the normal
                                  # body's. A job draws one body: its animation request's 'body'
BATTLE_FIGURE_H = 330             # a battle clip's standing height on the canvas: 150 px above the head for a raised weapon and room
                                  # at the sides for a lunge or a fall. It is recorded as the clip's figure_h, and exports scale by
                                  # it, so the hero is the same size in a battle clip as in the walk
STANDING_MIN = 0.6                # an upright figure fills at least this share of its drawing's height (Forge's frames measured
                                  # 0.70-0.965), so a fall drawn already down in its first frame is not blown up
REPEAT_LIMIT = 0.82               # two neighbouring battle frames repeat one pose when their silhouettes overlap this much
REPEAT_COLOUR = 0.11              # and their colours change less than this (frame_change). Six characters, 2026-12-09: the
                                  # pair the eye took for one pose 0.84 and 0.106; a cast's release and its lowering, seen from
                                  # the front, overlap 0.87-0.94 (the arms move toward the camera) but change 0.117-0.150
EDGE = 2                          # a drawn figure this close to the edge of its picture (in pixels) is cut off by it

STATIC_LEG_VARIATION = 0.12   # below this the legs barely moved between frames (real walks measured 0.28-0.33, static 0.00-0.06)
HEAD_DRIFT_LIMIT = 0.85       # below this the head/hair changed shape between frames (stable looks measured 0.98, drifting 0.89)
STATIC_LEG_VARIATION_FRONT_BACK = 0.05   # a guided walk seen from the front or back: the legs differ less there (static copies of the sprite
                                          # measured 0.03, good steps 0.06-0.11)
STRIDE_CONTRAST_LIMIT = 1.35  # side views: both passing poses must be narrower than the landing poses
PASSING_REDRAWS = 2
PASSING_HEAD_TOLERANCE = 0.10  # disallow a bigger loss of head similarity when replacing one frame
RUN_PHASE_SIMILARITY_LIMIT = 0.65  # both opposite run phases in two failed GPU trials exceeded this leg-silhouette overlap

# Pose-guided frames (see pose.py). The puppet stands 84% of the picture high with its feet at 93%. Measured on drawn frames: side
# and back views come out 78-86% high; front views keep the sprite's own framing, 82-95% high. A zoomed-in draw is 93% or more AND
# cut off at the top or the feet, so "fits" asks for the whole figure inside the picture rather than for a size close to the puppet's.
GUIDE_HEIGHT, GUIDE_FLOOR = 0.84, 0.93
GUIDE_FIT = (0.70, 0.965)     # the figure's share of the picture height that counts as "fits"
GUIDE_TRIES = 3               # how many draws a later frame gets before the best one is kept
GUIDE_SEEDS = 4               # how many seeds are tried on the probe frames before the best one is taken
FACING_LIMITS = (1.32, 0.75)  # torso width of a draw over the character's own standing view: a side view may be at most 1.32x; a front or
                              # back view at least 0.75x
SIDE_FACING_BAND = (0.20, 0.32)   # where a side view's width is measured: the shoulders, above the swinging arms. Measured on 48 walk drawings
                              # by three edit models (2026-12-03): at the chest band (0.25-0.45) a step with a real arm swing measured up to
                              # 2.48x and 11 good side views were refused, most of them SenseNova's; at the shoulders the side views measured
                              # 0.25-1.27x and the drawings that faced the camera 1.37-1.61x. (A voxel figure's cube of a head is as wide from
                              # the side as from the front: Ming's camera-facing Osric passes this check too, as it did the old one.)
MIN_MOVED = 0.12              # front and back views: how far the legs must differ from the standing view (static copies measured 0.02-0.05,
                              # good steps 0.27-0.40)
STRIDE_BAND = (0.75, 0.16)    # side views: a draw's feet must be at least 0.75x as far apart as the puppet's, and no more than 0.16 of the
                              # figure's height further apart (measured: good draws were 0.8-1.2x; the failure, feet together on a stride, 0.5x)
WIDE_STRIDE = 0.30            # the lower limit only applies to a puppet with its feet at least this far apart: legs closer together than a
                              # passing puppet's are fine (a passing step wants the feet together)


# ---- cut-outs and measurements (pure functions, no ComfyUI) -------------------------------------------------------
def cutout(png, hard_edges, flat_shadows=False):
    """Key the backdrop out and trim. Returns an RGBA image, or None when the backdrop could not be removed. `flat_shadows`:
    see cutout_full."""
    data, info = remove_background(png, hard_edges=hard_edges, trim=True, flat_shadows=flat_shadows)
    return Image.open(io.BytesIO(data)).convert("RGBA") if info["keyed"] else None


def cutout_full(png, hard_edges, flat_shadows=False):
    """Like cutout, but the figure stays where the frame put it (nothing is trimmed). None when the backdrop is not flat.
    `flat_shadows` (battle frames) also takes out the flat ground shadow under a kneeling or fallen figure."""
    data, info = remove_background(png, hard_edges=hard_edges, trim=False, flat_shadows=flat_shadows)
    return Image.open(io.BytesIO(data)).convert("RGBA") if info["keyed"] else None


def figure_box(im, threshold=8):
    a = np.asarray(im.convert("RGBA"))[..., 3] > threshold
    ys, xs = np.where(a)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _band_mask(im, lo, hi, n, own_extent):
    """Silhouette of a horizontal band of the figure (fractions of its height), resized to n x n."""
    a = np.asarray(im.convert("RGBA"))[..., 3] > 128
    ys, xs = np.where(a)
    if not len(ys):
        return np.zeros((n, n), bool)
    top = int(ys.min())
    height = int(ys.max()) + 1 - top
    r0 = top + int(height * lo)
    band = a[r0:max(top + int(height * hi), r0 + 1)]
    cols = np.where(band.any(axis=0))[0] if own_extent else np.arange(xs.min(), xs.max() + 1)
    if not len(cols):
        return np.zeros((n, n), bool)
    band = band[:, cols.min(): cols.max() + 1]
    small = Image.fromarray((band * 255).astype(np.uint8)).resize((n, n), Image.BILINEAR)
    return np.asarray(small) > 128


def head_mask(im):
    return _band_mask(im, 0.0, 0.22, 48, own_extent=True)       # own extent: arm swing must not change the head crop


def leg_mask(im):
    return _band_mask(im, 0.55, 1.0, 64, own_extent=False)      # whole-figure extent: the stride width matters here


def iou(a, b):
    return float((a & b).sum() / max(1, (a | b).sum()))


def _mean_pairwise(masks):
    pairs = list(itertools.combinations(masks, 2))
    return float(np.mean([iou(a, b) for a, b in pairs])) if pairs else 1.0


def leg_variation(frames):
    """0 = the legs are in the same place in every frame (a static 'walk'); a real walk cycle is around 0.3."""
    return 1.0 - _mean_pairwise([leg_mask(f) for f in frames])


def head_stability(frames):
    """1 = identical head/hair silhouette in every frame."""
    return _mean_pairwise([head_mask(f) for f in frames])


def touches_edge(im, edge=EDGE):
    """Is the figure in an untrimmed drawing (cutout_full) cut off by the edge of the picture?"""
    a = np.asarray(im.convert("RGBA"))[..., 3] > 128
    return bool(a[:edge].any() or a[-edge:].any() or a[:, :edge].any() or a[:, -edge:].any())


def frame_overlap(frames, n=128):
    """How much each pair of neighbouring aligned frames overlap in silhouette: 1 is the same pose drawn twice."""
    masks = [np.asarray(f.getchannel("A").resize((n, n), Image.BILINEAR)) > 128 for f in frames]
    return [iou(a, b) for a, b in zip(masks, masks[1:])]


def frame_change(frames, n=128):
    """How much the colours change between neighbouring aligned frames: the mean RGB difference (0-1) over both figures,
    the backdrop counting as black. 0 is the same picture; a limb moved in front of the body changes it though the
    silhouette does not."""
    out = []
    small = [np.asarray(f.convert("RGBA").resize((n, n), Image.BILINEAR), dtype=np.float32) for f in frames]
    for a, b in zip(small, small[1:]):
        ma, mb = a[..., 3] > 128, b[..., 3] > 128
        union = ma | mb
        if not union.any():
            out.append(0.0)
            continue
        diff = np.abs(np.where(ma[..., None], a[..., :3], 0) - np.where(mb[..., None], b[..., :3], 0)).mean(axis=2) / 255.0
        out.append(float(diff[union].mean()))
    return out


def palette(im, n=24):
    a = np.asarray(im.convert("RGBA"))
    px = a[a[..., 3] > 200][:, :3]
    if not len(px):
        return np.zeros((1, 3), np.int16)
    vals, counts = np.unique(((px // 16) * 16 + 8).reshape(-1, 3), axis=0, return_counts=True)
    return vals[np.argsort(-counts)][:n].astype(np.int16)


def palette_coverage(im, reference_palette):
    """Share of the frame's opaque pixels whose colour is within 40 (RGB) of the reference palette."""
    a = np.asarray(im.convert("RGBA"))
    px = a[a[..., 3] > 200][:, :3].astype(np.int16)
    if not len(px):
        return 0.0
    d = np.min(np.linalg.norm(px[:, None, :] - reference_palette[None, :, :], axis=2), axis=1)
    return float((d < 40).mean())


def candidate_score(candidate, canonical):
    """Higher is better: the head should match the canonical view, while the legs should really have moved."""
    head = iou(head_mask(candidate), head_mask(canonical))
    moved = 1.0 - iou(leg_mask(candidate), leg_mask(canonical))
    return head + 0.6 * min(moved, 0.35), {"head": round(head, 3), "legs": round(moved, 3)}


def _alpha_mask(im):
    return np.asarray(im.convert("RGBA"))[..., 3] > 128


def _puppet_mask(puppet):
    return np.asarray(puppet.convert("RGB")).min(axis=2) < 235                # everything that is not the white page


def foot_spread(mask, band=0.08):
    """How wide apart the feet are (the width of the bottom `band` of the figure), as a share of the figure's height."""
    ys, xs = np.where(mask)
    if not len(ys):
        return 0.0
    top, bottom = int(ys.min()), int(ys.max()) + 1
    cols = np.where(mask[int(bottom - (bottom - top) * band): bottom].any(axis=0))[0]
    return float((cols.max() - cols.min() + 1) / (bottom - top)) if len(cols) else 0.0


def stride_error(spread, target):
    """0 when the feet are about as far apart as the puppet's; otherwise how far outside the accepted band (a share of the figure's height)."""
    lower = STRIDE_BAND[0] * target if target >= WIDE_STRIDE else 0.0
    return max(0.0, lower - spread, spread - (target + STRIDE_BAND[1]))


def torso_width(mask, lo=0.25, hi=0.45):
    """Width of the chest band as a share of the figure's height. A figure facing the camera is far wider here than one seen from the side."""
    ys, xs = np.where(mask)
    if not len(ys):
        return 0.0
    top, bottom = int(ys.min()), int(ys.max()) + 1
    height = bottom - top
    cols = np.where(mask[top + int(height * lo): top + int(height * hi)].any(axis=0))[0]
    return float((cols.max() - cols.min() + 1) / height) if len(cols) else 0.0


def guided_score(full, puppet, view, canonical):
    """Score a frame drawn from a puppet. `full` is its cut-out on the full canvas, `canonical` the character's standing view from the
    same direction. Returns (score, detail); detail['ok'] says whether the frame can be used as it is:

    - the whole figure is inside the picture,
    - it faces the way the puppet does (a side view drawn facing the camera passed every other check once),
    - in a side view the feet are where the puppet's are, and in a front or back view the legs are not just the standing pose again.
    """
    box = figure_box(full)
    if box is None:
        return -1.0, {"fits": False, "facing": False, "head": 0.0, "stride_error": 1.0, "legs": 0.0, "ok": False}
    w, h = full.size
    share = (box[3] - box[1]) / h
    fits = (GUIDE_FIT[0] <= share <= GUIDE_FIT[1] and box[0] >= 0.015 * w and box[2] <= 0.985 * w
            and box[1] >= 0.01 * h and box[3] <= 0.995 * h)      # nothing cut off
    side = view == "side"
    error = stride_error(foot_spread(_alpha_mask(full)), foot_spread(_puppet_mask(puppet))) if side else 0.0
    band = SIDE_FACING_BAND if side else (0.25, 0.45)
    ratio = torso_width(_alpha_mask(full), *band) / max(torso_width(_alpha_mask(canonical), *band), 0.05)
    facing = ratio <= FACING_LIMITS[0] if side else ratio >= FACING_LIMITS[1]
    legs = 1.0 - iou(leg_mask(full), leg_mask(canonical))
    head = iou(head_mask(full), head_mask(canonical))
    ok = bool(fits and facing and error == 0.0 and (side or legs >= MIN_MOVED))
    score = (1.0 if fits else 0.0) + (1.0 if facing else 0.0) + head + (1.0 - min(1.0, error / 0.25)) + (0.0 if side else min(legs, 0.4))
    return score, {"fits": bool(fits), "facing": bool(facing), "head": round(head, 3), "stride_error": round(error, 3),
                   "legs": round(legs, 3), "ok": ok}


def stride_contrast(frames):
    """Compare the narrower landing to the wider passing pose, so one good step cannot hide a bad one."""
    cycle = pose.WALK_CYCLES[len(frames)]
    spreads = [foot_spread(_alpha_mask(f)) for f in frames]
    landing = min(width for name, width in zip(cycle, spreads) if name.startswith("contact_"))
    passing = max(width for name, width in zip(cycle, spreads) if name.startswith("passing_"))
    return landing / max(passing, 0.02)


def run_phase_similarity(frames):
    """Four-frame run: overlap of opposing contact and flight leg silhouettes."""
    if len(frames) != 4:
        return None
    masks = [leg_mask(f) for f in frames]
    return (iou(masks[0], masks[2]), iou(masks[1], masks[3]))


# ---- colour match ---------------------------------------------------------------------------------------------------------
_SRGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750], [0.0193339, 0.1191920, 0.9503041]])
_XYZ_TO_SRGB = np.linalg.inv(_SRGB_TO_XYZ)
_WHITE = np.array([0.95047, 1.0, 1.08883])


def _apply(matrix, rows):
    """rows (N, 3) times a 3x3 matrix, written out by hand. NOT `rows @ matrix.T`: on the machine this was developed on, numpy's BLAS
    gave a different answer for the same 130,000-row product in about 1 run in 50, which showed up as bands of noise across a
    frame (found by re-assembling the same frames twice and getting different pictures)."""
    return rows[:, 0:1] * matrix[:, 0] + rows[:, 1:2] * matrix[:, 1] + rows[:, 2:3] * matrix[:, 2]


def _rgb_to_lab(rgb):
    """(N, 3) sRGB 0-255 -> CIE Lab."""
    c = rgb / 255.0
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = _apply(_SRGB_TO_XYZ, c) / _WHITE
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], axis=1)


def _lab_to_rgb(lab):
    fy = (lab[:, 0] + 16) / 116
    f = np.stack([fy + lab[:, 1] / 500, fy, fy - lab[:, 2] / 200], axis=1)
    xyz = np.where(f ** 3 > 216 / 24389, f ** 3, (116 * f - 16) / (24389 / 27)) * _WHITE
    c = np.clip(_apply(_XYZ_TO_SRGB, xyz), 0.0, 1.0)
    c = np.where(c <= 0.0031308, 12.92 * c, 1.055 * c ** (1 / 2.4) - 0.055)
    return np.clip(c * 255.0, 0.0, 255.0)


def match_colours(frame, reference, spread=(0.75, 1.33)):
    """Move a frame's overall colours (lightness and colour balance) to those of a reference figure, both RGBA cut-outs.

    The seed decides a generated character's look, and a frame that had to be redrawn with another seed can come back in a paler
    shirt or darker trousers, which flickers when the clip plays. This pulls every frame toward the character's own standing view.
    The contrast (spread) of each Lab channel is matched too, within `spread`, so a frame is never stretched far."""
    fa = np.asarray(frame.convert("RGBA")).astype(np.float32)
    ra = np.asarray(reference.convert("RGBA")).astype(np.float32)
    fm, rm = fa[..., 3] > 200, ra[..., 3] > 200
    if fm.sum() < 200 or rm.sum() < 200:
        return frame
    f_lab, r_lab = _rgb_to_lab(fa[fm][:, :3]), _rgb_to_lab(ra[rm][:, :3])
    ratio = np.clip((r_lab.std(axis=0) + 1e-3) / (f_lab.std(axis=0) + 1e-3), *spread)
    everything = fa[..., 3] > 0
    lab = (_rgb_to_lab(fa[everything][:, :3]) - f_lab.mean(axis=0)) * ratio + r_lab.mean(axis=0)
    out = fa.copy()
    out[everything, :3] = _lab_to_rgb(lab)
    return Image.fromarray((out + 0.5).astype(np.uint8), "RGBA")


# ---- alignment ------------------------------------------------------------------------------------------------------------
def _torso_x(im):
    a = np.asarray(im.convert("RGBA"))[..., 3] > 128
    ys, xs = np.where(a)
    if not len(ys):
        return im.width / 2
    top, height = int(ys.min()), int(ys.max()) + 1 - int(ys.min())
    band = a[top + int(height * 0.22): top + int(height * 0.55)]
    cols = np.where(band.any(axis=0))[0]
    return float(np.mean(np.where(band)[1])) if len(cols) else (xs.min() + xs.max()) / 2


def _paste(canvas, im, x, y):
    """Alpha-composite `im` onto `canvas` at (x, y), clipping whatever falls outside."""
    x0, y0 = max(x, 0), max(y, 0)
    x1, y1 = min(x + im.width, canvas.width), min(y + im.height, canvas.height)
    if x1 <= x0 or y1 <= y0:
        return
    piece = im.crop((x0 - x, y0 - y, x1 - x, y1 - y))
    canvas.alpha_composite(piece, (x0, y0))


def align(frames_by_dir, canvas=CANVAS, figure_h=FIGURE_H, baseline=BASELINE):
    """Scale every frame to a common figure height and anchor it (feet on the baseline, torso on the centre line)."""
    boxes = [figure_box(f) for fr in frames_by_dir.values() for f in fr]
    heights = [b[3] - b[1] for b in boxes if b]
    if not heights:
        return {d: [Image.new("RGBA", (canvas, canvas)) for _ in fr] for d, fr in frames_by_dir.items()}
    target = statistics.median(heights)
    out = {}
    for direction, frames in frames_by_dir.items():
        out[direction] = []
        for f in frames:
            img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
            box = figure_box(f)
            if box:
                # generated frames can differ a lot in size (the back view of one test character was up to 25% smaller than
                # the front view), so allow a wide correction; the clamp only guards against a broken cut-out
                scale = (figure_h / target) * min(1.6, max(0.6, target / (box[3] - box[1])))
                g = f.resize((max(1, round(f.width * scale)), max(1, round(f.height * scale))), Image.LANCZOS)
                gbox = figure_box(g)
                _paste(img, g, round(canvas / 2 - _torso_x(g)), round(baseline - gbox[3]))
            out[direction].append(img)
    return out


def battle_size(size):
    """Battle poses are drawn on a square picture with the area of `size`: a swung weapon, a staff, a lunge or a fall is wider
    than a standing figure, and in the walk's 2:3 picture their tips ran off its sides (pilot, 2026-12-09: 34 of 120 frames)."""
    side = int(round(math.sqrt(size[0] * size[1]) / 16)) * 16
    return side, side


def pad_to(im, size):
    """Pad a picture with its corner colour (its flat backdrop) to the shape of `size`, so resizing it does not stretch it."""
    w, h = im.size
    tw, th = size
    if abs(w * th - h * tw) <= max(tw, th):                      # already that shape
        return im
    nw, nh = (round(h * tw / th), h) if w * th < h * tw else (w, round(w * th / tw))
    canvas = Image.new(im.mode, (nw, nh), im.getpixel((0, 0)))
    canvas.paste(im, ((nw - w) // 2, (nh - h) // 2))
    return canvas


def refs_for(anim, clip, direction, guided=False):
    """The references a clip's frames in one direction are drawn from, in order (reference_strategy, guided_strategy,
    battle_refs, or the clip's own 'refs')."""
    return ((clip.get("refs") or {}).get(direction) or (anim["battle_refs"][direction] if clip.get("battle") else None)
            or anim["guided_strategy" if guided else "reference_strategy"][direction])


def views_for(strategy, direction):
    """The reference views (animations/views) a list of references needs: the direction's own, or the relaxed front."""
    return {FRONT_RELAXED if ref == "relaxed" else direction for ref in strategy
            if ref == "relaxed" or (ref == "canonical" and direction != "down")}


def align_fixed(frames_by_dir, upright, canvas=CANVAS, figure_h=BATTLE_FIGURE_H, baseline=BASELINE, most=None):
    """Battle frames: one scale per direction instead of one height per frame. A raised weapon makes a frame taller and a fall
    makes it shorter, and align() would shrink or grow each such frame to the others' height. Here the direction's upright
    frames (`upright`: their indices) stand figure_h tall at their median, and every frame of the direction gets that scale; an
    upright figure counts as at least STANDING_MIN of its picture's height, so a fall drawn already down is not blown up. The
    lowest pixel goes on the baseline and the torso on the centre line. `most` (one entry per frame, or None): the most a
    frame may stand, as a share of figure_h; a taller one is shrunk to it (the model zooms in on a kneeling figure).
    Returns (frames, outside): `outside` lists, per direction, the frames that ran past the canvas."""
    out, outside = {}, {}
    for direction, frames in frames_by_dir.items():
        boxes = [figure_box(f) for f in frames]
        heights = [b[3] - b[1] for i, b in enumerate(boxes) if b and i in upright] or [b[3] - b[1] for b in boxes if b]
        out[direction], outside[direction] = [], []
        if not heights:
            out[direction] = [Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0)) for _ in frames]
            continue
        scale = figure_h / max(statistics.median(heights), STANDING_MIN * frames[0].height)
        for i, (f, box) in enumerate(zip(frames, boxes)):
            img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
            if box:
                piece = f.crop(box)
                s = scale
                if most and len(most) == len(frames) and most[i]:
                    s = min(scale, most[i] * figure_h / piece.height)
                g = piece.resize((max(1, round(piece.width * s)), max(1, round(piece.height * s))), Image.LANCZOS)
                x, y = round(canvas / 2 - _torso_x(g)), round(baseline - g.height)
                if x < 0 or y < 0 or x + g.width > canvas:
                    outside[direction].append(i)
                _paste(img, g, x, y)
            out[direction].append(img)
    return out, outside


def _smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _premultiply(im):
    a = np.asarray(im.convert("RGBA"), np.float32) / 255.0
    a[..., :3] *= a[..., 3:]                       # premultiplied, so resampling an edge never leaves a dark or bright fringe
    return a


def _unpremultiply(a):
    alpha = np.clip(a[..., 3:], 0.0, 1.0)
    rgb = np.where(alpha > 1e-4, a[..., :3] / np.maximum(alpha, 1e-4), 0.0)
    return Image.fromarray((np.clip(np.concatenate([rgb, alpha], axis=2), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8), "RGBA")


def _bilinear(a, xs, ys):
    """Sample the H x W x 4 array `a` at float coordinates (edges repeat)."""
    h, w = a.shape[:2]
    xs, ys = np.clip(xs, 0, w - 1.001), np.clip(ys, 0, h - 1.001)
    x0, y0 = xs.astype(np.int32), ys.astype(np.int32)
    fx, fy = (xs - x0)[..., None], (ys - y0)[..., None]
    return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy)
            + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x0 + 1] * fx * fy)


def raise_upper_body(im, lift, chest=0.0):
    """Lift the head and shoulders by `lift` (a fraction of the figure's height, negative lowers them) and widen the
    ribcage by `chest` (a fraction of its width). The hips and legs never move, so the feet stay planted: a breath and the
    up-and-down of a step are both this warp."""
    box = figure_box(im)
    if box is None or (not lift and not chest):
        return im.copy()
    top, height = box[1], box[3] - box[1]
    cx = _torso_x(im)
    ys, xs = np.mgrid[0:im.height, 0:im.width].astype(np.float32)
    v = (ys - top) / height                                          # 0 at the top of the head, 1 at the soles
    rise = _smoothstep((0.56 - v) / 0.26)                            # 1 from the mid-chest up, easing to 0 at the hips
    swell = np.exp(-(((v - 0.27) / 0.10) ** 2))                      # strongest at the ribcage
    return _unpremultiply(_bilinear(_premultiply(im), cx + (xs - cx) / (1 + chest * swell), ys + lift * height * rise))


def procedural_idle(still, frames, lift, chest=0.0):
    """A breathing loop from one aligned still. Nothing is generated.

    Only the upper body moves, the way a chest does. The still must already sit on the canvas (see align): frames of a
    breath differ in height by design, so they must not go through align() again, which would rescale them all to one
    height and cancel the breath.
    """
    if figure_box(still) is None:
        return [still.copy() for _ in range(frames)]
    out = []
    for i in range(frames):
        breath = (1 - math.cos(2 * math.pi * i / frames)) / 2        # 0 at rest, 1 at the top of the breath, smooth both ways
        out.append(raise_upper_body(still, lift * breath, chest * breath))
    return out


def add_step_bob(frames, bob):
    """The up-and-down of a walk. align() gives every frame the same height, which flattens it; this puts it back: the body
    dips as a foot lands and rises as the legs pass. `bob` is one value per frame (fractions of the figure's height)."""
    return [raise_upper_body(f, b) for f, b in zip(frames, bob)]


def clip_fps(clip, count):
    """Playback rate. A clip that defines its cycle length keeps that length whatever the frame count, so a 4-frame walk
    is not played twice as fast as an 8-frame one."""
    return round(count / clip["cycle"], 1) if clip.get("cycle") else clip["fps"]


# ---- prompts ----------------------------------------------------------------------------------------------------------------
def _tail(style, key, freeform=False):
    return (f"on {prompts.KEY_PHRASES[key]} with no floor and no shadow. {prompts.keep_phrase(freeform)}, "
            f"and keep the exact same {style['edit_name']} art style, line style and color palette.")


def view_prompt(anim, direction, style, key, freeform=False, ready=None):
    """A reference view's prompt; a ready view's says how the character holds their weapon (`ready`, from weapon_ready)."""
    text = anim["canonical_prompts"][direction].replace("{ready}", ready or anim["weapons"]["unarmed"]["ready"])
    return {"positive": f"{text}, {_tail(style, key, freeform)}", "negative": prompts._edit_negative(style)}


def _other_weapon(npc, direction, armed):
    """Whether a saved ready view holds another weapon than the one asked for now (`armed`, from arm): a stance drawn with
    a sword is not reused for a bow. A view that does not say what it holds is kept."""
    if not armed:
        return False
    meta = npc.get("assets", {}).get("animation_views", {}).get(direction) or {}
    return "weapon" in meta and (meta["weapon"], meta.get("weapon_word")) != tuple(armed[:2])


def weapon_ready(anim, weapon, noun):
    """How a ready stance holds the weapon: 'the sword drawn and held ready ...'."""
    return anim["weapons"][weapon]["ready"].replace("{noun}", noun or "")


def pose_table(anim, clip, direction, weapon=None):
    """A clip's frame phrases for one direction, by frame count: the direction's own table, else its group's ('side', 'front'),
    else 'any' (battle clips word every direction alike). A clip with weapon_poses (the attack) has one set per weapon."""
    poses = clip["weapon_poses"][weapon or "unarmed"] if clip.get("weapon_poses") else clip.get("poses", {})
    for key in (direction, anim["directions"][direction]["group"], "any"):
        if key in poses:
            return poses[key]
    return {}


def frame_prompt(anim, clip_id, direction, index, count, style, key, freeform=False, weapon=None, noun=None, small=False):
    """One frame's prompt. The small body's (`small`) keeps its proportions in words: the model otherwise grows the figure back to
    the normal body's."""
    clip, d = anim["clips"][clip_id], anim["directions"][direction]
    pose = pose_table(anim, clip, direction, weapon)[str(count)][index]
    avoid = ""
    if isinstance(pose, dict):                                   # a frame that must leave something out: the cast's light before
        pose, avoid = pose["pose"], pose.get("avoid", "")       # the release, which the model otherwise draws on every frame
    pose = pose.replace("{ahead}", d.get("ahead", "forward")).replace("{toward}", d.get("toward") or d.get("ahead", "forward"))
    hold = f"{anim['hold_phrase']}, " if clip.get("hold") else ""
    if clip.get("battle"):                                       # a battle frame names the weapon: the side and back views it is
        if noun and weapon != "unarmed":                         # drawn from often lost what the sprite holds
            hold = f"{anim['battle_hold'].replace('{noun}', noun)}, "
        hold += f"{anim['battle_fit']}, "
    negative = prompts._edit_negative(style)
    if clip.get("battle"):                                       # a pose: say where it is seen from (and the cast says its verb
        where = f"{d['facing']}," + (f" {clip['verb']}," if clip["verb"] else "")   # on the release frame only)
    else:
        where = f"{clip['verb']} {d['view']},"
    body = ""
    if small:
        body = f"{anim['small_body']['keep']}, "
        negative = f"{negative}, {anim['small_body']['negative']}"
    return {"positive": f"Show the same character {where} {pose}, full body head to toe, {body}{hold}{_tail(style, key, freeform)}",
            "negative": f"{negative}, {avoid}" if avoid else negative}


def _weapon_words(anim, npc):
    """The weapon words in a character's appearance, earliest first (a longer phrase first at one place): (place, -length,
    weapon, word)."""
    text = " ".join(v for v in (npc.get("appearance") or {}).values() if isinstance(v, str)).lower()
    found = []
    for weapon, spec in anim["weapons"].items():
        if weapon.startswith("_"):
            continue
        words = list(spec.get("words", []))
        if any(re.search(rf"\b{re.escape(w)}", text) for w in spec.get("weak_needs", [])):
            words += spec.get("weak_words", [])                  # a bare 'bow' is a weapon only beside arrows or a quiver
        for word in words:
            m = re.search(rf"\b{re.escape(word)}(?:s|es)?\b", text)
            if m:
                found.append((m.start(), -len(word), weapon, word))
    return sorted(found)


def guess_weapon(anim, npc):
    """The weapon the battle poses are drawn with when none is picked: the one whose word comes first in the character's
    appearance (a longer phrase at the same place wins, so 'great sword' is two-handed), else unarmed. See 'weapons' in
    data/animations.json."""
    found = _weapon_words(anim, npc)
    return found[0][2] if found else "unarmed"


def arm(anim, npc, picked=None):
    """(weapon, the word the prompts call it, guessed): the weapon picked, or guessed from the appearance ('auto' or none), and
    its word there ('longsword'), else the weapon's own noun. Unarmed has no word."""
    guessed = picked in (None, "auto")
    found = _weapon_words(anim, npc)
    weapon = (found[0][2] if found else "unarmed") if guessed else picked
    spec = anim["weapons"][weapon]
    words = [word for _, _, kind, word in found if kind == weapon and word not in spec.get("not_nouns", [])]
    return weapon, (words[0] if words else spec.get("noun")), guessed


def passing_frame_prompt(direction, style, key, freeform=False):
    """Advance a drawn landing pose into a passing pose while retaining its sprite design."""
    return {
        "positive": (
            "Edit the 16-bit pixel-art character in the first image. "
            f"Keep the exact same side profile facing {direction}, face, hair, headwear, clothing, accessories, proportions and pixel palette. "
            "Change the legs to the passing pose: the leg that was forward stands straight directly below the hips, bearing the weight, "
            "and the other knee bends so that boot is lifted off the ground right next to the standing boot. "
            f"Both boots are directly under the hips, close together. Keep the entire character head to toe, {_tail(style, key, freeform)}"
        ),
        "negative": prompts._edit_negative(style),
    }


def guided_frame_prompt(anim, clip_id, direction, who, style, key, freeform=False, kind=None):
    """Prompt for a frame drawn from a puppet: the puppet is the first reference, the character's sprite the second. `kind` is the
    kind of pose the frame is ('contact', 'passing', 'step'...), which can add wording of its own."""
    clip, d = anim["clips"][clip_id], anim["directions"][direction]
    keep = f"{prompts.keep_phrase(freeform)}, and keep the exact same {style['edit_name']} art style, line style and color palette"
    notes = anim.get("guided_notes", {}).get(direction, {})
    by_pose = notes.get("by_pose", {}).get(kind, "") if kind else ""
    text = anim["guided_prompt"].format(who=who, verb=clip["verb"], view=d["view"], backdrop=prompts.KEY_PHRASES[key], keep=keep,
                                        caught=notes.get("caught", ""), note=notes.get("note", "") + by_pose)
    return {"positive": text, "negative": prompts._edit_negative(style)}


def frame_counts(clip):
    """The frame counts a clip can be made with."""
    if clip.get("frames"):
        return sorted(clip["frames"])
    tables = list(clip.get("weapon_poses", {}).values()) or [clip.get("poses", {})]       # the attack: one table per weapon
    return sorted({int(n) for poses in tables for group in poses.values() for n in group})


def small_body(job):
    """Whether this job draws the small-sprite body (its animation request's 'body')."""
    return ((getattr(job, "options", None) or {}).get("animations") or {}).get("body") == "small"


def redraw_views(job):
    """The views an animation request asked to draw again (its 'redraw' list), or None when it did not ask. Asking, even for
    no view, also keeps the directions of each clip that the request does not make: one view drawn again with another engine
    (the backup), and the clip's other directions as they were."""
    return ((getattr(job, "options", None) or {}).get("animations") or {}).get("redraw")


def _redraw_seed(job, seed, redraw):
    """A view drawn again on request gets a new seed (the same engine and seed would draw the same picture), unless the
    request gave one."""
    if redraw and job.options.get("seed") is None and not job.options.get("reroll"):
        return random.randrange(2 ** 32)
    return seed


def _clip_count(clip, opts):
    """The frame count a request makes a generated or procedural clip in."""
    if clip["kind"] == "procedural":
        return opts["frames"] if opts["frames"] in clip["frames"] else clip["frames"][0]
    return opts["frames"]


def _remirrors_left(old, mirror, made):
    """Whether a kept clip's left, a mirror of its right, is mirrored again from a right made now."""
    return bool(mirror and "right" in made and (old.get("mirrored") or {}).get("left") == "right")


def keep_refusal(npc, opts, data):
    """Why a request that keeps each clip's other directions cannot (they have another frame count), or None. Asked before a
    job starts, so a GPU run is not spent on frames that could not join the clip."""
    if opts.get("redraw") is None:
        return None
    spec, made = data["animations"], (npc.get("assets") or {}).get("animations") or {}
    small = opts.get("body") == "small"
    drawn = set(opts["dirs"])
    for clip_id in opts["clips"]:
        clip = spec["clips"][clip_id]
        old = made.get(SMALL + clip_id if small else clip_id) or {}
        if clip["kind"] == "rigged" or not old.get("files"):
            continue
        kept = [d for d in old.get("order", []) if d not in drawn and not (d == "left" and _remirrors_left(old, opts["mirror_left"], drawn))]
        count = _clip_count(clip, opts)
        if kept and old.get("frames") != count:
            return (f"The {clip['label'].replace(' (experimental)', '').lower()} has {old.get('frames')} frames in "
                    f"{', '.join(kept)}, and this request makes {count}: ask for {old.get('frames')} frames to keep them, or make "
                    f"every direction again")
    return None


def _keep_directions(old, meta, count, experimental, passed):
    """Put a clip's directions that this request did not make back beside the ones it made (a request with a 'redraw' list):
    their frames, engines, report and flags, and whether each has passed."""
    made = meta["order"]
    kept = [d for d in old.get("order", []) if d not in made and d in old["files"]]
    if not kept:
        return
    if old.get("frames") != count:
        raise ComfyError(f"The clip has {old.get('frames')} frames in {', '.join(kept)} and {count} in {', '.join(made)}: "
                         f"make every direction again")
    order = [d for d in ("down", "left", "right", "up") if d in made or d in kept]
    old_engines = old.get("engines") if isinstance(old.get("engines"), dict) else {}
    old_report = old.get("report") or {}
    meta["order"] = order
    meta["files"] = {d: meta["files"].get(d) or old["files"][d] for d in order}
    meta["engines"] = {d: meta["engines"].get(d, old_engines.get(d, [])) for d in order}
    if "left" in kept and (old.get("mirrored") or {}).get("left") == "right":
        meta["mirrored"] = {"left": "right"}
    if "down" in kept and old.get("front"):
        meta["front"] = old["front"]
    flags = [f for f in old_report.get("flags", []) if f.split(":", 1)[0] in kept] + meta["report"]["flags"]
    meta["report"] = {"directions": {**{d: v for d, v in (old_report.get("directions") or {}).items() if d in kept},
                                     **meta["report"]["directions"]},
                      "flags": flags, "ok": not flags, "kept": kept}
    unproven = [d for d in order if experimental and d not in passed]
    meta["experimental"] = bool(unproven)
    if experimental:
        meta["experimental_directions"] = unproven


def generated_directions(dirs, mirror_left):
    """Directions that need real generation: 'left' is a mirror of 'right' unless asked otherwise."""
    wanted = [d for d in dirs if not (d == "left" and mirror_left)]
    if "left" in dirs and mirror_left and "right" not in wanted:
        wanted.append("right")
    return wanted


# ---- generation (talks to ComfyUI) -------------------------------------------------------------------------------------------
class Animator:
    """Runs the steps of an animation job. `job` needs .npc_id, .options, .cancel (an Event) and .cache (a dict)."""

    def __init__(self, comfy, lib, cfg):
        self.comfy, self.lib, self.cfg = comfy, lib, cfg

    def settings(self, quality_id):
        q = self.cfg["quality"].get(quality_id) or self.cfg["quality"]["standard"]
        return tuple(q["anim"]), q["anim_steps"]

    def _edit(self, job, refs, pr, seed, steps, size, engine=None):
        """One edit with the job's edit engine (or `engine`). When that engine could not draw it (the built-in one did), the reason
        is left in job.cache["engine_note"] for the step."""
        png, used = engines.edit(self.comfy, engine or job.options.get("edit_model"), refs, pr["positive"], seed, steps, self.cfg["edit_cfg"],
                                 size=size, negative=pr["negative"], cancel=job.cancel)
        if used.get("engine_note"):
            job.cache["engine_note"] = used["engine_note"]
        return png, licences.picture_engine(used, edit=True)

    def walk_engine(self, job):
        """The engine that draws this job's walks (the walk_model option, engines.walk_engine), decided once per job."""
        if "walk_engine" not in job.cache:
            job.cache["walk_engine"] = engines.walk_engine(self.comfy, job.options.get("walk_model", "auto"), job.options.get("edit_model"))
        return job.cache["walk_engine"]

    def _direction_engine(self, job, source, view, small):
        """The engine that draws one direction of a clip: the walk engine for a walk, the edit model for the rest. The small
        body's walk on "auto" has the walk engine draw its side only: from behind SenseNova U1.6 Edit drew the front of the
        costume under a turned head (5 of 6 characters) and from the front it barely moved the legs (3 of 6), where
        Qwen-Image-Edit 2511 read 5 of 6 each way; from the side it was the other way round, 6 of 6 against 3 of 6
        (2026-12-10, docs/animation.md). A walk engine named in the request draws every direction."""
        if not source.get("walk_model"):
            return job.options.get("edit_model")
        if small and view != "side" and job.options.get("walk_model", "auto") == "auto":
            return job.options.get("edit_model")
        return self.walk_engine(job)

    def _upload(self, job, name, png):
        return self.comfy.upload_image(png, f"{job.npc_id}_{name}.png")

    def _front_meta(self, job):
        """What the job's body stands on: the sprite, or the small body's front view."""
        assets = self.lib.get(job.npc_id)["assets"]
        if small_body(job):
            meta = assets.get("animation_views", {}).get(SMALL + "down")
            if not meta:
                raise ComfyError("The small body starts from its front view, drawn from the portrait: draw that first")
            return meta
        meta = assets.get("sprite")
        if not meta:
            raise ComfyError("Animation starts from the full-body sprite: generate the sprite first")
        return meta

    def _view_name(self, job, direction):
        """The stored view a direction's reference is. The small body has its own ('small_right'), and its front stands relaxed
        already, so it is also its relaxed front."""
        if not small_body(job) or direction.startswith(SMALL):
            return direction
        return SMALL + ("down" if direction == FRONT_RELAXED else direction)

    def front_reference(self, job, size):
        """The sprite's raw canvas (flat backdrop) at animation size, uploaded once per job; the small body's front view for a
        small-body job."""
        cache = job.cache.setdefault("refs", {})
        if "front" in cache and cache["front"]["size"] == tuple(size):
            return cache["front"]
        meta = self._front_meta(job)
        im = Image.open(io.BytesIO(self.lib.read_asset(job.npc_id, meta.get("raw") or meta["file"]))).convert("RGB")
        if im.size != tuple(size):
            im = pad_to(im, size).resize(tuple(size), Image.LANCZOS)     # a square battle picture: padded, not stretched
        buf = io.BytesIO()
        im.save(buf, "PNG")
        cache["front"] = {"name": self._upload(job, "anim_front", buf.getvalue()), "png": buf.getvalue(), "size": tuple(size),
                          "key": meta.get("key")}
        return cache["front"]

    def _view_reference(self, job, direction):
        name = self._view_name(job, direction)
        cache = job.cache.setdefault("refs", {})
        if name not in cache:
            png = self.lib.read_asset(job.npc_id, f"animations/views/{name}.png")
            cache[name] = {"name": self._upload(job, f"anim_view_{name}", png), "png": png}
        return cache[name]

    def _references(self, job, strategy, direction, front):
        """The uploaded names of a list of references ('front' the sprite, 'canonical' the direction's view, 'relaxed' the
        relaxed front view)."""
        names = []
        for ref in strategy:
            if ref == "front":
                names.append(front["name"])
            elif ref == "relaxed":
                names.append(self._view_reference(job, FRONT_RELAXED)["name"])
            elif direction != "down":
                names.append(self._view_reference(job, direction)["name"])
        return names

    def _canonical_cut(self, job, direction, hard_edges):
        """The cut-out reference figure for a direction (measured against, never sent to ComfyUI). Read locally."""
        name = self._view_name(job, direction)
        cache = job.cache.setdefault("canon", {})
        if name not in cache:
            if name == "down":
                meta = self._front_meta(job)
                png = self.lib.read_asset(job.npc_id, meta.get("raw") or meta["file"])
            else:
                png = self.lib.read_asset(job.npc_id, f"animations/views/{name}.png")
            cache[name] = cutout(png, hard_edges, flat_shadows=name.startswith(READY))   # a ready stance is a battle pose
        return cache[name]

    def view_exists(self, npc, direction):
        return direction in npc.get("assets", {}).get("animation_views", {}) and \
            self.lib.resolve(npc["id"], f"animations/views/{direction}.png").exists()

    def make_view(self, job, npc, data, direction, seed):
        """Generate the canonical side/back view, or the relaxed front view (FRONT_RELAXED), unless it exists and we are not
        re-rolling."""
        if direction.startswith(SMALL):
            return self._make_small_view(job, npc, data, direction, seed)
        size, steps = self.settings(job.options["quality"])
        ready = direction.startswith(READY)                     # a ready view: square, like the battle frames, and drawn from
        if ready:                                               # the relaxed view of its direction as well as the sprite
            size = battle_size(size)
        front = self.front_reference(job, size)
        redraw = direction in (redraw_views(job) or ())
        armed = arm(data["animations"], npc, job.options["animations"].get("weapon")) if ready else None
        if self.view_exists(npc, direction) and not (job.options.get("reroll") or job.cache.get("sprite_regenerated") or redraw
                                                     or _other_weapon(npc, direction, armed)):
            self._view_reference(job, direction)
            return
        seed = _redraw_seed(job, seed, redraw)
        style = data["styles"][npc["style"]]
        key = front["key"] or prompts.pick_key(npc, style)
        pr = view_prompt(data["animations"], direction, style, key, npc.get("freeform", False),
                         weapon_ready(data["animations"], *armed[:2]) if armed else None)
        side = direction[len(READY):]
        refs = self._references(job, data["animations"]["battle_refs"][side], side, front) if ready else [front["name"]]
        png, engine = self._edit(job, refs, pr, seed, steps, size)
        self.lib.write_asset(job.npc_id, f"animations/views/{direction}.png", media.label(png, [engine]))
        job.cache.setdefault("refs", {}).pop(direction, None)
        job.cache.get("canon", {}).pop(direction, None)
        self._view_reference(job, direction)

        def apply(n):
            n["assets"].setdefault("animation_views", {})[direction] = {
                "file": f"animations/views/{direction}.png", "seed": seed, "prompt": pr["positive"], "created": now(), "size": list(size),
                "engines": [engine], **({"weapon": armed[0], "weapon_word": armed[1], "weapon_guessed": armed[2]} if armed else {})}
        self.lib.update(job.npc_id, apply)

    def _make_small_view(self, job, npc, data, direction, seed):
        """A view of the small-sprite body: its front ('small_down') redrawn from the portrait about 2.5 heads tall (the pixel game
        kit's step 1 drew it so on Qwen-Image-Edit 2511), or a side or back view drawn from that front with the normal views' words.
        Kept unless re-rolling, or the portrait or (for a side or back view) the small front was redrawn in this job."""
        side = direction[len(SMALL):]
        stale = (npc.get("assets", {}).get("animation_views", {}).get(direction) or {}).get("stale")    # a portrait made since
        redraw = direction in (redraw_views(job) or ())
        fresh = job.options.get("reroll") or stale or job.cache.get("portrait_regenerated") or redraw or \
            (side != "down" and job.cache.get("small_front_regenerated"))
        if self.view_exists(npc, direction) and not fresh:
            return
        seed = _redraw_seed(job, seed, redraw)
        size, steps = self.settings(job.options["quality"])
        spec, style = data["animations"]["small_body"], data["styles"][npc["style"]]
        if side == "down":
            portrait = self.lib.get(job.npc_id)["assets"].get("portrait")
            if not portrait:
                raise ComfyError("The small body is drawn from the portrait: generate the portrait first")
            refs = [self._upload(job, "anim_small_portrait", self.lib.read_asset(job.npc_id, portrait.get("raw") or portrait["file"]))]
            key, text = prompts.pick_key(npc, style), spec["front"]
        else:
            front = self.front_reference(job, size)
            refs, key = [front["name"]], front["key"] or prompts.pick_key(npc, style)
            text = f"{data['animations']['canonical_prompts'][side]}, {spec['keep']}"
        pr = {"positive": f"{text}, {_tail(style, key, npc.get('freeform', False))}",
              "negative": f"{prompts._edit_negative(style)}, {spec['negative']}"}
        png, engine = self._edit(job, refs, pr, seed, steps, size)
        self.lib.write_asset(job.npc_id, f"animations/views/{direction}.png", media.label(png, [engine]))
        job.cache.get("refs", {}).pop(direction, None)
        job.cache.get("canon", {}).pop(direction, None)
        if side == "down":
            job.cache.get("refs", {}).pop("front", None)        # the job's front reference is this drawing
            job.cache["small_front_regenerated"] = True          # side and back views drawn from the old front no longer match it

        def apply(n):
            views = n["assets"].setdefault("animation_views", {})
            if side == "down":                                   # what was drawn from the old front: redrawn in this job, or out of date
                for name, meta in views.items():
                    if name.startswith(SMALL):
                        meta["stale"] = True
                for clip_id, meta in n["assets"].get("animations", {}).items():
                    if clip_id.startswith(SMALL):
                        meta["stale"] = True
            views[direction] = {"file": f"animations/views/{direction}.png", "seed": seed, "prompt": pr["positive"], "created": now(),
                                "size": list(size), "engines": [engine], "body": "small",
                                **({"key": key, "from": "portrait"} if side == "down" else {})}
        self.lib.update(job.npc_id, apply)

    def _puppet(self, job, npc, direction, index, count, size, hard):
        """The drawn pose for frame `index` of a guided clip, in the character's colours, and its uploaded name."""
        if "palette" not in job.cache:
            palette = pose.sample_palette(self._canonical_cut(job, "down", hard))
            if not npc.get("freeform"):                      # a hat hides the hair in the picture, so its colour comes from the data
                palette["hair"] = pose.hair_colour(npc["appearance"].get("hair"))
            job.cache["palette"] = palette
        view = pose.VIEW_OF[direction]
        image = pose.paint(pose.cycle(view, count)[index][1], view, job.cache["palette"], size, height=GUIDE_HEIGHT, floor=GUIDE_FLOOR)
        buf = io.BytesIO()
        image.save(buf, "PNG")
        return image, self._upload(job, f"puppet_{direction}_{index}", buf.getvalue())

    def make_direction(self, job, step, npc, data, clip_id, direction, seed):
        """All frames of one clip in one direction, keeping the best of N candidates per frame.

        A guided clip (the walk) draws a puppet of each pose first and repaints it as the character. All its frames share
        one seed, because the seed decides the look (measured: at one seed the stride frames came out facing the camera and
        the passing frames had auburn hair; frames redrawn with another seed looked like another outfit). Which seed suits the
        whole cycle is found on two probe frames, the first stride and the first passing step, which are the poses a seed most
        often gets wrong: a seed is accepted when both come out right (up to GUIDE_SEEDS seeds are tried, the best is taken
        otherwise) and the other frames are then drawn with it. A later frame that still fails is drawn again with other
        seeds (up to GUIDE_TRIES draws), and the best draw is kept.
        """
        anim, opts = data["animations"], job.options["animations"]
        clip = anim["clips"][clip_id]
        rigged = clip["kind"] == "rigged"                # the cut-out walk: only the first frame of the clip it draws from, the step
        small = small_body(job)
        if small and clip_id not in anim["small_body"]["clips"]:
            raise ComfyError(f"The small body has no '{clip_id}': it makes {', '.join(anim['small_body']['clips'])}")
        out_id = SMALL + clip_id if small else clip_id
        source_id = clip.get("draws_from", clip_id)
        source = anim["clips"][source_id]
        count, candidates = (4 if rigged else opts["frames"]), opts["candidates"]
        wanted = [0] if rigged else list(range(count))
        if rigged:
            missing = posekeys.availability(self.comfy)["missing"]
            if missing:                                  # found before the drawing is made, not after
                raise ComfyError("The cut-out walk finds the character's joints with SDPose, and ComfyUI is missing "
                                 + ", ".join(missing))
        size, steps = self.settings(job.options["quality"])
        if clip.get("battle"):
            size = battle_size(size)
        style = data["styles"][npc["style"]]
        guided = bool(source.get("guide")) and style.get("guided_walk", True)    # flat-shaded styles get the puppet handed back: words instead
        guided = guided and not small                    # the puppet stands in the normal body's proportions
        freeform = npc.get("freeform", False)
        hard = style.get("hard_edges", False)
        view = pose.VIEW_OF[direction]
        engine_id = self._direction_engine(job, source, view, small)
        retry_passing = (not guided and clip_id == "walk" and view == "side" and npc["style"] == "pixel"
                         and engine_id == "qwen2511")
        front = self.front_reference(job, size)
        key = front["key"] or prompts.pick_key(npc, style)
        strategy = refs_for(anim, clip, direction, guided)
        weapon = noun = None
        if clip.get("battle"):                             # worded for the weapon picked, or the one the appearance names
            weapon, noun, guessed = arm(anim, npc, opts.get("weapon"))
        names = self._references(job, strategy, direction, front)
        canonical = self._canonical_cut(job, direction, hard)
        if canonical is None:
            raise ComfyError(f"Could not cut out the {direction} view: its background is not one flat colour")
        bad_draw = (-1.0, {"fits": False, "facing": False, "head": 0.0, "stride_error": 1.0, "legs": 0.0, "ok": False})

        def draw(i, first_seed, tries, note=""):
            """Draw frame i with up to `tries` seeds, keeping the best result and its engine."""
            job.touch()                                      # lets the UI show progress inside a long step
            if guided:
                puppet, puppet_name = self._puppet(job, npc, direction, i, count, size, hard)
                kind = pose.cycle(view, count)[i][0].rsplit("_", 1)[0]
                pr = guided_frame_prompt(anim, source_id, direction, prompts._who(npc), style, key, freeform, kind)
                refs = [puppet_name] + names
            else:
                pr = frame_prompt(anim, source_id, direction, i, count, style, key, freeform, weapon, noun, small)
                refs = names
            best = None
            for k in range(tries):
                step["detail"] = ("the step" if rigged else f"frame {i + 1}/{count}") + note + (f", draw {k + 1}" if k else "")
                png, engine = self._edit(job, refs, pr, first_seed + 7919 * k, steps, size, engine_id)
                if guided:
                    full = cutout_full(png, hard)
                    score, detail = guided_score(full, puppet, view, canonical) if full is not None else bad_draw
                else:
                    cut = cutout(png, hard)
                    score, detail = candidate_score(cut, canonical) if cut is not None else (-1.0, {"head": 0, "legs": 0})
                    if retry_passing and cut is not None:
                        mask = _alpha_mask(cut)
                        detail.update(foot_spread=foot_spread(mask), torso_width=torso_width(mask))
                if best is None or score > best[0]:
                    best = (score, png, detail, k, engine)
                if guided and candidates == 1 and detail["ok"]:
                    break                                    # good enough: no need to spend another draw
            return best

        drawn, clip_seed = {}, seed
        if guided and candidates == 1:
            probes = wanted if rigged else pose.probe_indices(view, count)
            attempts = []
            for a in range(GUIDE_SEEDS):
                seed_a, tried = seed + 7919 * a, {}
                for i in probes:
                    tried[i] = draw(i, seed_a, 1, note=f", seed try {a + 1}")
                    if not tried[i][2]["ok"]:
                        break                                # this seed fails on a probe: no point drawing the other one with it
                attempts.append((seed_a, tried))
                if len(tried) == len(probes) and all(d[2]["ok"] for d in tried.values()):
                    break
            clip_seed, drawn = max(attempts, key=lambda at: (sum(d[2]["ok"] for d in at[1].values()), sum(d[0] for d in at[1].values())))
        for i in wanted:
            if i not in drawn:
                drawn[i] = draw(i, clip_seed, GUIDE_TRIES if guided and candidates == 1 else candidates)

        if retry_passing and all("foot_spread" in result[2] for result in drawn.values()):
            cycle = pose.WALK_CYCLES[count]
            landing = min(drawn[i][2]["foot_spread"] for i, phase in enumerate(cycle) if phase.startswith("contact_"))
            passing_limit = landing / STRIDE_CONTRAST_LIMIT
            reference = self._view_reference(job, direction)["name"]
            prompt = passing_frame_prompt(direction, style, key, freeform)
            for i, phase in enumerate(cycle):
                previous = drawn[i][2]
                if not phase.startswith("passing_") or previous["foot_spread"] <= passing_limit:
                    continue
                contact = drawn[i - count // 4]
                try:
                    contact_name = self._upload(job, f"walk_contact_{direction}_{i}", contact[1])
                except ComfyError:
                    break
                torso_limit = FACING_LIMITS[0] * contact[2]["torso_width"]
                for attempt in range(PASSING_REDRAWS):
                    step["detail"] = f"frame {i + 1}/{count}, refining the passing step (draw {attempt + 1})"
                    job.touch()
                    try:
                        png, engine = self._edit(job, [contact_name, reference], prompt, clip_seed + 7919 * attempt, steps, size, engine_id)
                    except ComfyError:
                        # A failed optional redraw leaves the original pose and its stride warning available.
                        break
                    cut = cutout(png, hard)
                    if cut is None:
                        continue
                    mask = _alpha_mask(cut)
                    spread = foot_spread(mask)
                    torso = torso_width(mask)
                    if not 0 < spread <= passing_limit or torso > torso_limit:
                        continue
                    score, detail = candidate_score(cut, canonical)
                    if detail["legs"] >= MIN_MOVED and detail["head"] >= previous["head"] - PASSING_HEAD_TOLERANCE:
                        detail.update(foot_spread=spread, torso_width=torso, passing_redraw=True)
                        drawn[i] = (score, png, detail, candidates + attempt, engine)
                        break

        raw_files, scores, frame_engines = [], [], []
        for i in wanted:
            score, png, detail, k, engine = drawn[i]
            rel = f"animations/{out_id}/raw/{direction}_{i}.png"
            self.lib.write_asset(job.npc_id, rel, media.label(png, [engine]))
            raw_files.append(rel)
            scores.append({"frame": i, "score": round(score, 3), "candidate": k, **detail})
            frame_engines.append(engine)

        def apply(n):
            slot = n["assets"].setdefault("animations", {}).setdefault(out_id, {})
            slot.setdefault("directions", {})[direction] = {"raw": raw_files, "scores": scores, "frames": len(wanted), "seed": clip_seed,
                                                            "refs": strategy, "candidates": candidates, "guided": guided,
                                                            "engines": sorted(set(frame_engines)), "frame_engines": frame_engines,
                                                            "created": now(), **({"pose": pose.cycle(view, count)[0][0]} if rigged else {}),
                                                            **({"weapon": weapon, "weapon_word": noun, "weapon_guessed": guessed}
                                                               if weapon else {})}
        self.lib.update(job.npc_id, apply)

    # ---- the cut-out walk (npcgen/cutout_walk.py) ---------------------------------------------------------------------------
    def _rig_files(self, clip_id, direction):
        base = f"animations/{clip_id}/rig/{direction}"
        return {"frame": f"{base}_frame.png", "geometry": f"{base}.json", "masks": f"{base}_masks.png"}

    def assemble_rigged(self, job, npc, data, clip_id):
        """The cut-out walk: the step drawing on the aligned canvas, its joints (SDPose) and pieces (SAM 3.1), the checks, then the
        walk itself. The pieces are saved, so a new gait or frame count is drawn later without ComfyUI (redraw_rigged). A drawing it
        cannot use is refused with the reason, and nothing already made is touched."""
        clip, opts = data["animations"]["clips"][clip_id], job.options["animations"]
        style = data["styles"][npc["style"]]
        count = opts.get("clip_frames", {}).get(clip_id) or clip["default_frames"]
        gait = opts.get("gait") or clip["default_gait"]
        info = self.lib.get(job.npc_id)["assets"].get("animations", {}).get(clip_id, {}).get("directions", {}).get("right")
        if not info or not info.get("raw"):
            raise ComfyError("The cut-out walk has no step drawing yet")
        cut = cutout(self.lib.read_asset(job.npc_id, info["raw"][0]), style.get("hard_edges", False))
        if cut is None:
            raise ComfyError("Could not cut out the step drawing: its background is not one flat colour")
        frame = align({"right": [cut]})["right"][0]
        key = (self.lib.get(job.npc_id)["assets"].get("sprite") or {}).get("key") or prompts.pick_key(npc, style)
        frame, _ = cutout_walk.drop_floor_shadow(frame, key)       # the backdrop's shadow under the boots, which the feet would carry
        engines.release(self.comfy)                                  # SDPose and SAM need little: a big edit engine would sit on the card
        try:
            joints, scores, sam = cutout_walk.detect(self.comfy, frame, job.npc_id, job.cancel)
        except cutout_walk.CutoutError as e:
            raise ComfyError(self._refusal([str(e)])) from None
        result = cutout_walk.cutout_walk(frame, joints, scores, sam, gait, count)
        if not result["ok"]:
            raise ComfyError(self._refusal(result["reasons"]))
        names = info.get("engines") or []
        files = self._rig_files(clip_id, "right")
        geometry, masks = cutout_walk.save_rig(result["rig"])
        self.lib.write_asset(job.npc_id, files["frame"], media.png(frame, models=names))
        self.lib.write_asset(job.npc_id, files["geometry"], geometry.encode("utf-8"))
        self.lib.write_asset(job.npc_id, files["masks"], masks)
        rig = {**files, "engines": names, "sam": sorted(w for w, found in sam.items() if found),
               "joints": {k: [round(v, 1) for v in p] for k, p in joints.items()}, "scores": {k: round(v, 3) for k, v in scores.items()}}
        self._store_rigged(job.npc_id, npc, clip_id, clip, style, result, names, gait, opts["dirs"], rig)

    @staticmethod
    def _refusal(reasons):
        return ("The cut-out walk cannot be made from this step drawing: " + "; ".join(reasons)
                + ". Draw the step again (re-roll), or make the AI walk ('walk') for this character.")

    def _store_rigged(self, npc_id, npc, clip_id, clip, style, result, names, gait, dirs, rig=None):
        """Write a cut-out walk's frames (left is the mirror of right) and its entry: fps, gait, the motion block and the report."""
        frames, info = result["frames"], result["info"]
        aligned = {"right": frames}
        if "left" in dirs:
            aligned["left"] = [ImageOps.mirror(f) for f in frames]
        order = [d for d in ("left", "right") if d in aligned]
        try:                                                         # the colours to hold: the character's own side view
            canonical = self._canonical_cut(types.SimpleNamespace(npc_id=npc_id, cache={}), "right", style.get("hard_edges", False))
        except OSError:
            canonical = None
        pal = palette(canonical if canonical is not None else frames[0])
        report = {**{k: v for k, v in result["checks"].items() if not isinstance(v, (list, dict))},
                  "leg_variation": round(leg_variation(frames), 3), "head_stability": round(head_stability(frames), 3),
                  "palette_coverage": round(min(palette_coverage(f, pal) for f in frames), 3), "gait": gait}
        files = {}
        for d in order:
            files[d] = []
            for i, frame in enumerate(aligned[d]):
                if style.get("monochrome"):
                    frame = grey_image(frame)
                rel = f"animations/{clip_id}/{d}_{i}.png"
                self.lib.write_asset(npc_id, rel, media.png(frame, models=names, optimize=True))
                files[d].append(rel)
        meta = {"kind": clip["kind"], "label": clip["label"], "fps": info["fps"], "loop": clip.get("loop", True), "frames": len(frames),
                "experimental": clip.get("experimental", False), "quality_note": clip.get("quality_note", ""), "gait": gait,
                "motion": {"distance_per_loop": info["distance_per_loop"], "loop_seconds": info["loop_seconds"], "canvas": CANVAS,
                           "baseline": BASELINE},                    # (the row the feet stand on: a game puts it on its floor)
                "canvas": CANVAS, "created": now(), "style": npc["style"], "order": order, "files": files,
                "engines": {d: sorted(names) for d in order}, "mirrored": {"left": "right"} if "left" in order else {},
                "report": {"directions": {"right": report}, "flags": result["flags"], "ok": not result["flags"]}}

        before = {rel for rels in (npc.get("assets", {}).get("animations", {}).get(clip_id, {}).get("files") or {}).values() for rel in rels}

        def apply(n):
            slot = n["assets"].setdefault("animations", {}).setdefault(clip_id, {})
            slot.update(meta)
            if rig is not None:
                slot["rig"] = rig
            slot.pop("stale", None)
        self.lib.update(npc_id, apply)
        for rel in before - {rel for rels in files.values() for rel in rels}:     # a walk redrawn with fewer frames
            try:
                self.lib.resolve(npc_id, rel).unlink()
            except (FileNotFoundError, KeyError):
                pass

    def redraw_rigged(self, npc_id, data, clip_id, gait=None, frames=None):
        """A cut-out walk drawn again from its saved pieces, with another gait or frame count. Local only: needs no ComfyUI."""
        npc = self.lib.get(npc_id)
        meta = npc.get("assets", {}).get("animations", {}).get(clip_id)
        clip = data["animations"]["clips"].get(clip_id)
        if not meta or not clip or clip["kind"] != "rigged" or not meta.get("rig"):
            raise ComfyError(f"This character has no cut-out '{clip_id}' to draw again: make it first")
        gait, count = gait or meta.get("gait") or clip["default_gait"], frames or meta["frames"]
        if gait not in clip["gaits"]:
            raise ComfyError(f"Unknown gait {gait!r}: {', '.join(clip['gaits'])}")
        if count not in frame_counts(clip):
            raise ComfyError(f"The cut-out walk has {', '.join(map(str, frame_counts(clip)))} frames, not {count}")
        files = meta["rig"]
        frame = Image.open(io.BytesIO(self.lib.read_asset(npc_id, files["frame"]))).convert("RGBA")
        rig = cutout_walk.load_rig(frame, self.lib.read_asset(npc_id, files["geometry"]).decode("utf-8"),
                                   self.lib.read_asset(npc_id, files["masks"]))
        walk, info = cutout_walk.render(rig, gait, count)
        bad, flags, nums = cutout_walk.check_walk(walk, info, rig)
        if bad:
            raise ComfyError(self._refusal(bad))
        result = {"frames": walk, "info": info, "flags": flags, "checks": {**meta["report"]["directions"]["right"], **nums}}
        self._store_rigged(npc_id, npc, clip_id, clip, data["styles"][npc["style"]], result, files.get("engines") or [], gait,
                           meta["order"])

    def assemble(self, job, npc, data, clip_id):
        """Cut out, measure, align and store the frames of one clip; build the report."""
        anim, opts = data["animations"], job.options["animations"]
        clip = anim["clips"][clip_id]
        if clip["kind"] == "rigged":
            return self.assemble_rigged(job, npc, data, clip_id)
        style = data["styles"][npc["style"]]
        hard = style.get("hard_edges", False)
        dirs, mirror = opts["dirs"], opts["mirror_left"]
        frames_by_dir, report_dirs, flags, recorded = {}, {}, [], {}
        front = None                                             # what a procedural clip's front was made from
        battle, weapon = bool(clip.get("battle")), None
        assets = self.lib.get(job.npc_id)["assets"]
        small = small_body(job)                                  # the small body's clip: stored as 'small_<clip>'
        out_id = SMALL + clip_id if small else clip_id

        if clip["kind"] == "procedural":
            count = opts["frames"] if opts["frames"] in clip["frames"] else clip["frames"][0]
            stance = bool(clip.get("stance"))                    # the battle idle: made from the ready views
            relaxed = not small and not stance and bool(clip.get("relaxed_front")) and \
                self.view_exists({"id": job.npc_id, "assets": assets}, FRONT_RELAXED)
            if "down" in generated_directions(dirs, mirror) and not stance:
                front = "small" if small else "relaxed" if relaxed else "sprite"   # an idle made before the view existed keeps the
            for d in generated_directions(dirs, mirror):                           # sprite's A-pose; the small front stands relaxed
                source = READY + d if stance else FRONT_RELAXED if d == "down" and relaxed else d
                still = self._canonical_cut(job, source, hard)
                if still is None:
                    what = "front (arms at the sides)" if source == FRONT_RELAXED else f"{d} ready" if stance else d
                    raise ComfyError(f"Could not cut out the {what} view")
                view = self._view_name(job, source)
                if view == "down":
                    sprite = assets["sprite"]
                    names = [licences.picture_engine(sprite)]
                else:
                    names = (assets.get("animation_views", {}).get(view) or {}).get("engines") or []
                recorded[d] = [names] * count
                placed = align_fixed({d: [still]}, [0])[0][d][0] if battle else align({d: [still]})[d][0]
                frames_by_dir[d] = procedural_idle(placed, count, clip["lift"], clip.get("chest", 0.0))
            aligned = frames_by_dir                              # already on the canvas: aligning again would cancel the breath
        else:
            count = opts["frames"]
            current = assets.get("animations", {}).get(out_id, {}).get("directions", {})
            for d in generated_directions(dirs, mirror):
                info = current.get(d)
                if not info or info["frames"] != count:
                    raise ComfyError(f"No {count}-frame {clip_id} frames for '{d}' yet")
                names = info.get("frame_engines")
                recorded[d] = [[name] for name in names] if names and len(names) == count else [info.get("engines") or []] * count
                cuts = [cutout_full(self.lib.read_asset(job.npc_id, rel), hard, flat_shadows=True) if battle
                        else cutout(self.lib.read_asset(job.npc_id, rel), hard) for rel in info["raw"]]
                if any(c is None for c in cuts):
                    raise ComfyError(f"Could not cut out every {d} frame: the background is not one flat colour")
                if battle:                                       # a pose, not a walk: the legs, head and palette checks do not apply
                    frames_by_dir[d] = cuts
                    weapon = weapon or ({"weapon": info["weapon"], "guessed": info.get("weapon_guessed", True)}
                                        if info.get("weapon") else None)
                    edges = [i + 1 for i, c in enumerate(cuts) if touches_edge(c)]
                    report_dirs[d] = {"cut_off": edges, "frames": info["scores"]}
                    if edges:
                        flags.append(f"{d}: frame{'s' if len(edges) > 1 else ''} {', '.join(map(str, edges))} "
                                     f"{'run' if len(edges) > 1 else 'runs'} off the edge of the drawing; re-roll this direction")
                    continue
                canonical = self._canonical_cut(job, d, hard)
                if clip.get("guide"):                                # frames drawn with different seeds differ in tone: see match_colours
                    cuts = [match_colours(c, canonical) for c in cuts]
                frames_by_dir[d] = cuts
                pal = palette(canonical)
                legs, head = leg_variation(cuts), head_stability(cuts)
                cover = min(palette_coverage(c, pal) for c in cuts)
                report_dirs[d] = {"leg_variation": round(legs, 3), "head_stability": round(head, 3), "palette_coverage": round(cover, 3),
                                  "frames": info["scores"]}
                if legs < (STATIC_LEG_VARIATION_FRONT_BACK if info.get("guided") and pose.VIEW_OF[d] != "side" else STATIC_LEG_VARIATION):
                    flags.append(f"{d}: the legs barely move between frames (variation {legs:.2f}); re-roll this direction or use more candidates")
                if head < HEAD_DRIFT_LIMIT:
                    flags.append(f"{d}: the head or hair changes shape between frames (stability {head:.2f}); try more candidates")
                if clip.get("guide"):
                    missed = [s["frame"] + 1 for s in info["scores"] if s.get("ok") is False]         # only drawn-from-a-puppet frames have an 'ok'
                    if missed:
                        flags.append(f"{d}: frame{'s' if len(missed) > 1 else ''} {', '.join(map(str, missed))} did not come out in the pose "
                                     f"drawn for {'it' if len(missed) == 1 else 'them'} (zoomed in or the feet in the wrong place); re-roll this direction")
                    if pose.VIEW_OF[d] == "side":
                        contrast = stride_contrast(cuts)
                        report_dirs[d]["stride_contrast"] = round(contrast, 2)
                        if contrast < STRIDE_CONTRAST_LIMIT:
                            flags.append(f"{d}: the feet stay too far apart during a passing step (stride contrast {contrast:.1f}), "
                                         f"so it can look like sliding; re-roll this direction")
                if clip_id == "run" and pose.VIEW_OF[d] == "side":
                    similarity = run_phase_similarity(cuts)
                    if similarity:
                        report_dirs[d]["phase_similarity"] = [round(v, 3) for v in similarity]
                        if all(v >= RUN_PHASE_SIMILARITY_LIMIT for v in similarity):
                            flags.append(f"{d}: the opposite run phases have nearly identical leg silhouettes; "
                                         "the cycle may look like two repeated frames")

            if battle:
                aligned, outside = align_fixed(frames_by_dir, clip.get("upright") or range(count), most=clip.get("most"))
                holds = {tuple(pair) for pair in clip.get("holds", [])}            # frames that keep one pose on purpose (the guard)
                for d in aligned:
                    overlap, change = frame_overlap(aligned[d]), frame_change(aligned[d])
                    report_dirs[d]["frame_overlap"] = [round(v, 3) for v in overlap]
                    report_dirs[d]["frame_change"] = [round(v, 3) for v in change]
                    same = [f"{i + 1} and {i + 2}" for i, (v, c) in enumerate(zip(overlap, change))
                            if v >= REPEAT_LIMIT and c < REPEAT_COLOUR and (i, i + 1) not in holds]
                    if same:
                        flags.append(f"{d}: frames {', '.join(same)} are almost the same pose; re-roll this direction")
                    if outside[d]:
                        report_dirs[d]["outside"] = [i + 1 for i in outside[d]]
                        flags.append(f"{d}: frame{'s' if len(outside[d]) > 1 else ''} {', '.join(str(i + 1) for i in outside[d])} "
                                     f"did not fit the canvas and {'are' if len(outside[d]) > 1 else 'is'} cut off; re-roll this direction")
            else:
                aligned = align(frames_by_dir)
            if clip.get("guide"):                               # align() gave every frame one height; put the step's up-and-down back
                aligned = {d: add_step_bob(fr, pose.step_bob(count, pose.VIEW_OF[d])) for d, fr in aligned.items()}
        old = (assets.get("animations", {}).get(out_id) or {}) if opts.get("redraw") is not None else {}
        if ("left" in dirs or _remirrors_left(old, mirror, aligned)) and mirror and "right" in aligned:
            aligned["left"] = [ImageOps.mirror(f) for f in aligned["right"]]
            recorded["left"] = recorded["right"]
        order = [d for d in ("down", "left", "right", "up") if d in aligned]
        files = {}
        for d in order:
            files[d] = []
            for i, frame in enumerate(aligned[d]):
                if style.get("monochrome"):                  # after the cut-out and the checks, which need the colours (keying.grey_image)
                    frame = grey_image(frame)
                rel = f"animations/{out_id}/{d}_{i}.png"
                self.lib.write_asset(job.npc_id, rel, media.png(frame, models=recorded[d][i], optimize=True))
                files[d].append(rel)
        experimental = clip.get("experimental") or small        # the small body's clips are judged on their own ('small_body')
        passed = set(anim["small_body"]["passed"].get(clip_id, []) if small else clip.get("passed", []))   # the directions an owner's
        if mirror and "right" in passed:                                                                  # check found reading correctly
            passed.add("left")                                  # a mirrored left is the right drawn the other way
        unproven = [d for d in order if experimental and d not in passed]
        label = f"{clip['label']}, {anim['small_body']['label']}" if small else clip["label"]
        note = anim["small_body"]["quality_note"] if small else clip.get("quality_note", "")
        meta = {"kind": clip["kind"], "label": label, "fps": clip_fps(clip, count), "loop": clip.get("loop", True), "frames": count,
                "experimental": bool(unproven), "quality_note": note,
                **({"experimental_directions": unproven} if experimental else {}),
                **({"clip": clip_id, "body": "small"} if small else {}),
                "canvas": CANVAS, "created": now(), "style": npc["style"], "order": order, "files": files,
                "engines": {d: sorted({name for names in recorded[d] for name in names}) for d in order},
                "mirrored": {"left": "right"} if "left" in order and mirror and "left" not in report_dirs else {},
                **({"front": front} if front else {}),
                **({"figure_h": BATTLE_FIGURE_H} if battle else {}),
                **({"weapon": weapon["weapon"], "weapon_guessed": weapon["guessed"]} if weapon else {}),
                "report": {"directions": report_dirs, "flags": flags, "ok": not flags}}
        if old.get("files"):
            _keep_directions(old, meta, count, experimental, passed)

        def apply(n):
            slot = n["assets"].setdefault("animations", {}).setdefault(out_id, {})
            slot.update(meta)
            slot.pop("stale", None)
        self.lib.update(job.npc_id, apply)

    def reassemble(self, npc_id, data, clip_id, gait=None, frames=None):
        """Re-run cut-out, alignment and the report from the stored raw frames. Local only: needs no ComfyUI. A cut-out walk is drawn
        again from its saved pieces, with another `gait` or number of `frames` when given. `clip_id` is the stored clip: the small
        body's are 'small_<clip>'."""
        npc = self.lib.get(npc_id)
        meta = npc.get("assets", {}).get("animations", {}).get(clip_id)
        if not meta or not meta.get("order"):
            raise ComfyError(f"This character has no '{clip_id}' animation to re-assemble")
        if meta.get("kind") == "rigged":
            return self.redraw_rigged(npc_id, data, clip_id, gait, frames)
        if gait or frames:
            raise ComfyError(f"Only the cut-out walk can be drawn again with another gait or frame count; '{clip_id}' is drawn frame by frame")
        small = meta.get("body") == "small"
        job = types.SimpleNamespace(npc_id=npc_id, cache={}, options={"animations": {
            "frames": meta["frames"], "dirs": meta["order"], "mirror_left": bool(meta.get("mirrored", {}).get("left")), "candidates": 1,
            **({"body": "small"} if small else {})}})
        self.assemble(job, npc, data, meta["clip"] if small else clip_id)
