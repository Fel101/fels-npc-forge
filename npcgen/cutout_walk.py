"""The cut-out walk: a smooth side-view walk made from ONE drawing of the character in mid-step.

Why: a walk drawn by an edit model frame by frame keeps the legs apart in the passing poses, or changes the character between
frames (measured on five characters with three edit models, see docs/animation.md). Here the walk's contact drawing (the
near leg forward, the far leg back, the near arm back: pose.POSES["contact_a"]) is cut into pieces at its joints and the
pieces are moved by maths, like a paper puppet: the knees by two-bone geometry, each foot rolling heel to toe, the hip
height from the standing leg, the arms swinging. The far leg is a darkened copy of the near one. Every distance is a share
of the character's own leg length, so a chibi and a tall elf both work.

Where the parts come from:
- the joints from SDPose (posekeys), found in the drawing and checked against the puppet the drawing was asked for;
- the pieces from SAM 3.1 (hairmask's graph with other words) where it finds them, else from the joints alone.

Everything here except `detect` at the end is pure: numpy and Pillow, no ComfyUI, so a gait can be changed and the walk
redrawn without the GPU (save_rig / load_rig keep what a redraw needs).

A drawing it cannot cut well is refused with the reason in plain words (a coat or a dress hides the legs, the drawing is
not a side view, SDPose was unsure of a joint), and the AI walk stays the answer for that character.
"""
import io
import json
import math

import numpy as np
from PIL import Image, ImageFilter

from . import media, pose

CANVAS, BASELINE, FIGURE_H = 512, 480, 440      # anim.CANVAS, anim.BASELINE, anim.FIGURE_H: the aligned frame it starts from
STANCE = 0.61                                    # share of the loop a foot is on the ground
FRAME_COUNTS = (12, 16, 24, 32)

# step: the length of one step as a share of the leg (hip to ankle); loop: seconds per two steps; flex: the standing knee's
# bend in degrees at heel strike -> mid-stance; rise: how far the hip may rise, as a share of the figure's height; arm: the
# swing; lean: degrees forward. "old" keeps the knees bent (crouch) with a small bob instead.
GAITS = {
    "normal": dict(step=0.81, loop=1.07, mode="reach", flex=(4, 16), rise=0.025, arm=1.6, lean=0.0),
    "old": dict(step=0.58, loop=1.20, mode="fixed", crouch=40, bob=0.0086, arm=1.0, lean=3.0),
    "brisk": dict(step=0.95, loop=0.90, mode="reach", flex=(4, 12), rise=0.030, arm=2.0, lean=2.0),
}

# SDPose's points in its own order (OpenPose's 18 body points, then the six foot points), as rig_keypoints reads them
BODY_POINTS = ["nose", "neck", "r_shoulder", "r_elbow", "r_wrist", "l_shoulder", "l_elbow", "l_wrist", "r_hip", "r_knee",
               "r_ankle", "l_hip", "l_knee", "l_ankle", "r_eye", "l_eye", "r_ear", "l_ear"]
FOOT_POINTS = ["l_big_toe", "l_small_toe", "l_heel", "r_big_toe", "r_small_toe", "r_heel"]
SAM_WORDS = ("leg", "boot", "trousers", "sleeve", "forearm", "hand", "arm")   # "arm" alone finds only the far forearm

# the checks (from five characters drawn by three edit models, 2026-12-03)
MIN_SCORE = 0.5            # SDPose's confidence in each joint the rig needs: refusals scored 0.37-0.47, passes 0.54 and up
THIGH_SHIN = (0.6, 1.6)    # the ratio of the thigh to the shin: real drawings 0.85-1.2
MIN_STEP = 0.15            # ankles apart, as a share of the leg: real steps 0.28-1.05, a standing drawing 0.03
MAX_PUPPET_OFFSET = 0.15   # the leg joints from the puppet's, as a share of the figure's height: side views up to 0.12,
                           # a drawing facing the camera 0.18-0.22
MAX_OUTSIDE = 0.20         # the share of the figure from the hips to mid-shin outside the legs: trousers in a side view up
                           # to 0.08 (0.15 facing the camera), a skirt 0.38, gowns 0.23 and 0.39. The same limit from the
                           # knees to the feet (the feet counted as legs): trousers up to 0.09, gowns 0.31-0.64
MAX_GAP_PX = 50            # see-through pixels inside the figure above the legs that are worth a flag
MAX_SLIDE_PX = 2.0         # a planted foot moving more than this is a fault in the rig, not the drawing
MAX_LOOSE_PX = 50          # pixels of a frame apart from the figure, beyond the drawing's own, that are worth a flag
#                            (clean walks measured 0-3 px; SenseNova's Imani, with her wristband left behind, 310-1,040)
APART_PX = 100             # a frame with see-through gaps or loose pieces over this has come apart; a walk with this
MAX_APART_SHARE = 0.25     # share of its frames come apart is refused. Good walks measured up to 122 px, in 1 frame of 24;
#                            a short ragged skirt cut into pieces 134 to 3,915 px, in 20 of 24 frames (9 of 12, 28 of 32)
WHOLE_PIECE_PX = 1000      # one frame this far apart has lost a whole piece, and is refused alone: the same skirt drawn
#                            again kept together in 20 frames, but its far leg came off whole in one (3,705 px)

YY, XX = np.mgrid[0:CANVAS, 0:CANVAS].astype(np.float32)


class CutoutError(ValueError):
    """The drawing could not be cut into pieces. The message is safe to show."""


# ---- small geometry -------------------------------------------------------------------------------------------------------
def _seg_dist(a, b):
    """Distance of every canvas pixel from the segment a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = np.clip(((XX - a[0]) * dx + (YY - a[1]) * dy) / max(dx * dx + dy * dy, 1e-6), 0, 1)
    return np.hypot(XX - (a[0] + t * dx), YY - (a[1] + t * dy))


def _toward(a, b, share):
    """The point `share` of the way from a to b."""
    return (a[0] + share * (b[0] - a[0]), a[1] + share * (b[1] - a[1]))


def _rotate(p, angle):
    c, s = math.cos(angle), math.sin(angle)
    return (c * p[0] - s * p[1], s * p[0] + c * p[1])


def _dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _ease(t):
    return t * t * (3 - 2 * t)


def _grow(mask, px):
    return np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(2 * px + 1))) > 127


def _shrink(mask, px):
    return np.asarray(Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.MinFilter(2 * px + 1))) > 127


def enclosed(solid):
    """The transparent pixels the outside cannot reach (4-connected): see-through gaps inside the figure."""
    clear = ~solid
    reach = np.zeros_like(clear)
    reach[0, :], reach[-1, :], reach[:, 0], reach[:, -1] = clear[0, :], clear[-1, :], clear[:, 0], clear[:, -1]
    while True:
        nxt = reach.copy()
        nxt[1:] |= reach[:-1]
        nxt[:-1] |= reach[1:]
        nxt[:, 1:] |= reach[:, :-1]
        nxt[:, :-1] |= reach[:, 1:]
        nxt &= clear
        if (nxt == reach).all():
            return clear & ~reach
        reach = nxt


def _box(a, r):
    """Box sum of radius r over the first two axes, edges clipped."""
    c = np.cumsum(np.cumsum(np.pad(a, [(r + 1, r), (r + 1, r)] + [(0, 0)] * (a.ndim - 2)), 0), 1)
    return c[2 * r + 1:, 2 * r + 1:] - c[:-2 * r - 1, 2 * r + 1:] - c[2 * r + 1:, :-2 * r - 1] + c[:-2 * r - 1, :-2 * r - 1]


def _pieces(mask):
    """The mask's 4-connected pieces: (labels, 1 for the first piece and so on, 0 outside the mask; the size of each)."""
    lab = np.zeros(mask.shape, np.int32)
    sizes = []
    for y, x in zip(*np.where(mask)):
        if lab[y, x]:
            continue
        sizes.append(0)
        n = len(sizes)
        stack = [(y, x)]
        lab[y, x] = n
        while stack:
            cy, cx = stack.pop()
            sizes[-1] += 1
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not lab[ny, nx]:
                    lab[ny, nx] = n
                    stack.append((ny, nx))
    return lab, sizes


def _largest(mask, smallest=60):
    """The mask without the small pieces cut off from it (the leftover edge of a hand, say)."""
    lab, sizes = _pieces(mask)
    return np.isin(lab, [i + 1 for i, n in enumerate(sizes) if n >= smallest])


def loose_px(solid):
    """The pixels of a figure not joined to its largest piece: a piece of the drawing left hanging in the air."""
    _, sizes = _pieces(solid)
    return sum(sizes) - max(sizes) if sizes else 0


def _loose_to_arms(body, near_arm, far_arm, near_lower, far_lower):
    """A piece of the body that the arms cut off from the rest, lying along a forearm or hand, goes with that arm. SAM 3.1
    may find a sleeve and a hand but not the wristband between them (SenseNova's Imani): left with the body, the wristband
    hung in the air where the arm had been, and the hand came apart from the forearm. `near_lower` and `far_lower` are each
    arm's forearm and hand zone: a piece elsewhere (a head the shoulder touches) stays with the body."""
    lab, sizes = _pieces(body)
    if len(sizes) < 2:
        return body, near_arm, far_arm
    trunk = int(np.argmax(sizes)) + 1
    body, near_arm, far_arm = body.copy(), near_arm.copy(), far_arm.copy()
    for n in range(1, len(sizes) + 1):
        if n == trunk:
            continue
        piece = lab == n
        for arm, zone in ((near_arm, near_lower), (far_arm, far_lower)):
            if (piece & _grow(arm, 2)).any() and (piece & zone).sum() * 2 >= sizes[n - 1]:
                arm |= piece
                body &= ~piece
                break
    return body, near_arm, far_arm


def _strays_to_body(body, arm, share=0.05):
    """Small pieces of an arm apart from the rest of it go back to the body, after _loose_to_arms has joined a hand to its
    forearm. SAM's forearm on SenseNova's Orin took a strip of shadow beside his bag, 4 px from the arm (59 px, 2% of the
    arm): it swung with the arm and hung in the air behind the elbow in 10 of 24 frames. A hand cut off at a wristband is far bigger."""
    lab, sizes = _pieces(arm)
    if len(sizes) < 2:
        return body, arm
    strays = np.isin(lab, [n + 1 for n, size in enumerate(sizes) if size < share * max(sizes)])
    return body | strays, arm & ~strays


def _figure_box(solid):
    ys, xs = np.where(solid)
    if not len(ys):
        raise CutoutError("the drawing is empty")
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


# ---- joints ---------------------------------------------------------------------------------------------------------------
def pose_picture(frame, size=(768, 1024), scale=2.0, background=(236, 236, 236)):
    """The aligned frame as SDPose reads it best: twice the size, on a flat light background, in its 3:4 shape. Returns the
    picture and the (x offset, y offset, scale) that joints_from_sdpose needs to bring the points back to the frame."""
    w, h = size
    ox, oy = (w - CANVAS * scale) / 2, (h - CANVAS * scale) / 2 + 20 * scale / 2
    pic = Image.new("RGBA", size, background + (255,))
    pic.alpha_composite(frame.convert("RGBA").resize((int(CANVAS * scale),) * 2, Image.Resampling.LANCZOS), (int(ox), int(oy)))
    return pic.convert("RGB"), (int(ox), int(oy), scale)


def joints_from_sdpose(person, transform):
    """SDPose's person ({"pose_keypoints_2d": [[u, v, score], ...], "foot_keypoints_2d": ...}) as ({name: (x, y)},
    {name: score}) in the aligned frame."""
    ox, oy, scale = transform
    joints, scores = {}, {}
    for names, part in ((BODY_POINTS, "pose_keypoints_2d"), (FOOT_POINTS, "foot_keypoints_2d")):
        for name, point in zip(names, person.get(part) or []):
            u, v, s = point[:3]
            joints[name] = ((u - ox) / scale, (v - oy) / scale)
            scores[name] = float(s)
    missing = [n for n in BODY_POINTS[:14] + FOOT_POINTS if n not in joints]
    if missing:
        raise CutoutError("SDPose returned no " + ", ".join(missing))
    return joints, scores


def near_far(joints):
    """Which side is near the camera: ((near leg, far leg), (near arm, far arm)) as "r"/"l". Facing right in the contact
    pose the near leg is the forward one and the near arm the one swung back. SDPose's left and right swap in profiles, so
    position decides, not the label."""
    legs = ("r", "l") if joints["r_ankle"][0] >= joints["l_ankle"][0] else ("l", "r")
    arms = ("r", "l") if joints["r_wrist"][0] <= joints["l_wrist"][0] else ("l", "r")
    return legs, arms


def puppet_joints(box, pose_name="contact_a"):
    """The puppet's hip, near knee and near ankle for the pose the drawing was asked for, placed on the drawn figure (same
    height, feet on the same floor). x is relative to the hip (only the hip's x is known from the drawing)."""
    sk = pose.skeleton(pose.POSES[pose_name])
    top = sk["head"][1] + pose.BODY["head_r"]
    k = (box[3] - box[1]) / top

    def page(p):
        u, v, _ = pose._project(p, "side", 0)
        return u * k, box[3] + v * k
    return {"hip": page(sk["hip"]), "knee": page(sk["right"]["knee"]), "ankle": page(sk["right"]["ankle"])}


def check_joints(joints, scores, frame):
    """Reasons to refuse the drawing from its joints (an empty list passes), and the numbers behind them."""
    reasons, nums = [], {}
    (nl, fl), (na, _) = near_far(joints)
    need = [f"{nl}_hip", f"{nl}_knee", f"{nl}_ankle", f"{na}_shoulder", f"{na}_elbow", f"{na}_wrist", f"{fl}_knee",
            f"{fl}_ankle"]
    nums["lowest_score"] = round(min(scores.get(k, 0.0) for k in need), 3)
    low = [k for k in need if scores.get(k, 0.0) < MIN_SCORE]
    if low:
        reasons.append("SDPose was unsure where these joints are: " + ", ".join(low))
    hip, knee, ankle = joints[f"{nl}_hip"], joints[f"{nl}_knee"], joints[f"{nl}_ankle"]
    if not hip[1] < knee[1] < ankle[1]:
        reasons.append("the near leg's hip, knee and ankle are not in order from top to bottom")
    thigh, shin = _dist(hip, knee), _dist(knee, ankle)
    nums["thigh_over_shin"] = round(thigh / max(shin, 1e-6), 2)
    if not THIGH_SHIN[0] <= nums["thigh_over_shin"] <= THIGH_SHIN[1]:
        reasons.append(f"the thigh and the shin are not the lengths of a leg (thigh / shin = {nums['thigh_over_shin']})")
    nums["ankles_apart"] = round((ankle[0] - joints[f"{fl}_ankle"][0]) / max(thigh + shin, 1e-6), 2)
    if nums["ankles_apart"] < MIN_STEP:
        reasons.append("the drawing is not a step with the near foot forward")
    box = _figure_box(np.asarray(frame.convert("RGBA"))[..., 3] > 128)
    pj = puppet_joints(box)
    dx = hip[0] - pj["hip"][0]
    off = max(math.hypot(joints[f"{nl}_{k}"][0] - (pj[k][0] + dx), joints[f"{nl}_{k}"][1] - pj[k][1])
              for k in ("hip", "knee", "ankle"))
    nums["puppet_offset"] = round(off / (box[3] - box[1]), 3)
    if nums["puppet_offset"] > MAX_PUPPET_OFFSET:
        reasons.append(f"the drawing is not the side-view step that was asked for (its leg joints are "
                       f"{nums['puppet_offset']:.0%} of the figure's height away from the guide's)")
    return reasons, nums


# ---- the pieces -----------------------------------------------------------------------------------------------------------
def _pick(objects, region, share=0.5):
    """The union of SAM's objects that lie mostly inside `region`."""
    out = np.zeros((CANVAS, CANVAS), bool)
    for m in objects:
        n = m.sum()
        if n and (m & region).sum() / n >= share:
            out |= m
    return out


def _hidden_under(arm, body, side):
    """The part of the body an arm covers, to be filled before the arm moves. Where the body shows on both sides of the arm
    in a row it is all of the arm; at the body's edge ("back" or "front") the hidden edge runs straight between the rows
    above and below the arm where the edge is seen, and never takes more than half the arm's width in a row."""
    hid = np.zeros_like(arm)
    edge = {}
    for y in range(CANVAS):
        xs = np.where(body[y])[0]
        if len(xs):
            edge[y] = (xs.min(), xs.max())
            ax = np.where(arm[y])[0]
            if len(ax):
                hid[y, ax[(ax > xs.min()) & (ax < xs.max())]] = True
    k, step = (0, -1) if side == "back" else (1, 1)
    touching = [y for y in edge if 0 <= edge[y][k] + step < CANVAS and arm[y, edge[y][k] + step]]
    seen = sorted(set(edge) - set(touching))
    for y in touching:
        above = [r for r in seen if r < y]
        below = [r for r in seen if r > y]
        if above and below:
            a, b = above[-1], below[0]
            e = edge[a][k] + (edge[b][k] - edge[a][k]) * (y - a) / (b - a)
        elif above or below:
            e = edge[above[-1] if above else below[0]][k]
        else:
            continue
        ax = np.where(arm[y])[0]
        limit = 0.5 * len(ax)
        e = max(e, edge[y][k] - limit) if side == "back" else min(e, edge[y][k] + limit)
        hid[y, ax[ax >= e] if side == "back" else ax[ax <= e]] = True
    return _grow(_shrink(hid, 1), 1) & arm


def _fill_rows(arr, body, hidden):
    """Paint what an arm hid with the body's colour beside it in the same row (the cloth carries on under the arm), smoothed
    over 9 rows, with a dark line where the filled edge meets the outside, like the drawing's outline."""
    out = arr.copy()
    rgb = arr[..., :3].astype(np.float64)
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]    # not `@`: see anim._apply
    colour = np.full(rgb.shape, np.nan)
    rows = np.where(hidden.any(1))[0]
    for y in rows:
        xs = np.where(hidden[y])[0]
        bx = np.where(body[y] & (luma[y] > 45))[0]              # not the dark outline
        if len(bx):
            near = bx[np.argsort(np.minimum(np.abs(bx - xs.min()), np.abs(bx - xs.max())))[:8]]
            colour[y, xs] = rgb[y, near].mean(0)
    for y in rows:
        block = colour[max(0, y - 4):y + 5]
        seen = np.isfinite(block).all(2)
        n = seen.sum(0)
        mean = np.where(n[:, None] > 0, np.nansum(block, axis=0) / np.maximum(n, 1)[:, None], np.nan)
        idx = np.where(hidden[y] & (n > 0))[0]
        out[y, idx, :3] = np.clip(mean[idx], 0, 255).astype(np.uint8)
    edge = hidden & ~_shrink(hidden | body, 1)
    out[edge, :3] = (out[edge, :3] * 0.45).astype(np.uint8)
    return out


def _components(mask):
    """Each 4-connected piece of `mask`, as (ys, xs) arrays."""
    seen = np.zeros(mask.shape, bool)
    out = []
    for y, x in zip(*np.where(mask)):
        if seen[y, x]:
            continue
        seen[y, x] = True
        stack, ys, xs = [(y, x)], [], []
        while stack:
            cy, cx = stack.pop()
            ys.append(cy)
            xs.append(cx)
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        out.append((np.array(ys), np.array(xs)))
    return out


def drop_floor_shadow(frame, key="magenta"):
    """The frame without the shadow a model draws under the feet though asked for none. Keying leaves its dark core, which is
    too dark for the backdrop's colour test: thin flat strokes of the backdrop's colour at the soles (on SenseNova's Orin, dark
    magenta under both boots, 7 and 9 px high). Left in, the feet would carry them as dark sticks. `key` is the backdrop the
    drawing was made on (prompts.pick_key), whose colour a character is not described as wearing. Only a stroke that lies
    wholly in the bottom 5% of the figure goes: a dark red shoe reaches higher and stays. Scraps apart from the figure, under
    1% of its size, go too: the slanted ends of such a shadow beside the boots and a speck by a hand (SenseNova's Orin, 61 to
    84 px each), which the piece they lie in would carry through the walk. Returns (frame, pixels removed)."""
    arr = np.asarray(frame.convert("RGBA")).copy()
    rgb = arr[..., :3].astype(np.int32)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    tint = {"magenta": np.minimum(r, b) > 3 * g + 8, "green": g > 3 * np.maximum(r, b) + 8,
            "blue": b > 3 * np.maximum(r, g) + 8}.get(key)
    rows = np.where((arr[..., 3] > 8).any(1))[0]
    if tint is None or not len(rows):
        return frame.convert("RGBA"), 0
    top = rows.max() - 0.05 * FIGURE_H                       # the soles and the floor just under them
    band = YY > top
    drop = np.zeros(tint.shape, bool)
    for ys, xs in _components(tint & band & (arr[..., 3] > 8)):
        tall, wide = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
        if ys.min() > top + 1 and len(ys) >= 8 and tall <= 0.025 * FIGURE_H and wide >= 2 * tall:   # flat, along the floor
            drop[ys, xs] = True
    drop = _grow(drop, 1) & (tint | (arr[..., 3] <= 128))  # with its soft edge
    arr[drop, 3] = 0
    for ys, xs in _components(band & (arr[..., 3] > 8)):
        if ys.min() > top + 1 and len(ys) < 12:              # and the specks it leaves, which a foot would carry too
            drop[ys, xs] = True
            arr[ys, xs, 3] = 0
    lab, sizes = _pieces(arr[..., 3] > 128)
    if len(sizes) > 1:
        scraps = np.isin(lab, [n + 1 for n, size in enumerate(sizes) if size < 0.01 * max(sizes)])
        scraps = _grow(scraps, 1) & (scraps | (arr[..., 3] <= 128))       # with its soft edge
        drop |= scraps
        arr[scraps, 3] = 0
    return Image.fromarray(arr, "RGBA"), int(drop.sum())


def build_rig(frame, joints, scores=None, sam=None):
    """Cut the contact drawing into pieces. `sam` is {word: [bool masks]} from SAM 3.1 (detect), or None to cut by the joints
    alone. Returns the rig: its geometry (JSON-ready), its masks and its layers, ready for render()."""
    frame = frame.convert("RGBA")
    sam = sam or {}
    arr = np.asarray(frame).copy()
    alpha = arr[..., 3] > 128
    faint = np.where((arr[..., 3] > 8).any(1))[0]               # anim.align puts the faint edge of a keyed drawing on the baseline
    fringe = min(4, max(0, int(faint.max()) - int(np.where(alpha.any(1))[0].max()))) if len(faint) and alpha.any() else 0
    (nl, fl), (na, fa) = near_far(joints)

    def J(side, name):
        return tuple(float(v) for v in joints[f"{side}_{name}"])
    hip, knee, ankle = J(nl, "hip"), J(nl, "knee"), J(nl, "ankle")
    heel_k, toe_k = J(nl, "heel"), J(nl, "big_toe")
    f_hip, f_knee, f_ankle = J(fl, "hip"), J(fl, "knee"), J(fl, "ankle")
    f_heel, f_toe = J(fl, "heel"), J(fl, "big_toe")
    shoulder, elbow, wrist = J(na, "shoulder"), J(na, "elbow"), J(na, "wrist")
    f_elbow, f_wrist = J(fa, "elbow"), J(fa, "wrist")
    thigh, shin, upper = _dist(hip, knee), _dist(knee, ankle), _dist(shoulder, elbow)
    if min(thigh, shin, upper) < 5:
        raise CutoutError("the joints are too close together to be a leg and an arm")

    # the near leg: SAM's "leg" and "boot" along the near leg's bones; without them the pixels nearer its bones than the far one's
    d_thigh, d_shin = _seg_dist(hip, knee), _seg_dist(knee, ankle)
    d_foot = np.minimum(_seg_dist(ankle, toe_k), _seg_dist(ankle, heel_k))
    near_bones = np.minimum(np.minimum(d_thigh, d_shin), d_foot)
    far_bones = np.minimum(_seg_dist(f_hip, f_knee), _seg_dist(f_knee, f_ankle))
    leg_zone = near_bones < 0.30 * thigh
    leg = _pick(sam.get("leg", []), leg_zone) | _pick(sam.get("boot", []), leg_zone)
    if not all(leg[min(CANVAS - 1, max(0, round(p[1]) + dy)), min(CANVAS - 1, max(0, round(p[0]) + dx))]
               for p in (knee, ankle) for dx in (-2, 0, 2) for dy in (-2, 0, 2)):
        # SAM found none of it or part of it (on SenseNova's Orin "leg" was only the boot): the joints cut the rest
        leg |= (near_bones < far_bones) & (YY > hip[1])
    leg &= alpha & leg_zone
    up = ((knee[0] - ankle[0]) / shin, (knee[1] - ankle[1]) / shin)
    above_ankle = (XX - ankle[0]) * up[0] + (YY - ankle[1]) * up[1]
    foot = leg & (d_foot <= np.minimum(d_thigh, d_shin)) & (above_ankle < 0.14 * shin)    # the boot's shaft goes with the shin
    thigh_m = leg & (d_thigh < d_shin) & ~foot
    shin_m = leg & ~thigh_m & ~foot
    trousers = np.zeros_like(alpha)
    for m in sam.get("trousers", []):
        trousers |= m
    if not trousers.any():
        trousers = (leg_zone | (far_bones < 0.30 * thigh)) & (YY > hip[1])
    trousers &= alpha
    # the thigh reaches up past the hip under the body, so a thigh swung back never opens a gap at the seat
    thigh_m |= (trousers | leg) & (np.hypot(XX - hip[0], YY - hip[1]) < 0.38 * thigh)
    if foot.sum() < 20 or shin_m.sum() < 20 or thigh_m.sum() < 20:
        raise CutoutError("the near leg could not be cut into thigh, shin and foot")

    # the arms: SAM's sleeve, forearm, hand and arm along each arm's bones; without them a band along the bones
    def hand_end(e, w):
        return (w[0] + 0.45 * (w[0] - e[0]), w[1] + 0.45 * (w[1] - e[1]))
    near_bone = np.minimum(np.minimum(_seg_dist(shoulder, elbow), _seg_dist(elbow, wrist)), _seg_dist(wrist, hand_end(elbow, wrist)))
    far_bone = np.minimum(_seg_dist(f_elbow, f_wrist), _seg_dist(f_wrist, hand_end(f_elbow, f_wrist)))
    words = [m for w in ("sleeve", "forearm", "hand", "arm") for m in sam.get(w, [])]
    near_arm = _pick(words, near_bone < 0.32 * upper)
    far_arm = _pick(words, far_bone < 0.32 * upper)
    tip = (wrist[0] + 0.25 * (wrist[0] - elbow[0]), wrist[1] + 0.25 * (wrist[1] - elbow[1]))
    if near_arm.any() and not near_arm[min(CANVAS - 1, max(0, round(tip[1]))), min(CANVAS - 1, max(0, round(tip[0])))]:
        # SAM gives one object a word, and its "hand" may be the far hand (on SenseNova's Orin it was): the near hand it missed
        # is cut along the joints, or it would stay on the body while the arm swings away from it
        near_arm |= (_seg_dist(wrist, hand_end(elbow, wrist)) < 0.28 * upper) & ~trousers & ~leg & ~far_arm
    near_arm = _grow(near_arm, 2) if near_arm.any() else near_bone < 0.2 * upper
    far_arm = _grow(far_arm, 2) if far_arm.any() else far_bone < 0.2 * upper
    near_arm = _largest(near_arm & (arr[..., 3] > 0), 30)       # without the faint specks the cut leaves beside a hand
    far_arm = _largest(far_arm & (arr[..., 3] > 0) & ~near_arm, 30)
    if near_arm.sum() < 20:
        raise CutoutError("the near arm could not be cut out")
    # the arm turns about the middle of its own top end, not SDPose's shoulder point at the top of the shoulder
    axis = ((elbow[0] - shoulder[0]) / upper, (elbow[1] - shoulder[1]) / upper)
    depth = (XX - shoulder[0]) * axis[0] + (YY - shoulder[1]) * axis[1]
    top_end = near_arm & (depth < depth[near_arm].min() + 0.22 * upper)
    pivot = (float(XX[top_end].mean()), float(YY[top_end].mean()))

    # the body: everything above the legs that is not an arm
    lower = ((leg | trousers) & (YY > hip[1] + 0.12 * thigh)) | (YY > min(knee[1], f_knee[1]) - 10)
    body = _largest(alpha & ~lower & ~near_arm & ~far_arm)
    near_lower = np.minimum(_seg_dist(elbow, wrist), _seg_dist(wrist, hand_end(elbow, wrist))) < 0.32 * upper
    body, near_arm, far_arm = _loose_to_arms(body, near_arm, far_arm, near_lower, far_bone < 0.32 * upper)
    body, near_arm = _strays_to_body(body, near_arm)
    body, far_arm = _strays_to_body(body, far_arm)
    hidden = _hidden_under(near_arm, body, "back") | _hidden_under(far_arm, body, "front")
    # the far forearm turns about the elbow, its upper arm hidden behind the body. A far-arm piece that starts below the elbow
    # (only the hand, the sleeve left on the body: SenseNova's Imani) turns about the middle of its own top end instead, or the
    # hand swings away from the cuff. A whole far arm, swung forward clear of the body from the shoulder (SenseNova's Lorraine),
    # turns about its top end at the shoulder with the near arm's swing, or its top swings away from the shoulder. Whole means it
    # reaches the top of the upper arm, its first 30%: SDPose's shoulder is a point at the top of the shoulder, which an arm drawn
    # a little lower missed (Lorraine, step 9's drift re-check: 0.36 of the upper arm from it, the limit then 0.35)
    far_pivot, far_whole = f_elbow, False
    forearm = _dist(f_elbow, f_wrist)
    f_shoulder = tuple(float(v) for v in joints.get(f"{fa}_shoulder", f_elbow))
    f_upper = _dist(f_shoulder, f_elbow)
    if far_arm.any() and forearm > 1:
        f_axis = ((f_wrist[0] - f_elbow[0]) / forearm, (f_wrist[1] - f_elbow[1]) / forearm)
        f_depth = (XX - f_elbow[0]) * f_axis[0] + (YY - f_elbow[1]) * f_axis[1]
        start = float(f_depth[far_arm].min())
        if start > 0.25 * forearm:
            top = far_arm & (f_depth < start + 0.15 * forearm)
            far_pivot = (float(XX[top].mean()), float(YY[top].mean()))
        elif f_upper > 5 and (far_arm & (_seg_dist(f_shoulder, _toward(f_shoulder, f_elbow, 0.3)) < 0.35 * f_upper)).any():
            u_axis = ((f_elbow[0] - f_shoulder[0]) / f_upper, (f_elbow[1] - f_shoulder[1]) / f_upper)
            u_depth = (XX - f_shoulder[0]) * u_axis[0] + (YY - f_shoulder[1]) * u_axis[1]
            top = far_arm & (u_depth < float(u_depth[far_arm].min()) + 0.22 * f_upper)
            far_pivot, far_whole = (float(XX[top].mean()), float(YY[top].mean())), True

    # the sole, levelled: the angle that turns the drawn boot flat, then the flat part's back and front ends
    pitch = -math.atan2(toe_k[1] - heel_k[1], toe_k[0] - heel_k[0])
    ys, xs = np.where(foot)
    # SDPose's heel and toe points are not the sole: level on them, a boot's heel block hangs lower than its toe (7 px on
    # SenseNova's Orin), so the foot is turned on further, up to 20 degrees, until the most of its sole rests on the floor
    px, py = xs - ankle[0], ys - ankle[1]
    best = (-1e9, 0.0)
    for deg in np.arange(-20, 20.5, 0.5):
        c, s = math.cos(pitch + math.radians(deg)), math.sin(pitch + math.radians(deg))
        rx, ry = c * px - s * py, s * px + c * py
        on = rx[ry >= ry.max() - 2]
        best = max(best, (float(on.max() - on.min()) - 0.2 * abs(deg), float(deg)))     # 0.2 px a degree: no turn on a tie
    pitch += math.radians(best[1])
    rel = np.array([_rotate((x - ankle[0], y - ankle[1]), pitch) for x, y in zip(xs, ys)])
    sole = []
    bins = np.linspace(rel[:, 0].min(), rel[:, 0].max(), 17)
    for a, b in zip(bins[:-1], bins[1:]):
        sel = rel[(rel[:, 0] >= a) & (rel[:, 0] <= b)]
        if len(sel):
            k = sel[:, 1].argmax()
            sole.append((float(sel[k, 0]), float(sel[k, 1])))
    floor_y = max(p[1] for p in sole)
    flat = [p for p in sole if p[1] >= floor_y - 3]
    heel, toe = min(flat), max(flat)

    geometry = dict(version=1, sides=[nl, fl, na, fa], hip=hip, knee=knee, ankle=ankle, far_hip=f_hip, far_knee=f_knee,
                    far_ankle=f_ankle, thigh=thigh, shin=shin, upper=upper, shoulder=pivot, sdpose_shoulder=shoulder,
                    elbow=elbow, wrist=wrist, far_elbow=f_elbow, far_wrist=f_wrist, far_pivot=far_pivot,
                    far_whole=far_whole, pitch=pitch, sole=sole, heel=heel,
                    toe=toe, scores={k: round(float(v), 3) for k, v in (scores or {}).items()}, fringe=fringe,
                    feet={"near": [heel_k, toe_k], "far": [f_heel, f_toe]},
                    # holes the drawing itself has above the legs (between a quiver's arrows, say): not gaps the pieces opened
                    holes_px=int((enclosed(alpha) & (YY < hip[1] + 0.25 * thigh)).sum()),
                    # and the pieces it already has apart from the figure: not pieces the walk left behind
                    loose_px=loose_px(alpha))
    masks = dict(leg=leg, thigh=thigh_m, shin=shin_m, foot=foot, near_arm=near_arm, far_arm=far_arm, body=body, hidden=hidden)
    return _with_layers(frame, geometry, masks)


def _with_layers(frame, geometry, masks):
    """The rig with the picture of each piece. Layers are premultiplied ("RGBa") so turning them leaves no dark fringe."""
    arr = np.asarray(frame.convert("RGBA")).copy()
    alpha = arr[..., 3] > 128

    def layer(mask, dim=1.0, grow_px=2):
        m = _grow(mask, grow_px) & alpha if grow_px else mask
        a = arr.copy()
        if dim != 1.0:
            a[..., :3] = (a[..., :3] * dim).astype(np.uint8)
        a[..., 3] = np.where(m, a[..., 3], 0)
        return Image.fromarray(a, "RGBA").convert("RGBa")

    filled = _fill_rows(arr, masks["body"], masks["hidden"])
    filled[..., 3] = np.where(masks["hidden"], 255, np.where(masks["body"], arr[..., 3], 0))
    legs = [masks["thigh"], masks["shin"], masks["foot"]]
    # the lining: what the drawing has just under the body's hem (the tops of the trousers), darker, behind everything and
    # moving with the body, so a thigh turned away from where it was drawn shows cloth under a coat's hem, not a slit of
    # background (on SenseNova's Orin, 18 px long and 3 px high)
    body = masks["body"]
    hem = np.where(body.any(0), CANVAS - 1 - np.argmax(body[::-1], 0), CANVAS)
    lining = alpha & (YY > hem) & (YY <= hem + 0.15 * geometry["thigh"]) & ~masks["near_arm"] & ~masks["far_arm"]
    return dict(geometry=geometry, masks=masks,
                near=[layer(m) for m in legs], far=[layer(m, 0.72) for m in legs],          # the far leg: a darker copy
                body=Image.fromarray(filled, "RGBA").convert("RGBa"), lining=layer(lining, 0.72, grow_px=0),
                near_arm=layer(masks["near_arm"], grow_px=0), far_arm=layer(masks["far_arm"], grow_px=0))


MASK_BITS = ("leg", "thigh", "shin", "foot", "near_arm", "far_arm", "body", "hidden")


def save_rig(rig):
    """What a redraw needs besides the contact drawing: (geometry as JSON text, the masks as one 8-bit PNG, one bit each)."""
    bits = np.zeros((CANVAS, CANVAS), np.uint8)
    for i, name in enumerate(MASK_BITS):
        bits |= rig["masks"][name].astype(np.uint8) << i
    return json.dumps(rig["geometry"], indent=1), media.png(Image.fromarray(bits, "L"), models=["SAM 3.1"])


def load_rig(frame, geometry_json, masks_png):
    """The rig save_rig kept, for render(): no SDPose, no SAM, no ComfyUI."""
    geometry = json.loads(geometry_json)
    if geometry.get("version") != 1:
        raise CutoutError("the saved cut-out is from a newer NPC Forge")
    for key in ("hip", "knee", "ankle", "far_hip", "far_knee", "far_ankle", "shoulder", "sdpose_shoulder", "elbow", "wrist",
                "far_elbow", "far_wrist", "heel", "toe"):
        geometry[key] = tuple(geometry[key])
    geometry["far_pivot"] = tuple(geometry.get("far_pivot") or geometry["far_elbow"])     # (pieces saved before it: the elbow)
    geometry.setdefault("far_whole", False)
    geometry["sole"] = [tuple(p) for p in geometry["sole"]]
    bits = np.asarray(Image.open(io.BytesIO(masks_png)).convert("L"))
    masks = {name: (bits >> i & 1).astype(bool) for i, name in enumerate(MASK_BITS)}
    return _with_layers(frame, geometry, masks)


def check_rig(rig, frame):
    """Reasons to refuse from the pieces (an empty list passes), and the numbers behind them: the near leg must be cut from
    knee to ankle, and no coat, robe, skirt or dress may hide the legs, from the hips to mid-shin nor from the knees to the feet."""
    g, m = rig["geometry"], rig["masks"]
    reasons, nums = [], {}
    alpha = np.asarray(frame.convert("RGBA"))[..., 3] > 128
    seen = [bool(m["leg"][int(round(p[1])), int(round(p[0]))]) if 0 <= p[0] < CANVAS and 0 <= p[1] < CANVAS else False
            for p in (g["knee"], g["ankle"])]
    nums["leg_has_knee_and_ankle"] = seen
    if not all(seen):
        reasons.append("the near leg could not be cut out from knee to ankle")
    arms = m["near_arm"] | m["far_arm"]
    # a coat, robe, skirt or dress: much of the figure from the hips to mid-shin lies outside the legs. Below the knees is
    # where a robe shows most: in a side view the thighs overlap, and a wide step puts the thigh bands over a skirt
    zone = np.minimum(_seg_dist(g["hip"], g["knee"]), _seg_dist(g["far_hip"], g["far_knee"])) < 0.32 * g["thigh"]
    zone |= np.minimum(_seg_dist(g["knee"], g["ankle"]), _seg_dist(g["far_knee"], g["far_ankle"])) < 0.25 * g["thigh"]
    band = (YY > g["hip"][1] + 0.2 * g["thigh"]) & (YY < max(g["knee"][1], g["far_knee"][1]) + 0.5 * g["shin"])
    inside = alpha & band & ~arms
    nums["outside_legs"] = round(float((inside & ~zone).sum() / max(inside.sum(), 1)), 3)
    # ... and from the knees to the feet, with the feet counted as legs: a long hem or a train that a slit leaves the legs
    # showing through (measured: trousers up to 9%, the gowns of step 2 31-64%)
    feet = zone.copy()
    for side, ankle in (("near", g["ankle"]), ("far", g["far_ankle"])):
        for point in g.get("feet", {}).get(side, []):
            feet |= _seg_dist(ankle, point) < 0.25 * g["thigh"]
    low = max([g["ankle"][1], g["far_ankle"][1]] + [p[1] for ps in g.get("feet", {}).values() for p in ps])
    below = alpha & (YY > max(g["knee"][1], g["far_knee"][1])) & (YY < low + 6) & ~arms
    nums["outside_below_knees"] = round(float((below & ~feet).sum() / max(below.sum(), 1)), 3)
    hidden = [f"{v:.0%} of the figure {where}" for where, v in (("from the hips to mid-shin", nums["outside_legs"]),
                                                                ("from the knees to the feet", nums["outside_below_knees"]))
              if v > MAX_OUTSIDE]
    if hidden:
        reasons.append("something hides the legs (a coat, robe, skirt or dress): " + " and ".join(hidden) + " is outside the legs")
    return reasons, nums


# ---- the motion -----------------------------------------------------------------------------------------------------------
def _move(layer, origin, target, angle, scale=1.0):
    """The layer turned by `angle` about `origin`, scaled, with `origin` landing on `target`."""
    c, s = math.cos(angle) / scale, math.sin(angle) / scale
    x, y = target
    return layer.transform(layer.size, Image.Transform.AFFINE, (c, s, origin[0] - c * x - s * y, -s, c, origin[1] + s * x - c * y),
                           Image.Resampling.BICUBIC).convert("RGBA")


def _segment(layer, a, b, start, end):
    """The bone a-b of the layer moved onto start-end."""
    angle = math.atan2(end[1] - start[1], end[0] - start[0]) - math.atan2(b[1] - a[1], b[0] - a[0])
    return _move(layer, a, start, angle, _dist(start, end) / _dist(a, b))


def close_slivers(canvas, seam_y):
    """A see-through gap above the legs no wider than 4 px is a seam between two pieces, not a real space: paint it with
    the colours around it. A wider space (between an arm and the body) stays."""
    a = np.asarray(canvas).copy()
    solid = a[..., 3] > 128
    gaps = enclosed(solid) & (YY < seam_y)
    thin = gaps & ~_grow(_shrink(gaps, 2), 2)
    if not thin.any():
        return canvas
    w = _box(solid.astype(np.float64), 3)
    c = _box(a[..., :3].astype(np.float64) * solid[..., None], 3)
    ok = thin & (w > 0)
    a[ok, :3] = np.clip(c[ok] / w[ok][:, None], 0, 255).astype(np.uint8)
    a[ok, 3] = 255
    return Image.fromarray(a, "RGBA")


def render(rig, gait="normal", frames=24):
    """The walk's frames (aligned RGBA, the figure walking on the spot: the ground moves under it) and what a game needs to
    move it: {"distance_per_loop" (px at this canvas), "loop_seconds", "fps", ...}."""
    if gait not in GAITS:
        raise CutoutError(f"unknown gait '{gait}': use one of {', '.join(GAITS)}")
    if frames not in FRAME_COUNTS:
        raise CutoutError(f"a cut-out walk has {', '.join(map(str, FRAME_COUNTS))} frames, not {frames}")
    G, gm = GAITS[gait], rig["geometry"]
    thigh, shin = gm["thigh"], gm["shin"]
    L = thigh + shin
    D = 2 * G["step"] * L                                   # travel per loop: two steps
    k = L / 172.0                                           # the small depth offsets were measured on a 172 px leg
    hip0 = gm["hip"]

    def foot_position(phase):
        """(x along the ground, lift, roll) of a foot `phase` of the way through its cycle (0: heel strike)."""
        x = D * (STANCE / 2 - phase)
        if phase < 0.13:
            return x, 0.0, math.radians(-15 * (1 - _ease(phase / 0.13)))
        if phase <= 0.41:
            return x, 0.0, 0.0
        if phase < STANCE:
            return x, 0.0, math.radians(24 * _ease((phase - 0.41) / (STANCE - 0.41)))
        swing = (phase - STANCE) / (1 - STANCE)
        lift = 0.19 * L * math.sin(math.pi * swing) ** 1.5 * (1.15 - 0.3 * swing)
        return x + D * _ease(swing), lift, math.radians(24 - 39 * _ease(min(swing / 0.8, 1)))

    def ankle_at(phase, foot_x, floor):
        travel, lift, roll = foot_position(phase)
        pivot = gm["heel"] if roll < 0 else gm["toe"]
        sole = max(_rotate(p, roll)[1] for p in gm["sole"])
        return (foot_x + travel + pivot[0] - _rotate(pivot, roll)[0], floor - sole - lift), roll

    def knee_at(hip, ankle):
        dx, dy = ankle[0] - hip[0], ankle[1] - hip[1]
        reach = max(math.hypot(dx, dy), 1e-6)
        along = (thigh * thigh - shin * shin + reach * reach) / (2 * reach)
        bend = math.sqrt(max(0.0, thigh * thigh - along * along))
        return hip[0] + (dx * along + dy * bend) / reach, hip[1] + (dy * along - dx * bend) / reach

    def reach_of(flex):
        return math.sqrt(thigh * thigh + shin * shin + 2 * thigh * shin * math.cos(math.radians(flex)))

    foot_near = hip0[0] - 0.035 * L
    ground = BASELINE - gm.get("fringe", 0)                 # the solid soles here, so the faint edge lands on the baseline as in align
    legs = ((0.0, foot_near, ground, (0.0, 0.0)), (0.5, foot_near + 7 * k, ground - 4 * k, (4 * k, -4 * k)))

    if G["mode"] == "reach":                                # the hip rides on the standing leg, capped and smoothed
        lo, hi = G["flex"]
        raw = []
        for f in range(frames):
            ys = []
            for shift, fx, floor, off in legs:
                ph = (f / frames + shift) % 1
                if ph < STANCE:
                    (ax, ay), _ = ankle_at(ph, fx, floor)
                    r = reach_of(lo + (hi - lo) * math.sin(math.pi * ph / STANCE))
                    ys.append(ay - math.sqrt(max(r * r - (ax - hip0[0] - off[0]) ** 2, 1.0)) - off[1])
            raw.append(max(ys))
        capped = [max(y, max(raw) - G["rise"] * FIGURE_H) for y in raw]
        n = len(capped)
        smooth = [sum(capped[(i + d) % n] for d in (-2, -1, 0, 1, 2)) / 5 for i in range(n)]
        hips = [max(s, r - 1.5) for s, r in zip(smooth, raw)]
    else:                                                   # a fixed crouch with a small bob
        (ax, ay), _ = ankle_at(STANCE / 2, foot_near, ground)
        base = ay - reach_of(G["crouch"])
        hips = [base + G["bob"] * FIGURE_H * math.cos(4 * math.pi * (f / frames - 0.105)) for f in range(frames)]
    # no leg may be asked to reach further than it is long (a stretched shin): lower the hip where one would
    for f in range(frames):
        for shift, fx, floor, off in legs:
            (ax, ay), _ = ankle_at((f / frames + shift) % 1, fx, floor)
            dx = ax - hip0[0] - off[0]
            hips[f] = max(hips[f], ay - math.sqrt(max((L - 0.5) ** 2 - dx * dx, 0.0)) - off[1])

    out, foot_track, stretch = [], [], 0.0
    seam_y = hip0[1] + 0.25 * thigh
    for f in range(frames):
        phase = f / frames
        canvas = Image.new("RGBA", (CANVAS, CANVAS))
        hip = (hip0[0], hips[f])
        lean = math.radians(G["lean"]) + 0.018 * math.sin(4 * math.pi * (phase - 0.07))
        canvas.alpha_composite(_move(rig["lining"], hip0, hip, lean))
        for (shift, fx, floor, off), parts in zip(legs[::-1], (rig["far"], rig["near"])):
            ph = (phase + shift) % 1
            h = (hip[0] + off[0], hip[1] + off[1])
            ankle, roll = ankle_at(ph, fx, floor)
            stretch = max(stretch, _dist(h, ankle) - L)
            kn = knee_at(h, ankle)
            foot_layer = _move(parts[2], gm["ankle"], ankle, gm["pitch"] + roll)
            canvas.alpha_composite(foot_layer)
            canvas.alpha_composite(_segment(parts[1], gm["knee"], gm["ankle"], kn, ankle))
            canvas.alpha_composite(_segment(parts[0], gm["hip"], gm["knee"], h, kn))
            if parts is rig["near"]:
                xs = np.where((np.asarray(foot_layer)[..., 3] > 128).any(0))[0]
                foot_track.append((ph, float(xs.min()) + f * D / frames if len(xs) else None))
        swing = math.cos(2 * math.pi * (phase - 0.035))
        far_pivot = gm.get("far_pivot", gm["far_elbow"])
        fe = _rotate((far_pivot[0] - hip0[0], far_pivot[1] - hip0[1]), lean)
        far_turn = 4 - 13 * G["arm"] * swing if gm.get("far_whole") else 12 - 18 * G["arm"] * swing   # (the near arm's, mirrored)
        canvas.alpha_composite(_move(rig["far_arm"], far_pivot, (hip[0] + fe[0], hip[1] + fe[1]), lean + math.radians(far_turn)))
        canvas.alpha_composite(_move(rig["body"], hip0, hip, lean))
        sx, sy = _rotate((gm["shoulder"][0] - hip0[0], gm["shoulder"][1] - hip0[1]), lean)
        canvas.alpha_composite(_move(rig["near_arm"], gm["shoulder"], (hip[0] + sx, hip[1] + sy),
                                     lean + math.radians(-4 + 13 * G["arm"] * swing)))
        out.append(close_slivers(canvas, seam_y))
    flat = [x for ph, x in foot_track if 0.15 <= ph <= 0.39 and x is not None]
    return out, dict(gait=gait, frames=frames, loop_seconds=G["loop"], fps=round(frames / G["loop"], 2),
                     distance_per_loop=round(D, 1), foot_slide_px=round(max(flat) - min(flat), 2) if flat else None,
                     hip_range=[round(min(hips), 1), round(max(hips), 1)], max_overreach_px=round(stretch, 2))


def check_walk(frames, info, rig):
    """Faults of the rendered walk: (reasons to refuse, flags worth a look, numbers). A planted foot that slides or a stretched
    leg is a fault of the rig; see-through gaps and pieces left hanging in the air are flagged with their size."""
    gm = rig["geometry"]
    seam = YY < gm["hip"][1] + 0.25 * gm["thigh"]          # above the crotch: the space between the legs is real background
    solids = [np.asarray(f)[..., 3] > 128 for f in frames]
    gaps = [max(0, int((enclosed(s) & seam).sum()) - gm.get("holes_px", 0)) for s in solids]
    loose = [max(0, loose_px(s) - gm.get("loose_px", 0)) for s in solids]
    nums = dict(gaps_max_px=max(gaps), frames_with_gaps=sum(g > 20 for g in gaps), loose_max_px=max(loose),
                frames_with_loose=sum(n > 20 for n in loose), foot_slide_px=info["foot_slide_px"],
                max_overreach_px=info["max_overreach_px"],
                frames_apart=sum(max(g, n) > APART_PX for g, n in zip(gaps, loose)))
    reasons, flags = [], []
    if info["foot_slide_px"] is None or info["foot_slide_px"] > MAX_SLIDE_PX:
        reasons.append(f"the standing foot slides ({info['foot_slide_px']} px)")
    if info["max_overreach_px"] > 1.0:
        reasons.append(f"a leg is stretched {info['max_overreach_px']} px past its length")
    if (nums["frames_apart"] >= MAX_APART_SHARE * len(frames)
            or max(nums["gaps_max_px"], nums["loose_max_px"]) > WHOLE_PIECE_PX):
        # a short skirt SAM took for trousers passes the outfit rules, then the pieces cut it apart (SenseNova's Clara, 2026-12-03)
        reasons.append(f"the walk comes apart in {nums['frames_apart']} of {len(frames)} frames (see-through gaps up to "
                       f"{nums['gaps_max_px']} px, loose pieces up to {nums['loose_max_px']} px), as a short skirt or loose "
                       "cloth that the pieces cannot follow does")
    if nums["gaps_max_px"] > MAX_GAP_PX:
        flags.append(f"see-through gaps inside the figure, up to {nums['gaps_max_px']} px in {nums['frames_with_gaps']} of "
                     f"{len(frames)} frames")
    if nums["loose_max_px"] > MAX_LOOSE_PX:
        flags.append(f"pieces of the figure come apart from it, up to {nums['loose_max_px']} px in {nums['frames_with_loose']} of "
                     f"{len(frames)} frames")
    return reasons, flags, nums


def cutout_walk(frame, joints, scores, sam=None, gait="normal", frames=24):
    """The whole cut-out walk from the contact drawing and its joints: {"ok", "reasons", "flags", "checks", "frames", "info",
    "rig"}. A refused drawing gets reasons and no frames: the caller keeps the AI walk."""
    frame = frame.convert("RGBA")
    result = dict(ok=False, reasons=[], flags=[], checks={}, frames=None, info=None, rig=None)
    try:
        reasons, checks = check_joints(joints, scores, frame)
        result.update(reasons=reasons, checks=checks)
        rig = build_rig(frame, joints, scores, sam)
    except CutoutError as e:
        result["reasons"] = result["reasons"] + [str(e)]
        return result
    more, nums = check_rig(rig, frame)
    checks.update(nums)
    result.update(reasons=reasons + more, rig=rig)
    if result["reasons"]:
        return result
    walk, info = render(rig, gait, frames)
    bad, flags, nums = check_walk(walk, info, rig)
    checks.update(nums)
    result.update(ok=not bad, reasons=bad, flags=flags, info=info, frames=None if bad else walk)
    return result


# ---- the ComfyUI side -----------------------------------------------------------------------------------------------------
def detect(comfy, frame, npc_id, cancel=None, words=SAM_WORDS):
    """SDPose's joints and SAM 3.1's pieces of the contact drawing: (joints, scores, {word: [masks]}). Each word is one
    ComfyUI run with SAM's objects kept apart. A word SAM finds nothing for is an empty list (build_rig then cuts by the
    joints), and so is every word when SAM 3.1 is not installed."""
    from . import hairmask, posekeys
    picture, transform = pose_picture(frame)
    person = posekeys.detect(comfy, {"contact": picture}, npc_id, cancel=cancel)["contact"]
    joints, scores = joints_from_sdpose(person, transform)
    sam = {w: [] for w in words}
    if hairmask.availability(comfy)["model"] is None:
        return joints, scores, sam
    buf = io.BytesIO()
    picture.save(buf, "PNG")
    name = comfy.upload_image(buf.getvalue(), f"{npc_id}_cutout.png")
    ox, oy, scale = transform
    for word in words:
        g = hairmask.graph(name, word, 0.3)
        g["4"]["inputs"]["individual_masks"] = True
        entry = comfy.run_entry(g, cancel=cancel, timeout=300)
        for im in (entry.get("outputs", {}).get("6") or {}).get("images", []):
            png = comfy.fetch_image(im["filename"], im.get("subfolder", ""), im.get("type", "temp"))
            m = Image.open(io.BytesIO(png)).convert("L")
            m = m.crop((ox, oy, ox + int(CANVAS * scale), oy + int(CANVAS * scale))).resize((CANVAS, CANVAS), Image.Resampling.BILINEAR)
            m = np.asarray(m) > 127
            if m.sum() >= 30:
                sam[word].append(m)
    return joints, scores, sam
