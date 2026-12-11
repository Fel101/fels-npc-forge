"""The relaxed front view: a front reference with the arms at the sides, drawn like the side and back views, that the idle's front
is made from. The sprite keeps its A-pose for the walk, the rig and 3D."""
import copy
import io
import threading
import types

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import anim, config, licences, roll, service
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


def figure(size, arms_out):
    """A standing figure on magenta: with its arms held out from the body (the sprite's A-pose) or hanging at its sides."""
    w, h = size
    im = Image.new("RGB", size, MAGENTA)
    d = ImageDraw.Draw(im)
    top, foot, cx = int(h * 0.06), int(h * 0.94), w // 2
    body = int(w * 0.12)
    d.ellipse([cx - body + 10, top, cx + body - 10, top + int(h * 0.12)], fill=(200, 150, 120))
    d.rectangle([cx - body, top + int(h * 0.13), cx + body, top + int(h * 0.48)], fill=(60, 120, 85))
    d.rectangle([cx - body, top + int(h * 0.48), cx + body, foot], fill=(30, 80, 60))
    reach = int(w * 0.40) if arms_out else body + 12
    for side in (-1, 1):
        d.line([(cx + side * body, top + int(h * 0.16)), (cx + side * reach, top + int(h * 0.45))], fill=(200, 150, 120), width=14)
    return im


class FakeComfy:
    """Answers every edit with a standing figure, arms at the sides, and keeps the graphs it was sent."""
    models = DEFAULT_MODELS

    def __init__(self):
        self.files, self.graphs = {}, []

    def upload_image(self, data, filename):
        name = f"npc_generator/{filename} [temp]"
        self.files[name] = data
        return name

    def run(self, graph, cancel=None):
        self.graphs.append(graph)
        return png(figure((512, 512), arms_out=False))


@pytest.fixture()
def world(tmp_path):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "fantasy", "style": "pixel", "seed": 5, "freeform": False,
                      "profile": {"first_name": "Kael", "last_name": "Test", "age": 24, "gender": "male", "occupation": "swordsman"},
                      "appearance": {"outfit": "a green tunic and dark trousers", "hair": "brown short hair"}})
    lib.write_asset(npc["id"], "sprite_raw.png", png(figure((768, 1152), arms_out=True)))
    lib.write_asset(npc["id"], "sprite.png", png(figure((768, 1152), arms_out=True)))
    lib.update(npc["id"], lambda n: n["assets"].update(sprite={"file": "sprite.png", "raw": "sprite_raw.png", "key": "magenta", "created": "t"}))

    def job(dirs=("down",), clips=("idle",)):
        return types.SimpleNamespace(npc_id=npc["id"], cancel=threading.Event(), cache={}, touch=lambda: None,
                                     options={"quality": "draft", "animations": {"frames": 4, "candidates": 1, "dirs": list(dirs),
                                                                                 "mirror_left": True, "clips": list(clips)}})
    return lib, npc["id"], job


def width_of(im):
    a = np.asarray(im.convert("RGBA"))[..., 3] > 8
    xs = np.where(a.any(axis=0))[0]
    return int(xs[-1] - xs[0] + 1)


# ---- the request and the plan ----------------------------------------------------------------------------------------------
def test_only_an_idle_with_a_front_asks_for_the_relaxed_view(data):
    both = service.clean_assets({"animations": {"clips": ["walk", "idle"], "dirs": ["down", "left", "right", "up"]}}, data)
    assert both["animations"]["front_relaxed"] is True
    steps = [(s["kind"], s["key"]) for s in Jobs.plan({"assets": {"sprite": {}}}, both)]
    assert steps[:3] == [("view", anim.FRONT_RELAXED), ("view", "right"), ("view", "up")]
    assert steps[3:] == [("anim", "walk:down"), ("anim", "walk:right"), ("anim", "walk:up"), ("assemble", "walk"), ("assemble", "idle")]
    label = Jobs.plan({"assets": {"sprite": {}}}, both)[0]["label"]
    assert "front" in label and "arms at the sides" in label
    for request in ({"clips": ["walk"], "dirs": ["down", "up"]},                  # the walk keeps the sprite: nothing new to draw
                    {"clips": ["idle"], "dirs": ["right", "up"]}):               # no front in the request
        clean = service.clean_assets({"animations": request}, data)
        assert clean["animations"]["front_relaxed"] is False
        assert ("view", anim.FRONT_RELAXED) not in [(s["kind"], s["key"]) for s in Jobs.plan({"assets": {"sprite": {}}}, clean)]


# ---- drawing the view ------------------------------------------------------------------------------------------------------
def test_the_relaxed_front_view_is_drawn_from_the_sprite_and_recorded(world, data):
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    j = job()
    animator.make_view(j, lib.get(npc_id), data, anim.FRONT_RELAXED, 9)
    assert len(fake.graphs) == 1
    prompt = graph_prompt(fake.graphs[0])
    assert "from the front, facing the camera" in prompt and "both arms lowered at the sides" in prompt
    assert "still holding exactly what they hold in the first image and nothing else" in prompt and "16-bit" in prompt
    assert any("anim_front" in name for name in fake.files)                       # drawn from the sprite, like the side and back views
    view = lib.get(npc_id)["assets"]["animation_views"][anim.FRONT_RELAXED]
    assert view["file"] == "animations/views/front_relaxed.png" and view["seed"] == 9 and view["engines"]
    assert lib.resolve(npc_id, view["file"]).exists()
    again = FakeComfy()                                                           # made once and reused, as the other views are
    anim.Animator(again, lib, copy.deepcopy(config.DEFAULTS)).make_view(job(), lib.get(npc_id), data, anim.FRONT_RELAXED, 9)
    assert again.graphs == []
    # the walk still measures its front frames against the sprite's A-pose
    assert width_of(animator._canonical_cut(j, "down", True)) > 1.5 * width_of(animator._canonical_cut(j, anim.FRONT_RELAXED, True))


# ---- the idle ----------------------------------------------------------------------------------------------------------------
def test_the_idle_front_stands_with_its_arms_at_the_sides(world, data):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    animator.make_view(job(), lib.get(npc_id), data, anim.FRONT_RELAXED, 9)
    animator.assemble(job(), lib.get(npc_id), data, "idle")
    idle = lib.get(npc_id)["assets"]["animations"]["idle"]
    assert idle["front"] == "relaxed"
    assert idle["engines"]["down"] == lib.get(npc_id)["assets"]["animation_views"][anim.FRONT_RELAXED]["engines"]
    relaxed = Image.open(io.BytesIO(lib.read_asset(npc_id, idle["files"]["down"][0])))

    # a character whose idle was made before the view existed keeps the sprite's front when it is put together again
    lib.update(npc_id, lambda n: n["assets"]["animation_views"].pop(anim.FRONT_RELAXED))
    animator.reassemble(npc_id, data, "idle")
    idle = lib.get(npc_id)["assets"]["animations"]["idle"]
    assert idle["front"] == "sprite"
    assert idle["engines"]["down"] == [licences.picture_engine(lib.get(npc_id)["assets"]["sprite"])]
    arms_out = Image.open(io.BytesIO(lib.read_asset(npc_id, idle["files"]["down"][0])))
    assert width_of(arms_out) > 1.5 * width_of(relaxed)


def test_an_idle_without_a_front_says_nothing_about_it(world, data):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    animator.make_view(job(), lib.get(npc_id), data, "right", 9)
    animator.assemble(job(dirs=("right",)), lib.get(npc_id), data, "idle")
    assert "front" not in lib.get(npc_id)["assets"]["animations"]["idle"]


# ---- the job: only the idle waits for the view ----------------------------------------------------------------------------------
def test_a_walk_is_not_held_up_when_the_relaxed_front_view_fails(world, monkeypatch):
    lib, npc_id, job = world
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    put_together = []
    monkeypatch.setattr(jobs.animator, "assemble", lambda j, npc, data, clip: put_together.append(clip))
    j = job(dirs=("down", "up"), clips=("walk", "idle"))
    j.options.update(seed=None)
    j.steps = [{"kind": "view", "key": anim.FRONT_RELAXED, "status": "error", "error": "ComfyUI went away"},
               {"kind": "view", "key": "up", "status": "done"},
               {"kind": "anim", "key": "walk:down", "status": "done"}, {"kind": "anim", "key": "walk:up", "status": "done"}]
    jobs._run_step(j, {"kind": "assemble", "key": "walk", "label": "Assemble walk"})
    assert put_together == ["walk"]
    with pytest.raises(StepSkipped, match="ComfyUI went away"):
        jobs._run_step(j, {"kind": "assemble", "key": "idle", "label": "Assemble idle"})
    assert put_together == ["walk"]
