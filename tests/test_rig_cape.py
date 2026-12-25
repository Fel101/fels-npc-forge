"""Capes and painted hands in the rig (npcgen/blender/rig_humanoid.py, rig_keypoints.py), tested outside Blender on made-up figures.

Corwin Mossgrove (a long cape, 2026-12-24): the rig cut 2,022 faces. His cape came apart along both hands, and one hand came off."""
import importlib.util
import pathlib
import sys
import types
from unittest import mock

import numpy as np
import pytest

BLENDER = pathlib.Path(__file__).resolve().parents[1] / "npcgen" / "blender"
H = 1.7
# shoulder, elbow, wrist, middle knuckle, lowest finger: an arm held 35 degrees out, as (x, y, z)
ARM = np.array([[0.17, -0.02, 1.30], [0.30, -0.02, 1.08], [0.43, -0.08, 0.92], [0.48, -0.11, 0.86], [0.50, -0.11, 0.78]])
ARMPIT = 1.20


class Vector:
    """The little of mathutils.Vector that rig_keypoints.py uses."""

    def __init__(self, v):
        self.v = np.array(v, dtype=float)

    x, z = (property(lambda self, i=i: float(self.v[i])) for i in (0, 2))
    y = property(lambda self: float(self.v[1]), lambda self, value: self.v.__setitem__(1, value))
    length = property(lambda self: float(np.linalg.norm(self.v)))

    def __len__(self):
        return 3

    def __getitem__(self, i):
        return float(self.v[i])

    def __add__(self, o):
        return Vector(self.v + o.v)

    def __sub__(self, o):
        return Vector(self.v - o.v)

    def __mul__(self, k):
        return Vector(self.v * k)

    def dot(self, o):
        return float(self.v @ o.v)

    def normalize(self):
        self.v = self.v / np.linalg.norm(self.v)


@pytest.fixture
def scripts():
    """(rig_humanoid, rig_keypoints), imported with stand-ins for Blender's modules."""
    stand_ins = {name: mock.MagicMock() for name in ("bpy", "bmesh", "mathutils.bvhtree")}
    stand_ins["mathutils"] = types.SimpleNamespace(Vector=Vector, Matrix=mock.MagicMock(), Quaternion=mock.MagicMock())
    saved_path = list(sys.path)
    with mock.patch.dict(sys.modules, stand_ins):
        sys.modules.pop("rig_keypoints", None)
        spec = importlib.util.spec_from_file_location("rig_humanoid_cape_test", BLENDER / "rig_humanoid.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module, module.rk
    sys.path[:] = saved_path


def tube(line, radius):
    """Points on a tube of this radius around a line of joints, about 1 cm apart."""
    out = []
    for a, b in zip(line, line[1:]):
        for t in np.linspace(0, 1, 25):
            for angle in np.linspace(0, 2 * np.pi, 24, endpoint=False):
                out.append(a + (b - a) * t + radius * np.array([np.cos(angle), np.sin(angle), 0]))
    return np.array(out)


def torso():
    z, angle = np.meshgrid(np.arange(0.0, 1.45, 0.01), np.linspace(0, 2 * np.pi, 90, endpoint=False))
    return np.c_[0.16 * np.cos(angle.ravel()), 0.10 * np.sin(angle.ravel()), z.ravel()]


def cape(half_width=lambda z: 0.33 - 0.08 * max(0.0, z - 0.9) / 0.4, depth=0.13):
    """A sheet hanging behind the back and both arms, from the shoulders to below the knees."""
    return np.array([[x, depth, z] for z in np.arange(0.40, 1.35, 0.01) for x in np.arange(-half_width(z), half_width(z), 0.01)])


def body(*more):
    return np.vstack([torso(), tube(ARM, 0.05), tube(ARM * [-1, 1, 1], 0.05), *more])


def behind(rig, co, sign=1, line=ARM, **more):
    return rig.ClothBehind(co, line * [sign, 1, 1], sign, ARMPIT, H, **more)


def test_a_back_and_two_arms_are_no_cape(scripts):
    rig, _ = scripts
    assert not behind(rig, body(), 1).is_cape() and not behind(rig, body(), -1).is_cape()


@pytest.mark.parametrize("joined_down_to", [1.20, 1.05])
def test_a_wide_sleeve_is_no_cape(scripts, joined_down_to):
    """It hangs behind its arm as a cape does. A robe's sleeve also joins the robe's back under the armpit, but not lower down."""
    rig, _ = scripts
    sleeve = np.array([[x, y, z] for z in np.arange(0.80, 1.20, 0.01) for x in np.arange(0.27, 0.42, 0.01) for y in (-0.10, 0.10)])
    joined = np.array([[x, 0.10, z] for z in np.arange(joined_down_to, 1.21, 0.01) for x in np.arange(0, 0.42, 0.01)])
    assert not behind(rig, body(sleeve, joined)).is_cape()


def test_wide_hips_behind_the_wrists_are_no_cape(scripts):
    """Ximena, whose hands rest against her hips: her elbows were moved as if she wore a cape."""
    rig, _ = scripts
    hips = np.array([[x, 0.10, z] for z in np.arange(0.5, 1.05, 0.01) for x in np.arange(-0.45, 0.45, 0.01)])
    assert not behind(rig, body(hips)).is_cape()


def test_a_cape_is_found_on_a_coarse_mesh_by_its_edges(scripts):
    """Corwin's cleaned-up cape had one 2 cm row without a single vertex, and the left half of it was not found."""
    rig, _ = scripts
    cloth = cape()
    assert behind(rig, body(cloth), 1).is_cape() and behind(rig, body(cloth), -1).is_cape()
    one_row = cloth[~((cloth[:, 2] > 1.139) & (cloth[:, 2] < 1.161))]
    assert behind(rig, body(one_row)).is_cape()
    hole = body(cloth[~((cloth[:, 2] > 1.08) & (cloth[:, 2] < 1.17))])                # no vertices for 9 cm
    assert not behind(rig, hole).is_cape() and behind(rig, hole, between=cloth).is_cape()


@pytest.mark.parametrize("sign", [1, -1])
def test_a_cape_lets_go_of_the_arm_and_the_arm_keeps_itself(scripts, sign):
    rig, _ = scripts
    cloth = cape()
    co = body(cloth)
    keep = behind(rig, co, sign).keep(co)
    sheet, own = keep[-len(cloth):], sign * cloth[:, 0] > 0
    assert (sheet[own & (cloth[:, 2] < 0.72)] == 0).all()                     # below the hand no cloth follows it
    behind_the_back = (cloth[:, 2] < 1.0) & (np.abs(cloth[:, 0]) < 0.1)
    assert (sheet[behind_the_back] < 0.05).all()
    top = (cloth[:, 2] > 1.18) & (cloth[:, 2] < ARMPIT)
    assert (sheet[top] > 0.9).all()                                           # at the armpit it still follows the shoulder
    first = len(torso()) + (0 if sign > 0 else len(tube(ARM, 0.05)))
    arm, points = keep[first:first + len(tube(ARM, 0.05))], tube(ARM * [sign, 1, 1], 0.05)
    judged = ~np.isnan(arm) & (points[:, 2] > 0.74)
    assert judged.any() and (arm[judged] == 1).all()


def test_a_capes_cloth_lets_go_gradually(scripts):
    """The rig cuts a face whose corners differ by more than half a weight; a cleaned-up cape's faces are 1.5 cm long."""
    rig, _ = scripts
    cloth = cape(depth=0.08)
    co = body(cloth)
    keep = behind(rig, co).keep(co)[-len(cloth):]
    at = {(round(x * 100), round(z * 100)): k for (x, _y, z), k in zip(cloth, keep) if x > 0.005}
    steps = [abs(k - at[x + 1, z]) for (x, z), k in at.items() if (x + 1, z) in at] + [abs(k - at[x, z + 1]) for (x, z), k in at.items() if (x, z + 1) in at]
    assert len(steps) > 1000 and np.nanmax(steps) < 0.25


def test_only_arms_with_a_cape_behind_them_get_its_rule(scripts):
    rig, _ = scripts
    J = {f"{bone}_{side}": Vector(p * [sign, 1, 1]) for side, sign in (("l", 1), ("r", -1)) for bone, p in zip(("upperarm", "lowerarm", "hand", "hand_end"), ARM)}
    tracks = {"l": (0, [(1.2, 0.2, 0.1), (0.78, 0.5, 0.1)]), "r": (0, [(1.2, -0.2, 0.1)])}
    assert rig.arm_lines(J, tracks, ()) == {}
    lines = rig.arm_lines(J, tracks, ["l"])
    assert list(lines) == ["l"] and lines["l"][-1].tolist() == [0.5, ARM[3][1], 0.78]       # down to the lowest finger


def test_the_armpit_a_cape_hides_is_placed_from_the_shoulder(scripts):
    rig, _ = scripts
    assert rig.caped_armpit(ARM, 1.19, H) == 1.19                             # where the outline found it
    for wrong in (0.929, 1.447):                                              # Corwin's: at his belt, and above his shoulder
        assert rig.caped_armpit(ARM, wrong, H) == pytest.approx(1.30 - 0.06 * H)


def test_the_soft_edge_of_a_cape_is_not_cut_but_a_welded_hand_is(scripts):
    rig, _ = scripts
    group = types.SimpleNamespace(index=0, name="hand_l")
    weights = [0.0, 0.9, 0.9, 0.0, 0.9, 0.9]                                  # one face of cape, one that joins a hand to it
    vertices = [types.SimpleNamespace(index=i, groups=[types.SimpleNamespace(group=0, weight=w)], co=Vector((0, 0, 0.5))) for i, w in enumerate(weights)]
    faces = [types.SimpleNamespace(verts=vertices[:3]), types.SimpleNamespace(verts=vertices[3:])]
    mesh = types.SimpleNamespace(vertex_groups=[group], data=mock.MagicMock(vertices=vertices))
    rig.bmesh.new.return_value = mock.MagicMock(faces=faces)
    outline, tracks = types.SimpleNamespace(z=lambda row: 1.2), {"l": (0, []), "r": (0, [])}
    soft = np.array([True, True, True, True, False, False])
    assert rig.cut_arm_bridges(mesh, outline, tracks, soft) == 1
    assert rig.bmesh.ops.delete.call_args.kwargs["geom"] == [faces[1]]
    assert rig.cut_arm_bridges(mesh, outline, tracks) == 2                    # without a cape: as before


def seen(scripts, lower):
    """Keypoints of a figure whose side views show the hands `lower` metres below where the front view shows them."""
    _, rk = scripts
    size, px = (1536, 2048), 1.9 / 2048
    cams = {name: {"size": size, "px": px, "centre": (0, 0, 0.85), "forward": f, "right": r, "up": (0, 0, 1)}
            for name, f, r in (("front", (0, 1, 0), (1, 0, 0)), ("left", (-1, 0, 0), (0, 1, 0)), ("right", (1, 0, 0), (0, -1, 0)))}
    co = np.vstack([body(cape()), [[0, 0, 1.7]]])
    views = {}
    for name, cam in cams.items():
        view, drop = rk.View(cam), 0.0 if name == "front" else lower
        points = {}
        for side, sign in (("l", 1), ("r", -1)):
            hand = [ARM[2] + (ARM[4] - ARM[2]) * i / 20 for i in range(21)]
            points[f"hand_{side}"] = [[*view.pixel((sign * x, y, z - drop)), 0.9] for x, y, z in hand]
        joints = np.zeros((18, 3))
        for side, sign in (("l", 1), ("r", -1)):
            for joint, (x, y, z) in (("elbow", ARM[1]), ("wrist", ARM[2])):
                joints[rk.BODY[f"{joint}_{side}"]] = [*view.pixel((sign * x, y, z - (drop if joint == "wrist" else 0))), 0.9]
        points["body"] = joints.tolist()
        views[name] = points
    with mock.patch.object(rk, "_depsgraph", mock.MagicMock()):
        return rk.Keypoints({"cams": cams, "views": views}, None, co, lambda x, z, r: 0.0)


@pytest.mark.parametrize("side, sign", [("l", 1), ("r", -1)])
def test_a_hand_painted_on_the_clothes_is_not_taken_for_the_hand(scripts, side, sign):
    """The clean-up paints from side pictures whose arms hang straight down. SDPose chose the painted hands in both side views, with
    scores of 0.92 and 0.61, so the points went on to his cape, 20 cm from his hands."""
    k = seen(scripts, lower=0.10)
    assert k.seen_elsewhere(side)
    points = np.array([list(p) for p, _score in k.hand(side)])
    real = np.array([ARM[2] + (ARM[4] - ARM[2]) * i / 20 for i in range(21)]) * [sign, 1, 1]
    assert np.abs(points[:, [0, 2]] - real[:, [0, 2]]).max() < 0.01           # across and height: the front view's
    assert np.median(np.abs(points[:, 1] - real[:, 1])) < 0.02                # depth: the middle of the hand
    assert points[:, 1].max() < 0                                             # and never the cape's (0.13)
    wrist, score = k.body(f"wrist_{side}", side)
    assert wrist.z == pytest.approx(ARM[2][2], abs=0.002) and score == pytest.approx(0.9)


def test_an_elbow_in_front_of_a_cape_is_in_the_arm_not_halfway_to_the_cape(scripts):
    """Whether it is a cape is decided here, once: asked again after the elbow got its slight bend, the answer changed for one
    of Corwin's arms, and a wave dragged that half of his cape along."""
    rig, _ = scripts
    for cloth, is_cape, depth in ((cape(), True, ARM[1][1]), (np.zeros((0, 3)), False, 0.055)):      # 0.055: where body() had put it
        k = seen(scripts, lower=0.0)
        k.co = np.vstack([body(cloth), [[0, 0, 1.7]]])
        J = {name: Vector(p) for name, p in zip(("upperarm_l", "lowerarm_l", "hand_l"), ARM * [1, 0, 1] + [0, 0.055, 0])}
        J["upperarm_l"].y = ARM[0][1]
        assert rig.arm_before_cape(k, J, "l", 0.929, k.co, H) is is_cape
        assert J["lowerarm_l"].y == pytest.approx(depth, abs=0.015)


def test_views_that_agree_are_used_as_before(scripts):
    """Front and side views differ by 5 to 14 mm on ordinary models (five measured, 2026-09-26)."""
    k = seen(scripts, lower=0.014)
    assert not k.seen_elsewhere("l") and not k.seen_elsewhere("r")
    with mock.patch.object(k, "hand_from_front", side_effect=AssertionError("the side view was fine")):
        k.hand("l")
    assert k.body("wrist_l", "l")[0].z == pytest.approx(ARM[2][2] - 0.007, abs=0.002)
