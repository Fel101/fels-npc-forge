"""Drawing one reference view again (the pixel game kit, step 8): an animation request's 'redraw' list draws the named views
again even though they exist, with a new seed (and the request's edit model: the backup engine), and each clip keeps the
directions the request does not make."""
import copy

import pytest

from npcgen import anim, cli, config, roll, service
from npcgen.comfy import ComfyError, graph_prompt
from test_small_body import FakeComfy, world  # noqa: F401  (a fixture)


@pytest.fixture(scope="module")
def data():
    return roll.load_data()


def test_the_views_to_redraw_must_be_ones_the_request_draws(data):
    asked = service.clean_animations({"clips": ["walk"], "dirs": ["right", "up"], "redraw": ["up", "up"]}, data)
    assert asked["redraw"] == ["up"]
    assert "redraw" not in service.clean_animations({"clips": ["walk"]}, data)        # not asked: views are kept, as before
    assert service.clean_animations({"clips": ["walk"], "dirs": ["right"], "redraw": []}, data)["redraw"] == []
    small = service.clean_animations({"clips": ["walk"], "body": "small", "dirs": ["down", "right"], "redraw": ["down", "small_right"]}, data)
    assert small["redraw"] == ["small_down", "small_right"]
    idle = service.clean_animations({"clips": ["idle"], "dirs": ["down"], "redraw": ["front_relaxed"]}, data)
    assert idle["redraw"] == ["front_relaxed"]
    battle = service.clean_animations({"clips": ["battle_idle"], "dirs": ["up"], "redraw": ["ready_up"]}, data)
    assert battle["redraw"] == ["ready_up"]
    with pytest.raises(ValueError, match="the front is the sprite itself"):
        service.clean_animations({"clips": ["walk"], "redraw": ["down"]}, data)
    with pytest.raises(ValueError, match=r"'up' is not a view this request draws \(it draws: right\)"):
        service.clean_animations({"clips": ["walk"], "dirs": ["right"], "redraw": ["up"]}, data)
    with pytest.raises(ValueError, match="redraw must be a list"):
        service.clean_animations({"clips": ["walk"], "redraw": "right"}, data)


def test_a_listed_view_is_drawn_again_with_a_new_seed_and_the_others_are_kept(world, data):  # noqa: F811
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    first = job(dirs=("down", "right"))
    for view in ("small_down", "small_right"):
        animator.make_view(first, lib.get(npc_id), data, view, 9)
    drawn = len(fake.graphs)
    again = job(dirs=("down", "right"))
    again.options["animations"]["redraw"] = ["small_right"]
    for view in ("small_down", "small_right"):
        animator.make_view(again, lib.get(npc_id), data, view, 9)
    assert len(fake.graphs) == drawn + 1                                           # the side again; the front kept
    assert "side view facing right" in graph_prompt(fake.graphs[-1])
    assert lib.get(npc_id)["assets"]["animation_views"]["small_right"]["seed"] != 9  # a new seed
    fixed = job(dirs=("right",))
    fixed.options.update(seed=1234)
    fixed.options["animations"]["redraw"] = ["small_right"]
    animator.make_view(fixed, lib.get(npc_id), data, "small_right", 1234)
    assert lib.get(npc_id)["assets"]["animation_views"]["small_right"]["seed"] == 1234


def _walk(animator, lib, npc_id, data, request, dirs):
    for view in ["small_down"] + [f"small_{d}" for d in dirs if d != "down"]:
        animator.make_view(request, lib.get(npc_id), data, view, 9)
    for d in dirs:
        animator.make_direction(request, {}, lib.get(npc_id), data, "walk", d, 9)
    animator.assemble(request, lib.get(npc_id), data, "walk")
    return lib.get(npc_id)["assets"]["animations"]["small_walk"]


def test_a_clip_keeps_the_directions_a_redraw_request_does_not_make(world, data):  # noqa: F811
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    whole = _walk(animator, lib, npc_id, data, job(dirs=("down", "left", "right", "up")), ("down", "right", "up"))
    assert whole["order"] == ["down", "left", "right", "up"]
    only = _walk(animator, lib, npc_id, data, job(dirs=("right",)), ("right",))
    assert only["order"] == ["right"]                                              # without 'redraw', as before: what was made
    _walk(animator, lib, npc_id, data, job(dirs=("down", "left", "right", "up")), ("down", "right", "up"))
    before = lib.get(npc_id)["assets"]["animations"]["small_walk"]
    side = job(dirs=("right",))
    side.options["animations"]["redraw"] = ["small_right"]
    kept = _walk(animator, lib, npc_id, data, side, ("right",))
    assert kept["order"] == ["down", "left", "right", "up"] and kept["report"]["kept"] == ["down", "up"]
    assert kept["files"]["down"] == before["files"]["down"] and kept["files"]["up"] == before["files"]["up"]
    assert kept["mirrored"] == {"left": "right"}                                   # the left mirrored again from the new right
    assert set(kept["report"]["directions"]) == {"down", "right", "up"} and kept["experimental_directions"] == []


def test_a_frame_count_that_cannot_join_the_kept_directions_is_refused_before_the_gpu_runs(world, data):  # noqa: F811
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    _walk(animator, lib, npc_id, data, job(dirs=("down", "left", "right", "up")), ("down", "right", "up"))
    npc = lib.get(npc_id)
    ask = service.clean_animations({"clips": ["walk"], "body": "small", "dirs": ["right"], "frames": 8, "redraw": []}, data)
    assert "has 4 frames in down, up, and this request makes 8" in anim.keep_refusal(npc, ask, data)
    assert anim.keep_refusal(npc, {**ask, "frames": 4}, data) is None
    assert anim.keep_refusal(npc, {k: v for k, v in ask.items() if k != "redraw"}, data) is None    # not keeping: no refusal
    whole = service.clean_animations({"clips": ["walk"], "body": "small", "frames": 8, "redraw": []}, data)
    assert anim.keep_refusal(npc, whole, data) is None                             # every direction made again
    eight = job(dirs=("right",))
    eight.options["animations"].update(frames=8, redraw=[])
    with pytest.raises(ComfyError, match="make every direction again"):
        anim._keep_directions(npc["assets"]["animations"]["small_walk"], {"order": ["right"], "files": {}, "engines": {},
                                                                          "report": {"directions": {}, "flags": []}}, 8, False, set())


def test_the_command_line_asks_for_views_to_redraw(data):
    parse = cli.build_parser(data).parse_args
    assert parse(["generate", "--animations", "walk", "--dirs", "right", "--redraw-views", "right"]).redraw_views == ["right"]
    assert parse(["generate", "--animations", "walk", "--dirs", "right", "--redraw-views"]).redraw_views == []
    assert parse(["generate", "--animations", "walk"]).redraw_views is None
