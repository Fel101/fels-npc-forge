"""Framing for the pixel game kit's dialog busts and item icons. Pure functions on Pillow images: no ComfyUI.

Busts. A dialog bust is head and shoulders: by default a square 1.5 head widths across, from just above the top of the
hair, as the 2026-12-08 fit test on a 16-bit game framed them. The head is measured, not guessed. In the rows 10-35% down the
figure, it is the run of opaque pixels on the head's centre line, so a staff or a bow held beside the head is left out
(step 1's first try took in Maren's staff and Garran's sword). Its width is the median of those runs. Forge's expressions
are edits of the portrait at the same scale (a 992 px crop of the 1024 px portrait), so the whole set shares one bust
width, and each picture's own head position keeps the face still when a dialog box changes expression.

Icons. An item's main picture is a studio shot on a plain light backdrop (`data/items.json`), so the backdrop and its
floor shadow are keyed out here (see `cut_out`). The item is fitted to the icon with a margin for the outline. Long things
drawn upright (swords, spears, staves) are turned to the diagonal, as 16-bit games' icons draw them: a blade points up and
to the right, and anything else has its wider end there (an axe's head, a staff's top).
"""
import math

import numpy as np
from PIL import Image

from .keying import _border_connected, _dilate, _enclosed_regions

HEAD_BAND = (0.10, 0.35)    # the rows of a portrait's figure that hold the head (hair included), as shares of its height
HEAD_ROWS = (0.2, 0.8)      # then the head is measured again in these rows below the hair's top, as shares of its width
                            # (about the same rows on Forge's portraits, whose figure is about 2.2 head widths tall)
HEAD_WIDTHS = 1.5           # a bust is this many head widths across (its shorter side)
TOP_ROOM = 1 / 40           # room above the hair, as a share of the bust's side: a row at 48 px, for the outline
REACH = 0.08                # an expression is looked for this far from the portrait's place (a share of its size):
                            # Forge's are a centre cut 16 px smaller on each side (24 at High quality)
SAME_PICTURE = 0.25         # and lined up with it when at most this share of their two outlines differs

KEY_SIZE = 512              # item pictures are keyed at most this big: an icon is far smaller, and keying 1024 px took 5 s
BORDER = 0.02               # the backdrop is first fitted to this much of each edge of an item picture (at least 4 px)
BACKDROP_FIT = 14.0         # the border must sit this close to the fitted backdrop (RGB distance, 90th percentile) to key
BACKDROP_TOLERANCE = (8.0, 24.0)    # a pixel this close to the backdrop is backdrop: 4x the border's own scatter, within these
SHADOW_DARKNESS = (0.35, 1.02)      # a floor shadow is the backdrop darkened evenly: each channel times about the same factor,
SHADOW_TINT = 0.06                  # within this of each other (so it has the backdrop's hue),
SHADOW_STEEPNESS = 12.0             # and changing gently: no jump this big between neighbouring pixels within 2 px (at
                                    # KEY_SIZE). On 12 item pictures, 5 to 16 kept every pixel of every blade, and 12 took the
                                    # floor shadows; a 4 px window instead of neighbours let a flat grey blade be eaten from its point
CUT_OUT = 0.01              # a picture at least this clear is taken as already cut out
SPECK = 0.01                # a separate bit of the cut-out under this share of it is a fleck of floor or shadow, not the item
END_TRIM = 0.03             # the wide end of a long thing is found leaving out this much of each end (a shadow under a tip)
LONG = 2.5                  # an upright item at least this many times taller than wide is turned to the diagonal
ICON_COVER = 0.25           # a pixel art icon's pixel is solid when the item covers a quarter of it (thin blades survive)
BLADES = ("sword", "cutlass", "dagger")      # item kinds whose point, not their wider end (the hilt), goes up and right


def solid(img):
    return np.asarray(img.getchannel("A")) >= 128


def has_transparency(img):
    """True for a picture that is already cut out: at least CUT_OUT of it clear. Some engines (Ming) save an alpha channel
    that is opaque everywhere but for noise (251 to 255), which is not a cut-out."""
    if img.mode not in ("RGBA", "LA", "PA"):
        return False
    alpha = np.asarray(img.getchannel("A"))
    return bool((alpha < 128).mean() >= CUT_OUT)


# ---- busts ------------------------------------------------------------------------------------------------------------
def _longest_run(row):
    edges = np.flatnonzero(np.diff(np.concatenate([[0], row.astype(np.int8), [0]])))
    starts, ends = edges[::2], edges[1::2]
    i = int(np.argmax(ends - starts))
    return int(starts[i]), int(ends[i])


def _run_at(row, x):
    """(first, end) of the run of opaque pixels in this row that holds column x, or None."""
    if not row[x]:
        return None
    gaps = np.flatnonzero(~row)
    left, right = gaps[gaps < x], gaps[gaps > x]
    return (int(left[-1]) + 1 if left.size else 0), (int(right[0]) if right.size else len(row))


def head(img, rows=None, top=None):
    """{"left", "right", "top"} of the head in a portrait or an expression, in its pixels, or None when it is empty. The
    head is measured in `rows` (first, end) below the top of the hair (`top`, by default the figure's first row); by
    default HEAD_BAND of the figure's height. Its top is the first row with anything between its sides: a bow tip or a
    staff beside the head that reaches higher is not the head."""
    mask = solid(img)
    filled = np.flatnonzero(mask.any(1))
    if not filled.size:
        return None
    first_row, height = int(filled[0]), int(filled[-1]) + 1 - int(filled[0])
    top = first_row if top is None else max(0, int(top))
    first, end = rows or (int(height * HEAD_BAND[0]), max(1, int(height * HEAD_BAND[1])))
    band = [y for y in range(top + first, min(mask.shape[0], top + max(end, first + 1))) if mask[y].any()] or [first_row]
    centre = int(np.median([sum(_longest_run(mask[y])) // 2 for y in band]))
    spans = [s for y in band if (s := _run_at(mask[y], centre))] or [_longest_run(mask[y]) for y in band]
    left, right = int(np.median([s[0] for s in spans])), int(np.median([s[1] for s in spans]))
    above = np.flatnonzero(mask[:, left:max(right, left + 1)].any(1))
    return {"left": left, "right": right, "top": int(above[0]) if above.size else first_row}


def _mismatch(a, b, dx, dy):
    """The share of the two outlines that differs where `b`, placed at (dx, dy) in `a`'s pixels, overlaps `a`."""
    y0, y1 = max(0, dy), min(a.shape[0], b.shape[0] + dy)
    x0, x1 = max(0, dx), min(a.shape[1], b.shape[1] + dx)
    if y1 - y0 < a.shape[0] // 2 or x1 - x0 < a.shape[1] // 2:
        return 1.0
    pa, pb = a[y0:y1, x0:x1], b[y0 - dy:y1 - dy, x0 - dx:x1 - dx]
    return float((pa ^ pb).sum()) / max(1, int((pa | pb).sum()))


def place(reference, img, reach=REACH):
    """(dx, dy): where `img` sits in `reference`'s pixels (its pixel (x, y) is the reference's (x + dx, y + dy)), found by
    lining up their outlines, or None when they do not line up (not the same drawing at the same scale). Forge's
    expressions are a smaller centre cut of the portrait, redrawn about the face, so most of the outline matches."""
    a, b = solid(reference), solid(img)
    far = max(1, round(reach * max(a.shape)))
    step = 4
    sa, sb, coarse = a[::step, ::step], b[::step, ::step], -(-far // step)
    best = min((_mismatch(sa, sb, dx, dy), dx * step, dy * step)
               for dy in range(-coarse, coarse + 1) for dx in range(-coarse, coarse + 1))
    best = min((_mismatch(a, b, dx, dy), dx, dy) for dy in range(best[2] - step, best[2] + step + 1)
               for dx in range(best[1] - step, best[1] + step + 1))
    return (best[1], best[2]) if best[0] <= SAME_PICTURE else None


def bust_boxes(images, size, head_widths=HEAD_WIDTHS):
    """One crop box (x0, y0, x1, y1) per picture for a width x height bust, or None for an empty picture (bust_plan)."""
    return bust_plan(images, size, head_widths)[0]


def bust_plan(images, size, head_widths=HEAD_WIDTHS):
    """(boxes, flat): one crop box (x0, y0, x1, y1) per picture for a width x height bust, or None for an empty picture,
    and per picture whether its bust is flat on top (the hair runs off the top of every picture of its set, or the box
    cuts half a bust pixel or more off it).

    The bust's shorter side is `head_widths` head widths, its longer side keeps the frame's shape, and it starts just
    above the hair. The pictures are first lined up with the first one (place), and the whole set gets one box in the
    part they all show: a dialog that swaps expressions does not jump, even when the hair runs off the top of the
    picture. A box that would run past that part's bottom or sides (a tall bust from a head-and-shoulders portrait) is
    made smaller about the head, so the body always reaches the frame's edge. A picture that does not line up gets a
    box of its own."""
    heads = [head(im) for im in images]
    boxes, flat = [None] * len(images), [False] * len(images)
    left = [i for i, hd in enumerate(heads) if hd]
    while left:
        ref, group, rest = left[0], {left[0]: (0, 0)}, []
        for i in left[1:]:
            shift = place(images[ref], images[i])
            group.update({i: shift}) if shift else rest.append(i)
        _set_box(images, heads, group, size, head_widths, boxes, flat)
        left = rest
    return boxes, flat


def _set_box(images, heads, group, size, head_widths, boxes, flat):
    w, h = size
    # the part every picture shows, in the first picture's pixels
    x_lo = max(dx for dx, _ in group.values())
    y_lo = max(dy for _, dy in group.values())
    x_hi = min(dx + images[i].width for i, (dx, _) in group.items())
    y_hi = min(dy + images[i].height for i, (_, dy) in group.items())
    top = max(y_lo, float(np.median([heads[i]["top"] + dy for i, (_, dy) in group.items()])))
    width = float(np.median([heads[i]["right"] - heads[i]["left"] for i in group]))
    # measured again in the same rows below the hair in every picture (a share of the head width), from the set's top
    rows = tuple(round(share * width) for share in HEAD_ROWS)
    again = {i: head(images[i], rows, top - dy) for i, (_, dy) in group.items()}
    lefts = [again[i]["left"] + dx for i, (dx, _) in group.items()]
    rights = [again[i]["right"] + dx for i, (dx, _) in group.items()]
    cx, side = (float(np.median(lefts)) + float(np.median(rights))) / 2, (float(np.median(rights)) - float(np.median(lefts))) * head_widths
    cw, ch = side * max(1.0, w / h), side * max(1.0, h / w)
    y0 = max(float(y_lo), top - side * TOP_ROOM)
    shrink = min(1.0, (y_hi - y0) / ch, (x_hi - x_lo) / cw)
    cw, ch = cw * shrink, ch * shrink
    x0 = min(max(float(x_lo), cx - cw / 2), x_hi - cw)
    # the highest the hair is seen in any picture, and whether that picture shows the top of it
    seen, i = min((heads[i]["top"] + dy, i) for i, (_, dy) in group.items())
    cut = heads[i]["top"] == 0 or y0 - seen >= 0.5 * ch / h
    for i, (dx, dy) in group.items():
        boxes[i], flat[i] = (x0 - dx, y0 - dy, x0 - dx + cw, y0 - dy + ch), cut


# ---- icons ------------------------------------------------------------------------------------------------------------
def _terms(hgt, wid, degree):
    ys, xs = np.mgrid[0:hgt, 0:wid]
    x, y = xs / max(1, wid - 1) - 0.5, ys / max(1, hgt - 1) - 0.5
    return np.stack([x ** i * y ** j for i in range(degree + 1) for j in range(degree + 1 - i)], axis=-1)


def _surface(rgb, mask, degree):
    """A smooth surface (a polynomial in x and y of this degree, per channel) fitted to the pixels in `mask`: (h, w, 3)."""
    terms = _terms(*mask.shape, degree)
    coef, *_ = np.linalg.lstsq(terms[mask], rgb[mask], rcond=None)
    return sum(terms[..., k:k + 1] * coef[k] for k in range(coef.shape[0]))   # by hand: no @ (see anim._apply)


def _steepness(level, reach=2):
    """The largest jump in brightness between neighbouring pixels within `reach` pixels of each pixel. A soft shadow's is
    small everywhere; an item's is large near its edge, however thin the item (a blade's point one pixel wide)."""
    jump = np.zeros_like(level)
    dx, dy = np.abs(np.diff(level, axis=1)), np.abs(np.diff(level, axis=0))
    jump[:, :-1], jump[:, 1:] = np.maximum(jump[:, :-1], dx), np.maximum(jump[:, 1:], dx)
    jump[:-1], jump[1:] = np.maximum(jump[:-1], dy), np.maximum(jump[1:], dy)
    for axis in (0, 1):                                              # the most within reach: across, then down
        padded = np.pad(jump, [(reach, reach) if a == axis else (0, 0) for a in (0, 1)], mode="edge")
        jump = np.max([np.take(padded, range(k, k + level.shape[axis]), axis=axis) for k in range(2 * reach + 1)], axis=0)
    return jump


def cut_out(img):
    """An item's picture as a cut-out (RGBA, at most KEY_SIZE): its own transparency when it has some, else its studio
    backdrop keyed out. None when the backdrop is not plain enough to key (a scene, or marks on it).

    Forge's item pictures sit on a light backdrop that falls off from light to shade (195 to 248 across one picture), with
    a soft floor shadow under things that rest on the ground. The backdrop is a smooth surface fitted first to the border
    and then again to every pixel that is plainly backdrop. The floor shadow is the backdrop darkened evenly and gently,
    so it is flooded in from the backdrop, and the flood stops at the item's crisp edge (a grey stone or a steel blade is
    as grey as a shadow, but not as soft)."""
    img = img.convert("RGBA")
    if max(img.size) > KEY_SIZE:
        img = img.resize((round(img.width * KEY_SIZE / max(img.size)), round(img.height * KEY_SIZE / max(img.size))),
                         Image.Resampling.BOX)
    if has_transparency(img):
        return img
    rgb = np.asarray(img.convert("RGB"), dtype=np.float64)
    hgt, wid = rgb.shape[:2]
    band = max(4, round(min(hgt, wid) * BORDER))
    ring = np.zeros((hgt, wid), bool)
    ring[:band], ring[-band:], ring[:, :band], ring[:, -band:] = True, True, True, True
    model = _surface(rgb, ring, 2)
    distance = np.linalg.norm(rgb - model, axis=2)
    rough = _border_connected(distance < min(40.0, max(12.0, 3 * float(np.percentile(distance[ring], 90)))))
    model = _surface(rgb, rough & (distance < 30), 4)               # again, from all of the backdrop: its light, not a guess
    distance = np.linalg.norm(rgb - model, axis=2)
    scatter = float(np.percentile(distance[ring], 90))
    if scatter > BACKDROP_FIT:
        return None
    tolerance = min(BACKDROP_TOLERANCE[1], max(BACKDROP_TOLERANCE[0], 4 * scatter))
    near = distance < tolerance
    ratio = rgb / np.maximum(model, 1.0)
    shadow = ((ratio.mean(2) > SHADOW_DARKNESS[0]) & (ratio.mean(2) < SHADOW_DARKNESS[1])
              & (ratio.max(2) - ratio.min(2) < SHADOW_TINT) & (_steepness(rgb.mean(2)) < SHADOW_STEEPNESS))
    backdrop = _border_connected(near | shadow)
    if backdrop.mean() > 0.995:
        return None                                                  # nothing in the picture but backdrop
    # holes the border cannot reach (inside a bow's string, between a guard and a grip): only pixels very close to it
    backdrop |= _enclosed_regions(near & (distance < tolerance / 2) & ~backdrop, min_area=max(24, int(hgt * wid * 0.0002)))
    backdrop = _dilate(backdrop, 1)                                  # the 1px where the item and the backdrop blend
    item = ~backdrop
    item = _enclosed_regions(item, max(16, int(item.sum() * SPECK)))  # flecks of floor shadow apart from the item
    out = np.asarray(img).copy()
    out[..., 3] = np.where(item, 255, 0).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def _wide_on_top(mask):
    """Whether an upright figure's wide end (a sword's guard, an axe's head, a staff's knob) is at the top: where its
    widest row is, leaving out END_TRIM of its length at each end (a contact shadow under a blade's tip is wide too)."""
    rows = np.flatnonzero(mask.any(1))
    widths = mask[rows].sum(1)
    trim = int(len(rows) * END_TRIM)
    inner = widths[trim:len(widths) - trim] if len(widths) > 2 * trim + 1 else widths
    return int(np.argmax(inner)) + trim < len(rows) / 2


def icon_angle(img, kind=None, upright=True):
    """Degrees (counter-clockwise) to turn an item's cut-out for its icon: 0 unless it is a long thing drawn upright, which
    goes to the diagonal with a blade's point (or anything else's wider end) at the top right."""
    mask = solid(img)
    box = Image.fromarray(mask).getbbox()
    if not upright or box is None or (box[3] - box[1]) < LONG * (box[2] - box[0]):
        return 0
    wide_on_top = _wide_on_top(mask)
    point_up = kind in BLADES
    # the end that goes to the top right: rotating -45 takes the top end there, 135 the bottom end
    return -45 if wide_on_top != point_up else 135


def turn(img, angle):
    """The cut-out turned `angle` degrees counter-clockwise, premultiplied so its edge takes no backdrop colour."""
    if not angle:
        return img
    return img.convert("RGBa").rotate(angle, Image.Resampling.BICUBIC, expand=True).convert("RGBA")


def solid_from(img, cover=ICON_COVER):
    """The picture with hard alpha: opaque wherever the item covers at least `cover` of the pixel. Half, the palette lock's
    rule, rubs out a blade or a bowstring shrunk to a pixel's width; a quarter keeps it."""
    out = np.asarray(img.convert("RGBA")).copy()
    out[..., 3] = np.where(out[..., 3] >= round(255 * cover), 255, 0).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def icon_box(img, size, margin=1):
    """The box (x0, y0, x1, y1) of `img` that, shrunk to `size` (width, height), centres the item in it with `margin`
    pixels clear on every side, kept in proportion. None when the picture is empty."""
    box = Image.fromarray(solid(img)).getbbox()
    if box is None:
        return None
    w, h = size
    fw, fh = box[2] - box[0], box[3] - box[1]
    scale = min((w - 2 * margin) / fw, (h - 2 * margin) / fh)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    half_w, half_h = w / 2 / scale, h / 2 / scale
    return (cx - half_w, cy - half_h, cx + half_w, cy + half_h)


def figure_share_cut(img, box):
    """The share of a picture's opaque pixels outside `box` (for a bust: how much of the shoulders the frame leaves out
    is expected; for an icon it should be 0)."""
    mask = solid(img)
    total = int(mask.sum())
    if not total:
        return 0.0
    x0, y0, x1, y1 = (max(0, int(math.floor(v))) for v in box)
    return 1 - int(mask[y0:y1, x0:x1].sum()) / total
