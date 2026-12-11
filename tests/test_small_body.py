"""The small-sprite body (pixel game kit, step 7): a big-headed body about 2.5 heads tall for field sprites of 32 px or less. Its
front is drawn from the portrait, its side and back views from that front, and its clips are stored beside the normal body's as
'small_<clip>', so a character keeps both."""
import copy
import io
import threading
import types

import pytest
from PIL import Image, ImageDraw

from npcgen import anim, config, roll, service
from npcgen.comfy import DEFAULT_MODELS, graph_prompt
from npcgen.jobs import Jobs, StepSkipped
from npcgen.library import Library

MAGENTA = (255, 0, 255)


@pytest.fixture(scope="module")
def data():
    return roll.load_data()


def png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def figure(size):
    """A standing figure on magenta."""
    w, h = size
    im = Image.new("RGB", size, MAGENTA)
    d = ImageDraw.Draw(im)
    head, foot, cx, body = int(h * 0.06), int(h * 0.94), w // 2, int(w * 0.12)
    d.ellipse([cx - body + 10, head, cx + body - 10, head + int(h * 0.3)], fill=(200, 150, 120))
    d.rectangle([cx - body, head + int(h * 0.31), cx + body, foot], fill=(60, 120, 85))
    return im


class FakeComfy:
    """Answers every edit with the same standing figure, and keeps the graphs and uploads it was sent."""
    models = DEFAULT_MODELS

    def __init__(self):
        self.files, self.graphs = {}, []

    def upload_image(self, data, filename):
        name = f"npc_generator/{filename} [temp]"
        self.files[name] = data
        return name

    def run(self, graph, cancel=None):
        self.graphs.append(graph)
        return png(figure((512, 768)))


@pytest.fixture()
def world(tmp_path):
    """A character with a portrait and a normal body (its sprite and a walk), in a style that draws its walk from a puppet."""
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "fantasy", "style": "anime", "seed": 5, "freeform": False,
                      "profile": {"first_name": "Kael", "last_name": "Test", "age": 24, "gender": "male", "occupation": "guard"},
                      "appearance": {"outfit": "a green tunic and dark trousers"}})
    lib.write_asset(npc["id"], "portrait_raw.png", png(Image.new("RGB", (512, 512), (90, 60, 40))))
    lib.write_asset(npc["id"], "sprite_raw.png", png(figure((768, 1152))))
    lib.update(npc["id"], lambda n: n["assets"].update(
        portrait={"file": "portrait_raw.png", "raw": "portrait_raw.png", "created": "t"},
        sprite={"file": "sprite_raw.png", "raw": "sprite_raw.png", "key": "magenta", "created": "t"},
        animations={"walk": {"kind": "generated", "label": "Walk cycle", "order": ["right"], "files": {"right": []}}}))

    def job(dirs=("right",), clips=("walk",), small=True):
        options = {"frames": 4, "candidates": 1, "dirs": list(dirs), "mirror_left": True, "clips": list(clips)}
        if small:
            options["body"] = "small"
        return types.SimpleNamespace(npc_id=npc["id"], cancel=threading.Event(), cache={}, touch=lambda: None,
                                     options={"quality": "draft", "animations": options})
    return lib, npc["id"], job


# ---- the request -----------------------------------------------------------------------------------------------------------
def test_the_small_body_is_asked_for_by_body_or_by_its_clips_stored_names(data):
    asked = service.clean_animations({"clips": ["walk", "idle"], "body": "small"}, data)
    assert asked["body"] == "small" and asked["clips"] == ["walk", "idle"] and asked["front_relaxed"] is False
    again = service.clean_animations({"clips": ["small_walk"]}, data)          # a regenerate names the stored clip
    assert again["body"] == "small" and again["clips"] == ["walk"]
    assert "body" not in service.clean_animations({"clips": ["walk"]}, data)  # the normal body, as before
    with pytest.raises(ValueError, match="One body per request"):
        service.clean_animations({"clips": ["small_walk", "attack"]}, data)
    with pytest.raises(ValueError, match="The small body is for field sprites: it makes walk, run, idle, not attack"):
        service.clean_animations({"clips": ["walk", "attack"], "body": "small"}, data)
    with pytest.raises(ValueError, match="Unknown body 'tiny'"):
        service.clean_animations({"clips": ["walk"], "body": "tiny"}, data)


def test_a_small_body_job_draws_from_the_portrait_not_the_sprite(data):
    asked = service.clean_assets({"animations": {"clips": ["walk"], "body": "small"}}, data)
    steps = Jobs.plan({"assets": {}}, asked)
    assert [(s["kind"], s["key"]) for s in steps] == [
        ("portrait", None), ("view", "small_down"), ("view", "small_right"), ("view", "small_up"),
        ("anim", "walk:down"), ("anim", "walk:right"), ("anim", "walk:up"), ("assemble", "walk")]
    labels = [s["label"] for s in steps]
    assert labels[:3] == ["Portrait (needed for the small body)", "Small body: front, drawn from the portrait", "Small body: right view"]
    assert labels[-1] == "Assemble walk, small body" and labels[5] == "Walk, small body: right"
    with_portrait = Jobs.plan({"assets": {"portrait": {}}}, asked)                # no sprite is needed, nor drawn
    assert [s["kind"] for s in with_portrait][:2] == ["view", "view"]


# ---- drawing it ------------------------------------------------------------------------------------------------------------
def test_the_small_body_is_drawn_and_stored_beside_the_normal_body(world, data):
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    small = job()
    for view in ("small_down", "small_right"):
        animator.make_view(small, lib.get(npc_id), data, view, 9)
    front, side = graph_prompt(fake.graphs[0]), graph_prompt(fake.graphs[1])
    assert "super-deformed proportions" in front and "about two and a half heads tall" in front
    assert "Show the same character in a side view facing right" in side and "the same big-headed proportions" in side
    assert any("anim_small_portrait" in name for name in fake.files)              # the front is drawn from the portrait
    views = lib.get(npc_id)["assets"]["animation_views"]
    assert views["small_down"]["body"] == "small" and views["small_down"]["key"] and views["small_down"]["from"] == "portrait"
    assert lib.resolve(npc_id, "animations/views/small_right.png").exists()

    animator.make_direction(small, {}, lib.get(npc_id), data, "walk", "right", 9)
    frame = graph_prompt(fake.graphs[-1])
    assert "walking in a side view facing right" in frame and "the same big-headed proportions" in frame
    assert not any("puppet_" in name for name in fake.files)                      # worded: the puppet stands in normal proportions
    animator.assemble(small, lib.get(npc_id), data, "walk")
    clips = lib.get(npc_id)["assets"]["animations"]
    walk = clips["small_walk"]
    assert walk["body"] == "small" and walk["clip"] == "walk" and walk["label"] == "Walk cycle, small body"
    assert walk["files"]["right"][0].startswith("animations/small_walk/")
    assert walk["experimental"] is False and walk["experimental_directions"] == []   # the side passed (2026-12-10)
    assert clips["walk"]["label"] == "Walk cycle" and "small_down" not in clips                # the normal walk is untouched

    animator.reassemble(npc_id, data, "small_walk")                               # no ComfyUI: from the stored frames
    assert lib.get(npc_id)["assets"]["animations"]["small_walk"]["files"] == walk["files"]


def test_on_auto_the_walk_engine_draws_only_the_small_walks_side(world, data, monkeypatch):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    monkeypatch.setattr(animator, "walk_engine", lambda j: "sensenova")           # what "auto" picks on a big enough card
    walk, idle = data["animations"]["clips"]["walk"], data["animations"]["clips"]["idle"]
    small, normal = job(), job(small=False)
    for j in (small, normal):
        j.options["edit_model"] = "qwen2511"
    views = ("front", "side", "back")
    assert [animator._direction_engine(small, walk, v, True) for v in views] == ["qwen2511", "sensenova", "qwen2511"]
    assert [animator._direction_engine(normal, walk, v, False) for v in views] == ["sensenova"] * 3   # the normal walk, as before
    assert animator._direction_engine(small, idle, "side", True) == "qwen2511"                          # not a walk: the edit model
    small.options["walk_model"] = "sensenova"                                     # named in the request: every direction
    assert [animator._direction_engine(small, walk, v, True) for v in views] == ["sensenova"] * 3


def test_the_small_idle_stands_on_its_own_front(world, data):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    small = job(dirs=("down",), clips=("idle",))
    animator.make_view(small, lib.get(npc_id), data, "small_down", 9)
    animator.assemble(small, lib.get(npc_id), data, "idle")
    idle = lib.get(npc_id)["assets"]["animations"]["small_idle"]
    assert idle["front"] == "small" and idle["order"] == ["down"] and len(idle["files"]["down"]) == 4


def test_the_small_body_needs_its_front_and_the_front_needs_the_portrait(world, data):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    with pytest.raises(Exception, match="The small body starts from its front view"):
        animator.make_view(job(), lib.get(npc_id), data, "small_right", 9)
    lib.update(npc_id, lambda n: n["assets"].pop("portrait"))
    with pytest.raises(Exception, match="The small body is drawn from the portrait"):
        animator.make_view(job(), lib.get(npc_id), data, "small_down", 9)


def test_each_small_body_step_waits_for_what_it_is_drawn_from(world, monkeypatch):
    lib, npc_id, job = world
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    drawn = []
    monkeypatch.setattr(jobs.animator, "make_view", lambda j, npc, data, key, seed: drawn.append(key))
    monkeypatch.setattr(jobs.animator, "make_direction", lambda j, step, npc, data, clip, d, seed: drawn.append(f"{clip}:{d}"))
    j = job(dirs=("right",))
    j.options.update(seed=None)
    j.steps = [{"kind": "portrait", "key": None, "status": "error", "error": "out of memory"},
               {"kind": "view", "key": "small_down", "status": "error", "error": "out of memory"}]
    with pytest.raises(StepSkipped, match="no portrait was made: out of memory"):
        jobs._run_step(j, {"kind": "view", "key": "small_down", "label": "front"})
    with pytest.raises(StepSkipped, match="the small body's front was not made: out of memory"):
        jobs._run_step(j, {"kind": "view", "key": "small_right", "label": "right"})
    with pytest.raises(StepSkipped, match="out of memory"):
        jobs._run_step(j, {"kind": "anim", "key": "walk:right", "label": "walk right"})
    j.steps = [{"kind": "view", "key": "small_down", "status": "done"}, {"kind": "view", "key": "small_right", "status": "done"}]
    jobs._run_step(j, {"kind": "anim", "key": "walk:right", "label": "walk right"})
    assert drawn == ["walk:right"]


# ---- out of date -----------------------------------------------------------------------------------------------------------
def test_a_new_sprite_leaves_the_small_body_and_a_new_portrait_dates_it(world):
    lib, npc_id, _ = world
    lib.update(npc_id, lambda n: n["assets"].update(
        animation_views={"right": {"file": "a"}, "small_right": {"file": "b"}},
        animations={"walk": {"kind": "generated"}, "small_walk": {"kind": "generated"}}))
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    jobs._mark_animations_stale(npc_id)
    a = lib.get(npc_id)["assets"]
    assert a["animation_views"]["right"]["stale"] and a["animations"]["walk"]["stale"]
    assert "stale" not in a["animation_views"]["small_right"] and "stale" not in a["animations"]["small_walk"]
    jobs._mark_derived_stale(npc_id)
    a = lib.get(npc_id)["assets"]
    assert a["animation_views"]["small_right"]["stale"] and a["animations"]["small_walk"]["stale"]
