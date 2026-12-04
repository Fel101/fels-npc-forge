"""The cut-out walk (npcgen/cutout_walk.py), on Forge's own pose puppet: drawn in the contact pose, its joints are known
exactly, so no character art is needed."""
import io
import math

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import anim, cutout_walk as C, pose

PALETTE = dict(shirt=(60, 120, 85), trousers=(30, 80, 60), shoes=(110, 100, 75), skin=(200, 150, 120), hair=(60, 40, 30))


def puppet(name="contact_a", view="side"):
    """(aligned RGBA frame, joints by SDPose's names, scores) of the puppet in pose `name` seen from `view`."""
    p = pose.POSES[name]
    size, scale, floor = C.CANVAS, 2, C.BASELINE / C.CANVAS
    height = C.FIGURE_H / C.CANVAS / pose.figure_height(p)
    rgb = np.asarray(pose.paint(p, view, PALETTE, size=(size, size), height=height, floor=floor, scale=scale)).astype(int)
    frame = Image.fromarray(np.dstack([rgb, np.where(rgb.min(2) < 245, 255, 0)]).astype(np.uint8), "RGBA")
    sk = pose.skeleton(p)
    pitch = pose.VIEW_PITCH[view]
    F = height * size * scale
    feet = [pose._project(sk[s][k], view, pitch)[1] for s in ("right", "left") for k in ("heel", "toe")]
    ox, oy = size * scale / 2, floor * size * scale - max(feet) * F      # as pose.paint places the puppet

    def page(pt):
        u, v, _ = pose._project(pt, view, pitch)
        return (ox + u * F) / scale, (oy + v * F) / scale
    head = page(sk["head"])
    joints = {"nose": head, "neck": page(sk["shoulder"]), "r_eye": head, "l_eye": head, "r_ear": head, "l_ear": head}
    for side, c in (("right", "r"), ("left", "l")):                       # "right" is the side nearest the camera
        leg, arm = sk[side], sk["arm_" + side]
        joints[f"{c}_hip"] = page((leg["knee"][0], sk["hip"][1], 0.0))
        for key, point in (("knee", leg["knee"]), ("ankle", leg["ankle"]), ("heel", leg["heel"]), ("big_toe", leg["toe"]),
                           ("small_toe", leg["toe"]), ("shoulder", arm["shoulder"]), ("elbow", arm["elbow"]),
                           ("wrist", arm["wrist"])):
            joints[f"{c}_{key}"] = page(point)
    return frame, joints, {k: 0.9 for k in joints}


@pytest.fixture(scope="module")
def contact():
    return puppet()


@pytest.fixture(scope="module")
def walk(contact):
    frame, joints, scores = contact
    return C.cutout_walk(frame, joints, scores, gait="normal", frames=12)


def test_the_constants_are_the_aligned_frames_of_anim():
    assert (C.CANVAS, C.BASELINE, C.FIGURE_H) == (anim.CANVAS, anim.BASELINE, anim.FIGURE_H)


def test_the_puppet_walks_with_its_foot_planted_no_stretched_leg_and_no_gaps(walk, contact):
    assert walk["ok"], walk["reasons"]
    assert walk["reasons"] == [] and walk["flags"] == []
    assert len(walk["frames"]) == 12 and all(f.size == (C.CANVAS, C.CANVAS) and f.mode == "RGBA" for f in walk["frames"])
    checks = walk["checks"]
    assert checks["foot_slide_px"] < 1.0                     # the standing foot stays put on the moving ground
    assert checks["max_overreach_px"] <= 0                   # the hip is never further from an ankle than the leg is long
    assert checks["gaps_max_px"] == 0                        # nothing a piece uncovers shows through
    assert checks["puppet_offset"] < 0.03                    # the joints are the puppet's own
    g = walk["rig"]["geometry"]
    assert walk["info"]["distance_per_loop"] == round(2 * C.GAITS["normal"]["step"] * (g["thigh"] + g["shin"]), 1)
    # the near foot stands on the baseline; the far one, a little further away, stands a few px higher
    bottoms = [np.where((np.asarray(f)[..., 3] > 128).any(1))[0].max() for f in walk["frames"]]
    assert max(bottoms) == C.BASELINE and min(bottoms) >= C.BASELINE - 8


def test_the_frames_change_like_a_walk(walk):
    """The near foot travels backward along the ground while it stands, and the two feet pass each other."""
    spread = [anim.foot_spread(np.asarray(f)[..., 3] > 128) for f in walk["frames"]]
    assert max(spread) > 2.5 * min(spread)


@pytest.mark.parametrize("gait", sorted(C.GAITS))
def test_every_gait_plants_its_feet_and_never_stretches_a_leg(contact, gait):
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    frames, info = C.render(rig, gait, 12)
    g = C.GAITS[gait]
    assert len(frames) == 12
    assert info["fps"] == round(12 / g["loop"], 2) and info["loop_seconds"] == g["loop"]
    assert info["foot_slide_px"] < 1.0
    assert info["max_overreach_px"] <= 0


def test_the_old_gait_takes_shorter_steps_with_less_bob_than_the_normal_one(contact):
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    _, normal = C.render(rig, "normal", 12)
    _, old = C.render(rig, "old", 12)
    assert old["distance_per_loop"] < 0.75 * normal["distance_per_loop"]
    assert old["hip_range"][1] - old["hip_range"][0] < normal["hip_range"][1] - normal["hip_range"][0]


def test_an_unknown_gait_or_frame_count_is_refused(contact):
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    with pytest.raises(C.CutoutError, match="unknown gait"):
        C.render(rig, "moonwalk", 12)
    with pytest.raises(C.CutoutError, match="frames"):
        C.render(rig, "normal", 7)


def test_sdpose_swapping_left_and_right_changes_nothing(contact):
    frame, joints, scores = contact
    swap = {("l_" + k[2:] if k.startswith("r_") else "r_" + k[2:] if k.startswith("l_") else k): v for k, v in joints.items()}
    a = C.build_rig(frame, joints, scores)["geometry"]
    b = C.build_rig(frame, swap, scores)["geometry"]
    assert a["sides"] == ["r", "l", "r", "l"] and b["sides"] == ["l", "r", "l", "r"]
    for key in ("hip", "knee", "ankle", "elbow", "shoulder", "heel", "toe"):
        assert a[key] == pytest.approx(b[key])


def test_a_joint_sdpose_was_unsure_of_is_named_in_the_refusal(contact):
    frame, joints, scores = contact
    result = C.cutout_walk(frame, joints, {**scores, "r_knee": 0.3}, frames=12)
    assert not result["ok"] and result["frames"] is None
    assert any("unsure" in r and "r_knee" in r for r in result["reasons"])


def test_a_drawing_with_the_feet_together_is_not_a_step():
    frame, joints, scores = puppet("passing_a")
    reasons, nums = C.check_joints(joints, scores, frame)
    assert nums["ankles_apart"] < C.MIN_STEP
    assert any("not a step" in r for r in reasons)


def test_a_drawing_facing_the_camera_is_refused():
    frame, joints, scores = puppet("contact_a", "front")
    reasons, nums = C.check_joints(joints, scores, frame)
    assert nums["puppet_offset"] > C.MAX_PUPPET_OFFSET
    assert any("side-view" in r for r in reasons)


def test_a_robe_over_the_legs_is_refused(contact):
    frame, joints, scores = contact
    robe = frame.copy()
    hip, near_knee, far_knee = joints["r_hip"], joints["r_knee"], joints["l_knee"]
    ImageDraw.Draw(robe).polygon([(hip[0] - 45, hip[1] - 10), (hip[0] + 45, hip[1] - 10), (near_knee[0] + 90, near_knee[1] + 60),
                                  (far_knee[0] - 90, far_knee[1] + 60)], fill=PALETTE["shirt"] + (255,))     # flared to mid-shin
    result = C.cutout_walk(robe, joints, scores, frames=12)
    assert not result["ok"] and result["frames"] is None
    assert result["checks"]["outside_legs"] > C.MAX_OUTSIDE
    assert any("hides the legs" in r for r in result["reasons"])


def test_a_train_below_the_knees_is_refused_even_when_the_thighs_show(contact):
    """Qwen's Briar: a gown slit to the hip, the legs showing through it, its train on the ground behind (2026-12-03). From the hips
    to mid-shin she measured 8%; from the knees to the feet 31%."""
    frame, joints, scores = contact
    far_knee, far_ankle = joints["l_knee"], joints["l_ankle"]
    train = frame.copy()
    ImageDraw.Draw(train).polygon([(far_knee[0] - 10, far_knee[1]), (far_knee[0] + 10, far_knee[1]), (far_ankle[0] - 30, C.BASELINE - 1),
                                   (far_ankle[0] - 160, C.BASELINE - 1)], fill=PALETTE["shirt"] + (255,))
    result = C.cutout_walk(train, joints, scores, frames=12)
    assert result["checks"]["outside_legs"] <= C.MAX_OUTSIDE < result["checks"]["outside_below_knees"]
    assert not result["ok"] and any("from the knees to the feet is outside the legs" in r for r in result["reasons"])
    assert C.cutout_walk(frame, joints, scores, frames=12)["checks"]["outside_below_knees"] == 0.0     # the feet count as legs


def test_a_leg_sam_found_only_part_of_is_cut_by_the_joints_where_it_missed(contact):
    """SenseNova's Orin (2026-12-03): SAM's "leg" was only his boot, the same piece as "boot", so the leg had no knee and the walk
    was refused. The joints now cut what SAM missed."""
    frame, joints, scores = contact
    boot = C.build_rig(frame, joints, scores)["masks"]["foot"]
    result = C.cutout_walk(frame, joints, scores, sam={"leg": [boot], "boot": [boot], "trousers": []}, frames=12)
    assert result["ok"], result["reasons"]
    assert result["checks"]["leg_has_knee_and_ankle"] == [True, True]
    assert (result["rig"]["masks"]["leg"] == C.build_rig(frame, joints, scores)["masks"]["leg"]).all()


def _floor_strokes(frame, colour):
    """The frame with two flat strokes of `colour` on the floor behind the feet, as a model draws a shadow under them."""
    out = Image.new("RGBA", frame.size)
    d = ImageDraw.Draw(out)
    for x0, x1 in ((140, 235), (300, 390)):
        d.polygon([(x0, C.BASELINE - 1), (x1, C.BASELINE - 3), (x1, C.BASELINE + 2), (x0, C.BASELINE + 4)], fill=colour + (255,))
    out.alpha_composite(frame)
    return out


def test_the_backdrops_shadow_under_the_feet_is_dropped_and_the_figure_kept(contact):
    """SenseNova's Orin (2026-12-03): keying left the dark core of a magenta shadow under both boots, and the feet carried it
    through the walk as dark sticks."""
    frame, joints, scores = contact
    shadowed = _floor_strokes(frame, (86, 0, 47))
    cleaned, gone = C.drop_floor_shadow(shadowed, "magenta")
    assert gone > 300
    assert (np.asarray(cleaned)[..., 3] == np.asarray(frame)[..., 3]).all()     # every stroke pixel gone, every puppet pixel kept
    assert C.drop_floor_shadow(frame, "magenta")[1] == 0
    assert C.drop_floor_shadow(shadowed, "green")[1] == 0                         # not the colour of a green backdrop's shadow


def test_scraps_apart_from_the_figure_are_dropped_before_the_cut(contact):
    """SenseNova's Orin, run 2 (2026-12-03): slanted ends of a floor shadow beside his boots, and a speck by a hand, lay apart
    from the figure. The pieces they fell in carried them through the walk, 150 px loose in 23 of 24 frames."""
    frame, joints, scores = contact
    scrapped = frame.copy()
    d = ImageDraw.Draw(scrapped)
    toe = joints["r_big_toe"]
    d.line([(toe[0] + 12, C.BASELINE - 2), (toe[0] + 30, C.BASELINE - 12)], fill=(40, 30, 30, 255), width=3)   # beside the toe
    d.rectangle([joints["l_wrist"][0] + 30, joints["l_wrist"][1], joints["l_wrist"][0] + 34, joints["l_wrist"][1] + 6],
                fill=(40, 30, 30, 255))                                                                         # by a hand
    assert C.loose_px(np.asarray(scrapped)[..., 3] > 128) > 60
    cleaned, gone = C.drop_floor_shadow(scrapped, "magenta")
    assert gone >= 60 and (np.asarray(cleaned)[..., 3] == np.asarray(frame)[..., 3]).all()
    walk = C.cutout_walk(cleaned, joints, scores, frames=12)
    assert walk["ok"] and walk["flags"] == [] and walk["checks"]["loose_max_px"] < 20


def test_a_walk_that_comes_apart_in_a_quarter_of_its_frames_is_refused(contact):
    """A short skirt SAM took for trousers passes the outfit rules, and the pieces then cut it apart (SenseNova's Clara, run 2:
    gaps up to 1,018 px and loose pieces up to 3,915 px, in 20 of 24 frames). One or two frames are a flag, not a refusal."""
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    frames, info = C.render(rig, "normal", 12)
    assert C.check_walk(frames, info, rig)[0] == []

    def with_scrap(f, side=21):
        f = f.copy()
        ImageDraw.Draw(f).rectangle([20, 20, 19 + side, 19 + side], fill=(90, 80, 70, 255))   # a piece apart from the figure
        return f
    two = [with_scrap(f) if i < 2 else f for i, f in enumerate(frames)]
    bad, flags, nums = C.check_walk(two, info, rig)
    assert bad == [] and nums["frames_apart"] == 2 and "come apart" in flags[0]
    three = [with_scrap(f) if i < 3 else f for i, f in enumerate(frames)]
    bad, _, nums = C.check_walk(three, info, rig)
    assert nums["frames_apart"] == 3 and "comes apart in 3 of 12 frames" in bad[0] and "short skirt" in bad[0]
    specks = [with_scrap(f, 8) if i < 6 else f for i, f in enumerate(frames)]      # 64 px, as on Orin's third run: a flag
    bad, flags, nums = C.check_walk(specks, info, rig)
    assert bad == [] and nums["frames_apart"] == 0 and C.MAX_LOOSE_PX < nums["loose_max_px"] < C.APART_PX
    assert "come apart" in flags[0]


def test_one_frame_that_loses_a_whole_piece_is_refused(contact):
    """The same skirt drawn again (Clara, run 3) kept together in all but 4 of 24 frames, but in one of them the far leg came
    off whole, 3,705 px. One frame like that is refused alone; good walks measured up to 122 px in their worst frame."""
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    frames, info = C.render(rig, "normal", 12)
    leg = frames[5].copy()
    ImageDraw.Draw(leg).rectangle([20, 20, 59, 59], fill=(90, 80, 70, 255))       # 1,600 px apart from the figure
    bad, _, nums = C.check_walk([leg if i == 5 else f for i, f in enumerate(frames)], info, rig)
    assert nums["frames_apart"] == 1 and nums["loose_max_px"] > C.WHOLE_PIECE_PX
    assert "comes apart in 1 of 12 frames" in bad[0]
    hand = frames[5].copy()
    ImageDraw.Draw(hand).rectangle([20, 20, 39, 39], fill=(90, 80, 70, 255))       # 400 px: a flag, not a refusal
    bad, flags, _ = C.check_walk([hand if i == 5 else f for i, f in enumerate(frames)], info, rig)
    assert bad == [] and "come apart" in flags[0]


def test_a_dark_red_shoe_is_not_taken_for_the_shadow(contact):
    """Burgundy is not one of the colours that move the backdrop off magenta, so a shoe of it is drawn on magenta: only what lies
    wholly at the floor goes, and a shoe reaches higher."""
    frame, joints, scores = contact
    a = np.asarray(frame).copy()
    shoes = (np.abs(a[..., :3].astype(int) - PALETTE["shoes"]).sum(2) < 30) & (a[..., 3] > 0) & (C.YY > 400)
    a[shoes, :3] = (128, 0, 32)
    burgundy = Image.fromarray(a, "RGBA")
    cleaned, gone = C.drop_floor_shadow(burgundy, "magenta")
    assert gone == 0 and (np.asarray(cleaned) == a).all()


def test_a_near_hand_sam_missed_goes_with_the_arm(contact):
    """SenseNova's Orin (2026-12-03): SAM gives one object a word, and its "hand" was the far hand, so the near hand stayed on the
    body while the arm swung away from it."""
    frame, joints, scores = contact
    alpha = np.asarray(frame)[..., 3] > 128
    by_bones = C.build_rig(frame, joints, scores)["masks"]

    def beyond_wrist(side, mask):
        e, w = joints[f"{side}_elbow"], joints[f"{side}_wrist"]
        t = ((C.XX - e[0]) * (w[0] - e[0]) + (C.YY - e[1]) * (w[1] - e[1])) / ((w[0] - e[0]) ** 2 + (w[1] - e[1]) ** 2)
        return mask & (t > 1.05) & alpha
    near_hand = beyond_wrist("r", by_bones["near_arm"])
    arm = by_bones["near_arm"] & alpha & ~beyond_wrist("r", np.ones_like(alpha))
    sam = {"sleeve": [arm], "hand": [beyond_wrist("l", by_bones["far_arm"])], "trousers": []}
    rig = C.build_rig(frame, joints, scores, sam=sam)
    assert near_hand.sum() > 100
    assert (rig["masks"]["near_arm"] & near_hand).sum() >= 0.9 * near_hand.sum()
    assert not (rig["masks"]["body"] & near_hand).any()


def _along(joints, side):
    """How far along each pixel is from the elbow (0) to the wrist (1) of one arm."""
    e, w = joints[f"{side}_elbow"], joints[f"{side}_wrist"]
    return ((C.XX - e[0]) * (w[0] - e[0]) + (C.YY - e[1]) * (w[1] - e[1])) / ((w[0] - e[0]) ** 2 + (w[1] - e[1]) ** 2)


def test_a_wristband_sam_put_in_neither_the_sleeve_nor_the_hand_goes_with_the_arm(contact):
    """SenseNova's Imani (2026-12-03): SAM found her sleeve and her hand but not the wristband between them. Left with the body,
    it hung in the air where the arm had been, and the hand came apart from the forearm."""
    frame, joints, scores = contact
    t = _along(joints, "r")
    arm = C.build_rig(frame, joints, scores)["masks"]["near_arm"] & (np.asarray(frame)[..., 3] > 128)
    band = arm & (t >= 0.8) & (t < 0.95)
    sam = {"sleeve": [arm & (t < 0.8)], "hand": [arm & (t >= 0.95)], "trousers": []}
    rig = C.build_rig(frame, joints, scores, sam=sam)
    assert band.sum() > 100 and (rig["masks"]["near_arm"] & band).sum() == band.sum()
    assert not (rig["masks"]["body"] & band).any()
    walk = C.cutout_walk(frame, joints, scores, sam=sam, frames=12)
    assert walk["ok"] and walk["flags"] == [] and walk["checks"]["loose_max_px"] <= C.MAX_LOOSE_PX


def test_a_strip_of_the_body_beside_the_forearm_stays_with_the_body(contact):
    """SenseNova's Orin, run 3 (2026-12-03): SAM's forearm took a strip of shadow beside his bag, a few pixels from the arm. It
    swung with the arm and hung in the air behind the elbow, up to 60 px in 10 of 24 frames."""
    frame, joints, scores = contact
    alpha = np.asarray(frame)[..., 3] > 128
    plain = C.build_rig(frame, joints, scores)["masks"]
    arm = plain["near_arm"] & alpha
    strip = C._grow(arm, 8) & ~C._grow(arm, 5) & plain["body"] & alpha & (_along(joints, "r") > 0.3) & (_along(joints, "r") < 0.6)
    assert 40 < strip.sum() < 150 and len(C._pieces(strip)[1]) == 1
    rig = C.build_rig(frame, joints, scores, sam={"forearm": [arm | strip], "trousers": []})
    assert not (rig["masks"]["near_arm"] & strip).any() and (rig["masks"]["body"] & strip).sum() == strip.sum()
    frames, info = C.render(rig, "normal", 12)
    bad, flags, nums = C.check_walk(frames, info, rig)
    assert bad == [] and flags == [] and nums["loose_max_px"] < 20


def test_a_far_hand_without_its_sleeve_turns_at_the_cuff_not_the_elbow(contact):
    """The far forearm turns about the elbow. When SAM gives the far arm only its hand (the sleeve stays with the body, as on
    SenseNova's Imani), the hand turned about the elbow swings away from the cuff: it turns about its own top end instead."""
    frame, joints, scores = contact
    far = C.build_rig(frame, joints, scores)["masks"]["far_arm"] & (np.asarray(frame)[..., 3] > 128)
    assert C.build_rig(frame, joints, scores)["geometry"]["far_pivot"] == joints["l_elbow"]   # a whole forearm: the elbow
    sam = {"hand": [far & (_along(joints, "l") > 1.0)], "trousers": []}
    rig = C.build_rig(frame, joints, scores, sam=sam)
    assert C._dist(rig["geometry"]["far_pivot"], joints["l_wrist"]) < 0.2 * C._dist(joints["l_elbow"], joints["l_wrist"])
    frames, info = C.render(rig, "normal", 12)
    assert C.check_walk(frames, info, rig)[1] == []
    rig["geometry"]["far_pivot"] = rig["geometry"]["far_elbow"]                   # as it was: the check sees the hand come apart
    frames, info = C.render(rig, "normal", 12)
    _, flags, nums = C.check_walk(frames, info, rig)
    assert nums["loose_max_px"] > C.MAX_LOOSE_PX and "come apart" in flags[0]


def test_a_whole_far_arm_swung_clear_of_the_body_turns_at_the_shoulder(contact):
    """SenseNova's Lorraine, run 4 (2026-12-03): her far arm swung forward clear of the body, the whole sleeve from the
    shoulder. Turned about the elbow, as a far forearm is, its top swung away from the shoulder and the arm hung in the air in
    5 of 24 frames (1,971 px)."""
    frame, joints, scores = contact
    sh, el, wr = joints["l_shoulder"], joints["l_elbow"], joints["l_wrist"]
    upper = C._dist(joints["r_shoulder"], joints["r_elbow"])
    sleeve = frame.copy()
    d = ImageDraw.Draw(sleeve)
    width = int(0.28 * upper)
    for a, b in ((sh, el), (el, wr)):
        d.line([tuple(a), tuple(b)], fill=PALETTE["shirt"] + (255,), width=width)
        d.ellipse([b[0] - width / 2, b[1] - width / 2, b[0] + width / 2, b[1] + width / 2], fill=PALETTE["shirt"] + (255,))
    arm = (np.minimum(C._seg_dist(sh, el), C._seg_dist(el, wr)) < 0.2 * upper) & (np.asarray(sleeve)[..., 3] > 128)
    assert C.build_rig(frame, joints, scores)["geometry"]["far_whole"] is False     # a forearm: the elbow, as before
    rig = C.build_rig(sleeve, joints, scores, sam={"sleeve": [arm], "trousers": []})
    assert rig["geometry"]["far_whole"] is True and C._dist(rig["geometry"]["far_pivot"], sh) < 0.3 * upper
    frames, info = C.render(rig, "normal", 12)
    bad, flags, nums = C.check_walk(frames, info, rig)
    assert bad == [] and flags == [] and nums["loose_max_px"] < 20
    rig["geometry"].update(far_whole=False, far_pivot=rig["geometry"]["far_elbow"])   # as it was: the arm comes off
    frames, info = C.render(rig, "normal", 12)
    bad, _, nums = C.check_walk(frames, info, rig)
    assert nums["loose_max_px"] > C.WHOLE_PIECE_PX and "comes apart" in bad[0]


def test_a_whole_far_arm_drawn_below_sdposes_shoulder_point_still_turns_at_the_shoulder(contact):
    """SenseNova's Lorraine, the drift re-check (2026-12-03): her whole far arm swung forward again, but drawn a little below
    SDPose's shoulder point (0.36 of the upper arm from it, the limit 0.35). Turned about the elbow it came off in 8 of 24 frames
    (1,988 px). Whole means it reaches the top 30% of the upper arm, wherever SDPose put the point; a forearm still does not."""
    frame, joints, scores = contact
    sh, el, wr = joints["l_shoulder"], joints["l_elbow"], joints["l_wrist"]
    upper = C._dist(joints["r_shoulder"], joints["r_elbow"])
    top = C._toward(sh, el, 0.6)                                    # the sleeve starts below the shoulder point
    sleeve = frame.copy()
    d = ImageDraw.Draw(sleeve)
    width = int(0.28 * upper)
    for a, b in ((top, el), (el, wr)):
        d.line([tuple(a), tuple(b)], fill=PALETTE["shirt"] + (255,), width=width)
        d.ellipse([b[0] - width / 2, b[1] - width / 2, b[0] + width / 2, b[1] + width / 2], fill=PALETTE["shirt"] + (255,))
    arm = (np.minimum(C._seg_dist(top, el), C._seg_dist(el, wr)) < 0.2 * upper) & (np.asarray(sleeve)[..., 3] > 128)
    assert np.hypot(C.XX - sh[0], C.YY - sh[1])[arm].min() > 0.35 * C._dist(sh, el)  # the old measure missed it
    rig = C.build_rig(sleeve, joints, scores, sam={"sleeve": [arm], "trousers": []})
    assert rig["geometry"]["far_whole"] is True and C._dist(rig["geometry"]["far_pivot"], top) < 0.3 * upper
    frames, info = C.render(rig, "normal", 12)
    bad, flags, nums = C.check_walk(frames, info, rig)
    assert bad == [] and flags == [] and nums["loose_max_px"] < 20
    assert C.build_rig(frame, joints, scores)["geometry"]["far_whole"] is False     # a forearm: the elbow, as before


def test_loose_px_counts_what_is_not_joined_to_the_largest_piece():
    solid = np.zeros((40, 40), bool)
    solid[5:30, 5:20] = True
    solid[10:14, 25:30] = True                               # a piece apart, 4 x 5
    solid[20:21, 20:25] = True                               # joined to the figure
    assert C.loose_px(solid) == 20 and C.loose_px(np.zeros((5, 5), bool)) == 0


def test_a_boot_with_a_heel_block_is_levelled_on_its_sole(contact):
    """SDPose's heel and toe points are not the sole: on SenseNova's Orin, levelled on them, his boot's heel block hung 7 px below
    the toe, so the boot stood on its heel corner alone. It is now turned on until heel and toe both rest on the floor."""
    frame, joints, scores = contact
    heel, toe = np.array(joints["r_heel"]), np.array(joints["r_big_toe"])
    u = (toe - heel) / np.linalg.norm(toe - heel)
    n = np.array([-u[1], u[0]]) * (1 if u[0] >= 0 else -1)                 # square to the sole, pointing down
    foot = C.build_rig(frame, joints, scores)["masks"]["foot"]
    ys, xs = np.where(foot)
    below, along = ((xs - heel[0]) * n[0] + (ys - heel[1]) * n[1]).max(), ((xs - heel[0]) * u[0] + (ys - heel[1]) * u[1]).min()
    block = [tuple(heel + u * a + n * b) for a, b in ((along + 2, below - 3), (along + 16, below - 3), (along + 16, below + 7),
                                                       (along + 2, below + 7))]
    heeled = frame.copy()
    ImageDraw.Draw(heeled).polygon(block, fill=PALETTE["shoes"] + (255,))
    g = C.build_rig(heeled, joints, scores)["geometry"]
    assert g["toe"][0] - g["heel"][0] > 50                                 # the flat of the sole runs from the heel block to the toe
    walk = C.cutout_walk(heeled, joints, scores, frames=12)
    assert walk["ok"] and walk["checks"]["foot_slide_px"] < 1.0


def test_cloth_under_the_hem_is_drawn_behind_the_legs(contact):
    """The lining: what the drawing has just under the body's hem, behind everything, so a thigh turned away from where it was
    drawn shows cloth there, not a slit of background (18 px by 3 on SenseNova's Orin)."""
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    lining = np.asarray(rig["lining"].convert("RGBA"))[..., 3] > 0
    body = rig["masks"]["body"]
    hem = np.where(body.any(0), C.CANVAS - 1 - np.argmax(body[::-1], 0), C.CANVAS)
    assert lining.any() and not (lining & body).any()
    assert (C.YY[lining] > hem[np.where(lining)[1]]).all()
    assert (C.YY[lining] <= hem[np.where(lining)[1]] + 0.15 * rig["geometry"]["thigh"]).all()


def test_sam_pieces_are_used_when_sam_finds_them(contact):
    frame, joints, scores = contact
    alpha = np.asarray(frame)[..., 3] > 128
    by_bones = C.build_rig(frame, joints, scores)["masks"]["leg"]
    seen = by_bones & (C.YY > joints["r_hip"][1] + 15)                    # SAM missed the top of the thigh
    rig = C.build_rig(frame, joints, scores, sam={"leg": [seen], "trousers": []})
    assert rig["masks"]["leg"].sum() == (seen & alpha).sum() < by_bones.sum()
    assert not (rig["masks"]["leg"] & ~seen).any()


def test_a_leg_that_cannot_be_cut_is_refused_not_drawn(contact):
    frame, joints, scores = contact
    sam = {"leg": [np.zeros((C.CANVAS, C.CANVAS), bool)]}
    shrunk = dict(joints, r_knee=joints["r_hip"], r_ankle=joints["r_hip"])
    result = C.cutout_walk(frame, shrunk, scores, sam=sam, frames=12)
    assert not result["ok"] and result["frames"] is None and result["reasons"]


def test_a_saved_rig_redraws_the_same_walk_without_sdpose_or_sam(contact):
    frame, joints, scores = contact
    rig = C.build_rig(frame, joints, scores)
    geometry, masks = C.save_rig(rig)
    again = C.load_rig(frame, geometry, masks)
    for name in C.MASK_BITS:
        assert (again["masks"][name] == rig["masks"][name]).all(), name
    a, _ = C.render(rig, "brisk", 12)
    b, _ = C.render(again, "brisk", 12)
    assert all((np.asarray(x) == np.asarray(y)).all() for x, y in zip(a, b))
    newer = geometry.replace('"version": 1', '"version": 2')
    with pytest.raises(C.CutoutError, match="newer"):
        C.load_rig(frame, newer, masks)


def test_enclosed_finds_holes_inside_a_shape_only():
    solid = np.zeros((40, 40), bool)
    solid[5:30, 5:30] = True
    solid[10:15, 10:15] = False                              # a hole
    solid[20:25, 0:12] = False                               # a notch open to the outside
    holes = C.enclosed(solid)
    assert holes.sum() == 25 and holes[12, 12] and not holes[22, 3]


def test_thin_seams_are_closed_and_real_spaces_are_kept():
    a = np.zeros((C.CANVAS, C.CANVAS, 4), np.uint8)
    a[100:300, 100:400] = (120, 80, 40, 255)
    a[150:250, 200:203] = 0                                  # a 3 px seam between two pieces
    a[150:250, 300:330] = 0                                  # a 30 px space (between an arm and the body)
    out = np.asarray(C.close_slivers(Image.fromarray(a, "RGBA"), seam_y=400))
    assert (out[150:250, 200:203, 3] == 255).all()
    assert tuple(out[200, 201, :3]) == (120, 80, 40)
    assert (out[150:250, 300:330, 3] == 0).all()


def test_pose_picture_and_sdpose_points_come_back_to_the_frame(contact):
    frame, joints, _ = contact
    picture, transform = C.pose_picture(frame)
    ox, oy, scale = transform
    assert picture.size == (768, 1024) and picture.mode == "RGB"
    person = {"pose_keypoints_2d": [[joints[n][0] * scale + ox, joints[n][1] * scale + oy, 0.8] for n in C.BODY_POINTS],
              "foot_keypoints_2d": [[joints[n][0] * scale + ox, joints[n][1] * scale + oy, 0.7] for n in C.FOOT_POINTS]}
    back, scores = C.joints_from_sdpose(person, transform)
    for name in C.BODY_POINTS + C.FOOT_POINTS:
        assert back[name] == pytest.approx(joints[name])
    assert scores["r_knee"] == 0.8 and scores["l_heel"] == 0.7
    # the drawing really is where the points say: the near ankle's pixel in the picture is the puppet's trouser colour
    ax, ay = joints["r_ankle"]
    assert np.abs(np.asarray(picture)[int(ay * scale + oy), int(ax * scale + ox)].astype(int) - PALETTE["trousers"]).max() < 30
    with pytest.raises(C.CutoutError, match="no "):
        C.joints_from_sdpose({"pose_keypoints_2d": person["pose_keypoints_2d"][:10]}, transform)


class FakeComfy:
    """ComfyUI with SAM 3.1: every word finds nothing except "leg", whose mask is `leg_box` in the SDPose picture."""

    def __init__(self, leg_box):
        self.leg_box, self.graphs, self.uploads = leg_box, [], []

    def upload_image(self, png, name):
        self.uploads.append(name)
        return name

    def run_entry(self, graph, cancel=None, timeout=None):
        self.graphs.append(graph)
        return {"outputs": {"6": {"images": [{"filename": graph["3"]["inputs"]["text"] + ".png", "type": "temp"}]}}}

    def fetch_image(self, filename, subfolder="", image_type="temp"):
        m = Image.new("L", (768, 1024))
        if filename == "leg.png":
            ImageDraw.Draw(m).rectangle(self.leg_box, fill=255)
        buf = io.BytesIO()
        m.save(buf, "PNG")
        return buf.getvalue()


def test_detect_reads_sdpose_and_sam_and_the_walk_follows(contact, monkeypatch):
    """A run whose joints come from a stand-in SDPose that returns the puppet's points, and SAM's masks from a stand-in
    ComfyUI: the points and masks land back on the aligned frame, and the walk is made from them."""
    from npcgen import hairmask, posekeys
    frame, joints, _ = contact
    _, (ox, oy, scale) = C.pose_picture(frame)

    def fake_detect(comfy, pictures, npc_id, cancel=None):
        assert list(pictures) == ["contact"] and pictures["contact"].size == (768, 1024)
        return {"contact": {"pose_keypoints_2d": [[joints[n][0] * scale + ox, joints[n][1] * scale + oy, 0.9] for n in C.BODY_POINTS],
                            "foot_keypoints_2d": [[joints[n][0] * scale + ox, joints[n][1] * scale + oy, 0.9] for n in C.FOOT_POINTS]}}
    monkeypatch.setattr(posekeys, "detect", fake_detect)
    monkeypatch.setattr(hairmask, "availability", lambda comfy: {"model": "sam3.1", "missing": []})
    box = (100, 120, 140, 200)                                   # frame coordinates of the "leg" SAM finds
    comfy = FakeComfy([box[0] * scale + ox, box[1] * scale + oy, box[2] * scale + ox - 1, box[3] * scale + oy - 1])
    got, scores, sam = C.detect(comfy, frame, "npc-1")
    for name in joints:
        assert got[name] == pytest.approx(joints[name])
    assert [g["4"]["inputs"]["individual_masks"] for g in comfy.graphs] == [True] * len(C.SAM_WORDS)
    assert [g["3"]["inputs"]["text"] for g in comfy.graphs] == list(C.SAM_WORDS)
    assert comfy.uploads == ["npc-1_cutout.png"]
    assert all(sam[w] == [] for w in C.SAM_WORDS if w != "leg")   # nothing found: an empty list, not an empty mask
    (leg,) = sam["leg"]
    ys, xs = np.where(leg)
    assert (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) == pytest.approx(box, abs=1)
    # with SAM 3.1 missing, the pieces come from the joints alone and the walk is still made
    monkeypatch.setattr(hairmask, "availability", lambda comfy: {"model": None, "missing": ["SAM"]})
    comfy = FakeComfy(None)
    got, scores, sam = C.detect(comfy, frame, "npc-1")
    assert comfy.graphs == [] and all(v == [] for v in sam.values())
    result = C.cutout_walk(frame, got, scores, sam, frames=12)
    assert result["ok"], result["reasons"]


def test_the_lean_and_swing_keep_the_head_steady(walk):
    """The body only bobs and leans a little: the top of the head moves less than the step's bob allows."""
    tops = [int(np.where((np.asarray(f)[..., 3] > 128).any(1))[0].min()) for f in walk["frames"]]
    assert max(tops) - min(tops) <= math.ceil(C.GAITS["normal"]["rise"] * C.FIGURE_H) + 2
