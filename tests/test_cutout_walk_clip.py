"""The cut-out walk as one of Forge's clips (walk_cutout): the request, the job's steps, the engine that draws walks, the facing
check its step drawing must pass, the Animator's one drawing, the assembly, its refusals, and a new gait drawn again without
ComfyUI. The drawing is Forge's own pose puppet (see test_cutout_walk.py), so its joints are known exactly."""
import copy
import io
import threading
import types

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import anim, config, cutout_walk as C, engines, media, pose, posekeys, roll, service
from npcgen.comfy import ComfyError, DEFAULT_MODELS
from npcgen.jobs import DEFAULT_OPTIONS, Jobs
from npcgen.library import Library
from test_cutout_walk import PALETTE, puppet

MAGENTA = (255, 0, 255)


@pytest.fixture(scope="module")
def data():
    return roll.load_data()


def png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def on_magenta(frame):
    """An RGBA cut-out as a drawing on the flat backdrop the sprite pipeline keys out."""
    page = Image.new("RGB", frame.size, MAGENTA)
    page.paste(frame.convert("RGB"), mask=frame.getchannel("A"))
    return page


# ---- the request and the job ---------------------------------------------------------------------------------------------
def test_the_clip_is_a_rigged_side_walk_drawn_from_the_walks_step(data):
    clip = data["animations"]["clips"]["walk_cutout"]
    assert clip["kind"] == "rigged" and clip["views"] == ["side"] and clip["draws_from"] == "walk"
    assert anim.frame_counts(clip) == list(C.FRAME_COUNTS) and clip["default_frames"] == 24
    assert clip["gaits"] == list(C.GAITS) and clip["default_gait"] == "normal"
    assert pose.cycle("side", 4)[0][0] == "contact_a"                  # frame 0 of the walk it draws from is the step it cuts up
    assert data["animations"]["clips"]["walk"]["walk_model"] is True


def test_a_request_for_the_cut_out_walk_alone_gets_side_views_24_frames_and_the_normal_gait(data):
    alone = service.clean_animations({"clips": ["walk_cutout"]}, data)
    assert alone["dirs"] == ["left", "right"] and alone["clip_frames"] == {"walk_cutout": 24} and alone["gait"] == "normal"
    assert alone["kinds"] == {"walk_cutout": "rigged"} and alone["clip_dirs"] == {"walk_cutout": ["right"]}
    asked = service.clean_animations({"clips": ["walk_cutout"], "frames": 16, "gait": "old", "dirs": ["right"]}, data)
    assert asked["clip_frames"] == {"walk_cutout": 16} and asked["gait"] == "old" and asked["dirs"] == ["right"]


def test_with_the_ai_walk_each_clip_keeps_its_own_frame_count(data):
    both = service.clean_animations({"clips": ["walk", "walk_cutout"], "frames": 8}, data)
    assert both["frames"] == 8 and both["clip_frames"] == {"walk_cutout": 24}
    assert both["dirs"] == ["down", "left", "right", "up"]             # the AI walk takes all four; the cut-out walk the sides
    own = service.clean_animations({"clips": ["walk", "walk_cutout"], "frames": 4, "clip_frames": {"walk_cutout": 16}}, data)
    assert own["frames"] == 4 and own["clip_frames"] == {"walk_cutout": 16}  # (the page asks for both walks this way)
    alone = service.clean_animations({"clips": ["walk_cutout"], "frames": 4, "clip_frames": {"walk_cutout": 32}}, data)
    assert alone["clip_frames"] == {"walk_cutout": 32}                 # its own count wins over the AI walk's 4


@pytest.mark.parametrize("bad, message", [
    ({"clips": ["walk_cutout"], "frames": 20}, r"no 20-frame version \(available: 12, 16, 24, 32\)"),
    ({"clips": ["walk_cutout"], "gait": "skip"}, "Unknown gait 'skip': normal, old, brisk"),
    ({"clips": ["walk_cutout"], "dirs": ["down"]}, "side views only .* cannot be made for down: make the AI walk"),
    ({"clips": ["walk_cutout"], "dirs": ["up", "right"]}, "cannot be made for up"),
    ({"clips": ["walk_cutout", "idle"], "dirs": ["down"]}, "cannot be made for down"),
    ({"clips": ["walk_cutout"], "clip_frames": {"walk_cutout": 20}}, r"no 20-frame version"),
    ({"clips": ["walk_cutout"], "clip_frames": {"walk_cutout": True}}, r"no True-frame version"),
    ({"clips": ["walk_cutout"], "clip_frames": 16}, "clip_frames must be an object"),
    ({"clips": ["walk"], "clip_frames": {"walk": 8}}, "clip_frames is for the cut-out walk when it is in clips, not for walk"),
])
def test_a_front_view_or_an_unknown_gait_or_frame_count_is_refused_in_plain_words(data, bad, message):
    with pytest.raises(ValueError, match=message):
        service.clean_animations(bad, data)


def test_the_job_draws_the_right_view_and_one_step_then_assembles(data):
    request = service.clean_assets({"animations": {"clips": ["walk_cutout"]}}, data)
    steps = Jobs.plan({"assets": {"sprite": {}}}, request)
    assert [(s["kind"], s["key"]) for s in steps] == [("view", "right"), ("anim", "walk_cutout:right"), ("assemble", "walk_cutout")]
    assert steps[1]["label"] == "Cut-out walk: the step drawing (right)"
    mixed = Jobs.plan({"assets": {"sprite": {}}}, service.clean_assets({"animations": {"clips": ["walk", "walk_cutout"], "dirs": ["down", "left"],
                                                                                       "mirror_left": False}}, data))
    assert [(s["kind"], s["key"]) for s in mixed] == [
        ("view", "left"), ("view", "right"), ("anim", "walk:down"), ("anim", "walk:left"), ("assemble", "walk"),
        ("anim", "walk_cutout:right"), ("assemble", "walk_cutout")]


# ---- the engine that draws walks -----------------------------------------------------------------------------------------
class StatsComfy:
    """Enough of ComfyUI for engines.walk_engine: which model files it has and how big its card is."""

    def __init__(self, files, card_gb, name):
        self.base, self.files, self.card = name, files, card_gb * 1024 * 2 ** 20

    def get_json(self, path, timeout=30):
        if path == "/system_stats":
            return {"devices": [{"vram_total": self.card, "vram_free": self.card}], "system": {"ram_free": 60000 * 2 ** 20}}
        return self.files.get(path.rsplit("/", 1)[1], [])


def test_walks_are_drawn_with_sensenova_when_it_can_run_here_else_with_the_edit_model():
    have = {}
    for folder, name in engines.engine_files(engines.EDIT_ENGINES["sensenova"]):
        have.setdefault(folder, []).append(name)
    assert engines.walk_engine(StatsComfy(have, 32, "walk-32"), "auto", "qwen2511") == "sensenova"
    assert engines.walk_engine(StatsComfy({}, 32, "walk-none"), "auto", "qwen2511") == "qwen2511"     # not installed
    assert engines.walk_engine(StatsComfy(have, 12, "walk-12"), "auto", "moss") == "moss"            # the card is too small for it
    assert engines.walk_engine(types.SimpleNamespace(base="walk-down"), "auto", "qwen2511") == "qwen2511"   # ComfyUI could not say
    assert engines.walk_engine(StatsComfy(have, 32, "walk-chosen"), "ming", "qwen2511") == "ming"     # a named engine is that engine


def test_the_walk_model_option_is_auto_unless_an_edit_engine_is_named():
    assert DEFAULT_OPTIONS["walk_model"] == "auto"
    assert service.clean_options({}, config.DEFAULTS)["walk_model"] == "auto"
    assert service.clean_options({"walk_model": "qwen2511"}, config.DEFAULTS)["walk_model"] == "qwen2511"
    with pytest.raises(ValueError, match="walk_model: 'qwen2512' is an image engine"):
        service.clean_options({"walk_model": "qwen2512"}, config.DEFAULTS)
    with pytest.raises(ValueError, match="walk_model: unknown edit engine"):
        service.clean_options({"walk_model": "nope"}, config.DEFAULTS)


def test_the_command_line_takes_a_gait_a_walk_model_and_redraws_with_another_gait(data):
    from npcgen import cli
    parser = cli.build_parser(data)
    plain = parser.parse_args(["generate", "--animations", "walk_cutout"])
    assert (plain.frames, plain.dirs, plain.gait, plain.walk_model) == (None, None, None, None)
    asked = service.clean_assets({"animations": {"clips": plain.animations, "dirs": plain.dirs, "frames": plain.frames, "gait": plain.gait}}, data)
    assert asked["animations"]["clip_frames"] == {"walk_cutout": 24} and asked["animations"]["dirs"] == ["left", "right"]
    named = parser.parse_args(["generate", "--animations", "walk_cutout", "--gait", "old", "--frames", "16", "--walk-model", "qwen2511"])
    assert (named.gait, named.frames, named.walk_model) == ("old", 16, "qwen2511")
    again = parser.parse_args(["reassemble", "orin", "--clip", "walk_cutout", "--gait", "brisk", "--frames", "32"])
    assert (again.gait, again.frames) == ("brisk", 32)


# ---- the facing check its step drawing must pass -------------------------------------------------------------------------
def side_figure(swing):
    """A side view 400 px high with a torso as deep as a real character's: the arms hang (swing 0) or reach forward and back to
    the waist (swing 1), as in a walking drawing."""
    im = Image.new("RGBA", (400, 480), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    top, cx = 40, 200
    d.ellipse([cx - 30, top, cx + 30, top + 60], fill=PALETTE["skin"] + (255,))
    d.rectangle([cx - 35, top + 70, cx + 35, top + 220], fill=PALETTE["shirt"] + (255,))
    d.rectangle([cx - 30, top + 220, cx + 30, top + 400], fill=PALETTE["trousers"] + (255,))
    for hand in ((cx - 70 * swing, top + 200), (cx + 70 * swing, top + 200)):
        d.line([(cx, top + 80), hand], fill=PALETTE["shirt"] + (255,), width=24)
    return im


def test_a_side_step_with_a_real_arm_swing_is_not_taken_for_a_figure_facing_the_camera():
    """Measured (2026-12-03): the chest band caught the swinging hands, so 11 good side-view steps were refused as facing the camera,
    most of them SenseNova's. The shoulders, above the swing, tell a turn from a swing."""
    walking, standing = side_figure(1), side_figure(0)
    m, c = anim._alpha_mask(walking), anim._alpha_mask(standing)
    assert anim.torso_width(m) / anim.torso_width(c) > anim.FACING_LIMITS[0]                # the old measure: refused
    guide = puppet()[0]
    assert anim.guided_score(walking, guide.convert("RGB"), "side", standing)[1]["facing"]   # the shoulders: a side view


# ---- the Animator: one drawing, the assembly, a redraw without ComfyUI -----------------------------------------------------
class FakeComfy:
    """Draws every edit as the contact-pose puppet on magenta, and has SDPose installed (`sdpose=False`: it has not)."""
    models = DEFAULT_MODELS

    def __init__(self, drawing, sdpose=True):
        self.drawing, self.sdpose, self.files, self.graphs = drawing, sdpose, {}, []
        self.base = f"fake-{id(self)}"

    def upload_image(self, data, filename):
        name = f"npc_generator/{filename} [temp]"
        self.files[name] = data
        return name

    def run(self, graph, cancel=None):
        self.graphs.append(graph)
        return png(self.drawing)

    def get_json(self, path, timeout=30):
        if path == "/models/checkpoints":
            return [posekeys.CHECKPOINT] if self.sdpose else []
        if path.startswith("/object_info/"):
            node = path.rsplit("/", 1)[1]
            return {node: {}}
        return []


class NoComfy:
    def __getattr__(self, name):
        raise AssertionError(f"ComfyUI was asked for {name}")


def ready_for_a_walk(lib, npc_id, monkeypatch):
    """Give a character the sprite and side view a walk starts from (the puppet on magenta), and a stand-in SDPose that finds the
    puppet's joints wherever the assembly put the figure. Returns (the drawing, the frames SDPose was shown, the joints it is to be
    unsure of)."""
    frame, joints, scores = puppet()
    drawing = on_magenta(frame)
    lib.write_asset(npc_id, "sprite_raw.png", png(drawing))
    lib.write_asset(npc_id, "sprite.png", png(drawing))
    lib.write_asset(npc_id, "animations/views/right.png", png(drawing))
    lib.update(npc_id, lambda n: n["assets"].update(
        sprite={"file": "sprite.png", "raw": "sprite_raw.png", "key": "magenta", "created": "t"},
        animation_views={"right": {"file": "animations/views/right.png", "size": [512, 512]}}))
    seen, unsure = [], set()

    def fake_detect(comfy, aligned, npc_id, cancel=None, words=C.SAM_WORDS):
        """SDPose's points of the puppet, moved to where the assembly put the figure on the canvas."""
        seen.append(aligned)
        a, p = anim.figure_box(aligned), anim.figure_box(frame)
        dx, dy = a[0] - p[0], a[3] - p[3]
        return ({k: (x + dx, y + dy) for k, (x, y) in joints.items()}, {k: s for k, s in scores.items() if k not in unsure},
                {w: [] for w in words})
    monkeypatch.setattr(C, "detect", fake_detect)
    return drawing, seen, unsure


def make_walk(lib, npc_id, data, monkeypatch, **request):
    """A finished cut-out walk for the character, made as its job makes it, with the stand-ins above."""
    drawing, _, _ = ready_for_a_walk(lib, npc_id, monkeypatch)
    animator = anim.Animator(FakeComfy(drawing), lib, copy.deepcopy(config.DEFAULTS))
    job = types.SimpleNamespace(npc_id=npc_id, cancel=threading.Event(), cache={}, touch=lambda: None, options={
        "quality": "draft", "animations": service.clean_animations({"clips": ["walk_cutout"], **request}, data)})
    animator.make_direction(job, {}, lib.get(npc_id), data, "walk_cutout", "right", 100)
    animator.assemble(job, lib.get(npc_id), data, "walk_cutout")
    return lib.get(npc_id)["assets"]["animations"]["walk_cutout"]


@pytest.fixture()
def world(tmp_path, data, monkeypatch):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "modern", "style": "semi_real", "seed": 5, "freeform": False,
                      "profile": {"first_name": "Orin", "last_name": "Test", "age": 60, "gender": "male", "occupation": "map seller"},
                      "appearance": {"outfit": "a green shirt and dark trousers", "hair": "grey short hair"}})
    drawing, seen, unsure = ready_for_a_walk(lib, npc["id"], monkeypatch)

    def make(sdpose=True, frames=24, gait="normal", dirs=("left", "right")):
        fake = FakeComfy(drawing, sdpose)
        animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
        job = types.SimpleNamespace(npc_id=npc["id"], cancel=threading.Event(), cache={}, touch=lambda: None,
                                    options={"quality": "draft", "animations": service.clean_animations(
                                        {"clips": ["walk_cutout"], "frames": frames, "gait": gait, "dirs": list(dirs)}, data)})
        return fake, animator, job
    return types.SimpleNamespace(lib=lib, npc_id=npc["id"], make=make, seen=seen, unsure=unsure)


def made(world, data, **kw):
    fake, animator, job = world.make(**kw)
    animator.make_direction(job, {}, world.lib.get(world.npc_id), data, "walk_cutout", "right", 100)
    animator.assemble(job, world.lib.get(world.npc_id), data, "walk_cutout")
    return fake, animator, world.lib.get(world.npc_id)["assets"]["animations"]["walk_cutout"]


def test_the_step_is_drawn_once_from_the_walks_contact_puppet(world, data):
    fake, animator, job = world.make()
    animator.make_direction(job, {}, world.lib.get(world.npc_id), data, "walk_cutout", "right", 100)
    assert len(fake.graphs) == 1                                               # one drawing: it came out right the first time
    assert "puppet_right_0" in fake.graphs[0]["20"]["inputs"]["image"]
    info = world.lib.get(world.npc_id)["assets"]["animations"]["walk_cutout"]["directions"]["right"]
    assert info["raw"] == ["animations/walk_cutout/raw/right_0.png"] and info["frames"] == 1 and info["pose"] == "contact_a"
    assert info["scores"][0]["ok"] and info["guided"] is True


def test_the_walk_is_made_from_the_step_and_keeps_its_engine_gait_and_motion(world, data):
    _, _, meta = made(world, data)
    assert meta["kind"] == "rigged" and meta["frames"] == 24 and meta["gait"] == "normal" and meta["order"] == ["left", "right"]
    assert meta["fps"] == round(24 / C.GAITS["normal"]["loop"], 2) and meta["mirrored"] == {"left": "right"}
    assert meta["motion"]["distance_per_loop"] > 100 and meta["motion"]["loop_seconds"] == C.GAITS["normal"]["loop"]
    assert meta["motion"]["canvas"] == 512 and meta["motion"]["baseline"] == 480            # where the feet stand, for the page and a game
    report = meta["report"]["directions"]["right"]
    assert meta["report"]["ok"] and report["foot_slide_px"] <= 1.0 and report["max_overreach_px"] <= 0.0 and report["gaps_max_px"] == 0
    assert report["leg_variation"] > anim.STATIC_LEG_VARIATION and report["head_stability"] > anim.HEAD_DRIFT_LIMIT
    assert len(meta["files"]["right"]) == len(meta["files"]["left"]) == 24
    built_in = engines.EDIT_ENGINES["moss"]["label"]
    assert meta["engines"] == {"left": [built_in], "right": [built_in]}
    assert media.source_models(world.lib.read_asset(world.npc_id, meta["files"]["right"][5])) == [built_in]
    right = np.asarray(Image.open(world.lib.resolve(world.npc_id, meta["files"]["right"][3])))
    left = np.asarray(Image.open(world.lib.resolve(world.npc_id, meta["files"]["left"][3])))
    assert (left == right[:, ::-1]).all()
    bottoms = [anim.figure_box(Image.open(world.lib.resolve(world.npc_id, rel)).convert("RGBA"))[3] for rel in meta["files"]["right"]]
    assert bottoms[0] == anim.BASELINE and max(bottoms) <= anim.BASELINE + 1  # on every other clip's ground line (a rolling foot's
                                                                               # soft edge may reach one row lower)
    rig = meta["rig"]
    assert media.source_models(world.lib.read_asset(world.npc_id, rig["masks"])) == ["SAM 3.1"]
    assert rig["sam"] == [] and rig["scores"]["r_knee"] == 0.9                 # no SAM pieces here: cut by the joints


def test_a_new_gait_and_frame_count_are_drawn_again_without_comfyui(world, data):
    _, animator, normal = made(world, data)
    animator.comfy = NoComfy()
    animator.reassemble(world.npc_id, data, "walk_cutout", gait="old", frames=16)
    old = world.lib.get(world.npc_id)["assets"]["animations"]["walk_cutout"]
    assert old["gait"] == "old" and old["frames"] == 16 and old["fps"] == round(16 / C.GAITS["old"]["loop"], 2)
    assert len(old["files"]["right"]) == 16 and old["report"]["directions"]["right"]["gait"] == "old"
    assert not world.lib.resolve(world.npc_id, "animations/walk_cutout/right_20.png").exists()   # the frames it no longer has are gone
    assert world.lib.resolve(world.npc_id, "animations/walk_cutout/left_15.png").exists()
    assert old["motion"]["distance_per_loop"] < normal["motion"]["distance_per_loop"]          # shorter steps
    assert old["rig"] == normal["rig"]                                         # the same pieces
    animator.reassemble(world.npc_id, data, "walk_cutout")                     # no change asked: drawn again as it is
    assert world.lib.get(world.npc_id)["assets"]["animations"]["walk_cutout"]["frames"] == 16
    with pytest.raises(ComfyError, match="Unknown gait 'skip'"):
        animator.reassemble(world.npc_id, data, "walk_cutout", gait="skip")
    with pytest.raises(ComfyError, match="12, 16, 24, 32 frames, not 20"):
        animator.reassemble(world.npc_id, data, "walk_cutout", frames=20)


def test_a_drawing_it_cannot_use_is_refused_with_the_reason_and_nothing_is_left_half_made(world, data):
    world.unsure.add("r_knee")                                                 # SDPose gives no score for the near knee
    fake, animator, job = world.make()
    animator.make_direction(job, {}, world.lib.get(world.npc_id), data, "walk_cutout", "right", 100)
    with pytest.raises(ComfyError, match=r"cannot be made from this step drawing: SDPose was unsure where these joints are: r_knee\. "
                                          r"Draw the step again \(re-roll\), or make the AI walk \('walk'\)"):
        animator.assemble(job, world.lib.get(world.npc_id), data, "walk_cutout")
    slot = world.lib.get(world.npc_id)["assets"]["animations"]["walk_cutout"]
    assert "files" not in slot and "rig" not in slot and slot["directions"]["right"]["raw"]   # the drawing is kept, no walk is made


def test_without_sdpose_it_says_so_before_spending_a_drawing(world, data):
    fake, animator, job = world.make(sdpose=False)
    with pytest.raises(ComfyError, match="finds the character's joints with SDPose, and ComfyUI is missing SDPose"):
        animator.make_direction(job, {}, world.lib.get(world.npc_id), data, "walk_cutout", "right", 100)
    assert fake.graphs == []


def test_only_the_cut_out_walk_takes_a_gait(world, data):
    _, animator, _ = made(world, data)
    world.lib.update(world.npc_id, lambda n: n["assets"]["animations"].update(walk={"kind": "generated", "order": ["right"], "frames": 4}))
    with pytest.raises(ComfyError, match="Only the cut-out walk can be drawn again with another gait"):
        animator.reassemble(world.npc_id, data, "walk", gait="old")
