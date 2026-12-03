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
