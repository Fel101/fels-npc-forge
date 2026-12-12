"""Battle poses: the attack (worded per weapon), hurt, cast, fall and guard clips and the battle idle. Every frame is worded for
where the character is seen from, keeps what the character holds, and a battle clip keeps one scale per direction, so a raised
weapon or a fall keeps its size."""
import copy
import io
import threading
import types

import pytest
from PIL import Image, ImageDraw

from npcgen import anim, config, export, roll, service
from npcgen.comfy import DEFAULT_MODELS, graph_prompt
from npcgen.jobs import Jobs, StepSkipped
from npcgen.library import Library

MAGENTA = (255, 0, 255)
BATTLE = ("attack", "hurt", "cast", "death", "guard")


@pytest.fixture(scope="module")
def data():
    return roll.load_data()


def png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def figure(size, top=0.06):
    """A standing figure on magenta, its head `top` of the way down the picture."""
    w, h = size
    im = Image.new("RGB", size, MAGENTA)
    d = ImageDraw.Draw(im)
    head, foot, cx, body = int(h * top), int(h * 0.94), w // 2, int(w * 0.12)
    d.ellipse([cx - body + 10, head, cx + body - 10, head + int(h * 0.12)], fill=(200, 150, 120))
    d.rectangle([cx - body, head + int(h * 0.13), cx + body, foot], fill=(60, 120, 85))
    return im


def cut(size, box):
    """An untrimmed cut-out: a solid block at `box` on a clear picture."""
    im = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle(box, fill=(60, 120, 85, 255))
    return im


def height(im):
    box = anim.figure_box(im)
    return box[3] - box[1]


class FakeComfy:
    """Answers every edit with the same standing figure (so every frame repeats one pose), and keeps the graphs it was sent."""
    models = DEFAULT_MODELS

    def __init__(self, top=0.06):
        self.files, self.graphs, self.top = {}, [], top

    def upload_image(self, data, filename):
        name = f"npc_generator/{filename} [temp]"
        self.files[name] = data
        return name

    def run(self, graph, cancel=None):
        self.graphs.append(graph)
        return png(figure((512, 768), self.top))


@pytest.fixture()
def world(tmp_path):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "fantasy", "style": "pixel", "seed": 5, "freeform": False,
                      "profile": {"first_name": "Kael", "last_name": "Test", "age": 24, "gender": "male", "occupation": "guard"},
                      "appearance": {"outfit": "a green tunic and dark trousers", "accessory": "an iron sword and a round buckler"}})
    lib.write_asset(npc["id"], "sprite_raw.png", png(figure((768, 1152))))
    lib.write_asset(npc["id"], "sprite.png", png(figure((768, 1152))))
    lib.update(npc["id"], lambda n: n["assets"].update(sprite={"file": "sprite.png", "raw": "sprite_raw.png", "key": "magenta", "created": "t"}))

    def job(dirs=("right",), clips=("attack",), weapon=None):
        options = {"frames": 4, "candidates": 1, "dirs": list(dirs), "mirror_left": True, "clips": list(clips)}
        if weapon:
            options["weapon"] = weapon
        return types.SimpleNamespace(npc_id=npc["id"], cancel=threading.Event(), cache={}, touch=lambda: None,
                                     options={"quality": "draft", "animations": options})
    return lib, npc["id"], job


# ---- the wording ---------------------------------------------------------------------------------------------------------------
def test_every_battle_frame_is_its_own_pose_seen_from_its_direction(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    for clip in BATTLE:
        assert spec["clips"][clip]["experimental"] and spec["clips"][clip]["battle"]
        for direction, where in (("up", "from directly behind, back view"), ("down", "from the front, facing the camera"),
                                 ("right", "in a side view facing right")):
            texts = [anim.frame_prompt(spec, clip, direction, i, 4, style, "magenta", weapon="blade")["positive"] for i in range(4)]
            assert len(set(texts)) == 4                                   # a windup, the strike, its end and the recovery: not copies
            for text in texts:
                assert text.startswith(f"Show the same character {where}") and "{ahead}" not in text
                assert "still holding exactly what they hold in the first image and nothing else" in text
    walk = anim.frame_prompt(spec, "walk", "right", 0, 4, style, "magenta")["positive"]
    assert "walking in a side view facing right" in walk and "nothing else" not in walk                 # the walk is as it was
    back = anim.frame_prompt(spec, "attack", "up", 1, 4, style, "magenta", weapon="blade")["positive"]
    assert "mid-swing: the weapon arm stretched straight away from the camera at shoulder height" in back
    assert "the whole figure and everything it holds inside the picture" in back
    front = anim.frame_prompt(spec, "cast", "down", 2, 4, style, "magenta")["positive"]
    assert "the arms thrust out toward the camera" in front


def test_the_spell_is_aimed_at_the_edge_of_the_picture_the_character_faces(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    right = anim.frame_prompt(spec, "cast", "right", 2, 4, style, "magenta")["positive"]
    left = anim.frame_prompt(spec, "cast", "left", 2, 4, style, "magenta")["positive"]
    assert "the arms thrust out toward the right edge of the picture" in right and "left edge" in left
    assert "thrust out toward the camera" in anim.frame_prompt(spec, "cast", "down", 2, 4, style, "magenta")["positive"]


def test_the_guard_never_names_a_guard_or_a_shield(data):
    """'the guard still up' drew a shield on characters who carry none."""
    spec = data["animations"]
    for i in range(4):
        pose = anim.pose_table(spec, spec["clips"]["guard"], "right")["4"][i]
        assert "guard" not in pose.replace("on guard", "") and "shield" not in pose


def test_a_battle_frame_names_the_weapon_it_holds(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    hurt = anim.frame_prompt(spec, "hurt", "up", 0, 4, style, "magenta", weapon="blade", noun="longsword")["positive"]
    assert "still holding the longsword, the whole figure" in hurt and "in the first image" not in hurt
    bare = anim.frame_prompt(spec, "hurt", "up", 0, 4, style, "magenta", weapon="unarmed")["positive"]
    assert "still holding exactly what they hold in the first image and nothing else" in bare        # a tankard stays a tankard


@pytest.mark.parametrize("text,picked,armed", [
    ("Carries a steel longsword and a red kite shield.", None, ("blade", "longsword", True)),
    ("A wooden longbow on her back and a quiver of arrows.", "auto", ("bow", "longbow", True)),
    ("A two-handed axe.", None, ("two_handed", "two-handed sword", True)),        # the word found is not a noun
    ("Holds a pewter tankard.", None, ("unarmed", None, True)),
    ("Holds a pewter tankard.", "staff", ("staff", "staff", False)),              # picked: the weapon's own noun
    ("A plain wooden staff and a knife.", "blade", ("blade", "knife", False)),    # picked, and named in the appearance
])
def test_the_weapon_and_its_word(data, text, picked, armed):
    assert anim.arm(data["animations"], {"appearance": {"extra": text}}, picked) == armed


def test_the_ready_stance_holds_the_weapon(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    sword = anim.view_prompt(spec, anim.READY + "right", style, "magenta", ready=anim.weapon_ready(spec, "blade", "sword"))["positive"]
    assert "in a ready battle stance, the sword drawn and held ready in the leading hand" in sword and "{" not in sword
    bow = anim.weapon_ready(spec, "bow", "longbow")
    assert bow == "the longbow held low in the leading hand with an arrow nocked to the string"
    bare = anim.view_prompt(spec, anim.READY + "up", style, "magenta")["positive"]
    assert "both hands raised in front of the chest, still holding exactly what they hold in the first image" in bare


def test_the_attack_is_worded_for_its_weapon(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    words = {w: anim.frame_prompt(spec, "attack", "right", 1, 4, style, "magenta", weapon=w)["positive"]
             for w in ("unarmed", "blade", "two_handed", "staff", "bow")}
    assert len(set(words.values())) == 5
    assert "punch" in words["unarmed"] and "both hands" in words["two_handed"] and "staff" in words["staff"]
    assert "string" in words["bow"]
    assert anim.frame_prompt(spec, "attack", "right", 1, 4, style, "magenta")["positive"] == words["unarmed"]
    assert anim.frame_counts(spec["clips"]["attack"]) == [4]                       # its frames live in the weapon tables


def test_the_two_handed_blow_ends_out_to_the_side_when_seen_from_behind(data):
    """'Low in front' drew the hands and the weapon on the hero's back on 4 of 4 seeds (2026-12-11): from behind, the blow
    ends out to one side, where it can be seen, and the negative names what went wrong. The front keeps 'low in front'."""
    spec, style = data["animations"], data["styles"]["pixel"]
    back = anim.frame_prompt(spec, "attack", "up", 2, 4, style, "magenta", weapon="two_handed", noun="greatsword")
    assert "out to the right side" in back["positive"] and "low in front" not in back["positive"]
    assert back["negative"].endswith("hands on the back, weapon across the back, weapon in front of the legs")
    front = anim.frame_prompt(spec, "attack", "down", 2, 4, style, "magenta", weapon="two_handed", noun="greatsword")
    assert "the heavy weapon low in front after the blow" in front["positive"] and "hands on the back" not in front["negative"]
    for i in (0, 1, 3):                                                            # only the blow's end changes
        assert (anim.frame_prompt(spec, "attack", "up", i, 4, style, "magenta", weapon="two_handed")["positive"].split(" attacking, ")[1]
                == anim.frame_prompt(spec, "attack", "down", i, 4, style, "magenta", weapon="two_handed")["positive"]
                .split(" attacking, ")[1].replace("toward the camera", "away from the camera"))


def test_the_spell_lights_up_only_when_it_is_released(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    frames = [anim.frame_prompt(spec, "cast", "right", i, 4, style, "magenta") for i in range(4)]
    for i, frame in enumerate(frames):
        quiet = "magic effect, sparkles" in frame["negative"]
        assert quiet == (i != 2)                                         # kept out of the gathering and the lowering
        said = any(word in frame["positive"] for word in ("spell", "magic", "glow", "light"))
        assert said == (i == 2)          # an engine without guidance ignores the negative: the words alone must keep it out
    release = frames[2]["positive"]
    assert "casting a spell: the arms thrust out toward the right edge of the picture, a small burst of bright magical light glowing at the fingertips, close to the hands" in release
    assert release.count("edge of the picture") == 1                    # the arms point there; the light stays at the hands


def test_the_fall_starts_on_its_feet(data):
    spec, style = data["animations"], data["styles"]["pixel"]
    fall = [anim.frame_prompt(spec, "death", "right", i, 4, style, "magenta")["positive"] for i in range(4)]
    assert "still standing upright on both feet" in fall[0] and "one knee" in fall[1] and "lying" in fall[3]
    assert spec["clips"]["death"]["upright"] == [0]
    for direction in ("up", "down"):                     # seen from the front or behind, 'dropped down onto one knee' was drawn standing
        assert "kneeling on one knee" in anim.frame_prompt(spec, "death", direction, 1, 4, style, "magenta")["positive"]
    for direction in ("up", "down"):                     # seen from the front or behind it ends lying sideways across the picture
        last = anim.frame_prompt(spec, "death", direction, 3, 4, style, "magenta")["positive"]
        assert "fallen over sideways" in last and "across the picture from left to right" in last


@pytest.mark.parametrize("text,weapon", [
    ("Carries an iron sword and a small round iron buckler.", "blade"),
    ("Carries a steel longsword and a red kite shield.", "blade"),
    ("Carries a plain wooden staff with a small brass bell at the top.", "staff"),
    ("A wooden longbow on her back and a quiver of arrows at her hip.", "bow"),
    ("A short bow and a quiver.", "bow"),
    ("Holds a pewter tankard.", "unarmed"),
    ("A great sword strapped across his back.", "two_handed"),
    ("A red bow in her hair.", "unarmed"),                      # a ribbon, not a weapon
    ("A bow tie and a cane.", "unarmed"),
    ("A knife at the belt and a longbow.", "blade"),           # the first named is the one in the hand
])
def test_the_weapon_is_guessed_from_the_appearance(data, text, weapon):
    assert anim.guess_weapon(data["animations"], {"appearance": {"extra": text}}) == weapon


# ---- the request and the plan --------------------------------------------------------------------------------------------------
def test_the_battle_request_is_checked(data):
    clean = service.clean_animations({"clips": ["attack", "hurt", "cast", "death", "guard"], "dirs": ["up", "right", "down"]}, data)
    assert clean["weapon"] == "auto" and "ready_views" not in clean
    assert service.clean_animations({"clips": ["battle_idle"], "weapon": "bow"}, data)["weapon"] == "bow"     # its stance holds it
    assert service.clean_animations({"clips": ["attack"], "weapon": "staff"}, data)["weapon"] == "staff"
    assert "weapon" not in service.clean_animations({"clips": ["walk"], "weapon": "staff"}, data)
    with pytest.raises(ValueError, match="Unknown weapon 'axe'"):
        service.clean_animations({"clips": ["attack"], "weapon": "axe"}, data)
    with pytest.raises(ValueError, match="'attack' has no 8-frame version"):
        service.clean_animations({"clips": ["attack"], "frames": 8}, data)


def test_the_ready_views_are_drawn_after_the_relaxed_views_they_start_from(data):
    alone = service.clean_assets({"animations": {"clips": ["battle_idle"], "dirs": ["up", "right", "down"]}}, data)
    steps = [(s["kind"], s["key"]) for s in Jobs.plan({"assets": {"sprite": {}}}, alone)]
    assert steps == [("view", "front_relaxed"), ("view", "right"), ("view", "up"),
                     ("view", "ready_down"), ("view", "ready_right"), ("view", "ready_up"), ("assemble", "battle_idle")]
    label = Jobs.plan({"assets": {"sprite": {}}}, alone)[4]["label"]
    assert label == "Reference view: right, ready to fight"
    both = service.clean_assets({"animations": {"clips": ["battle_idle", "attack"], "dirs": ["up", "right"]}}, data)
    steps = [(s["kind"], s["key"]) for s in Jobs.plan({"assets": {"sprite": {}}}, both)]
    assert steps == [("view", "right"), ("view", "up"), ("view", "ready_right"), ("view", "ready_up"), ("assemble", "battle_idle"),
                     ("anim", "attack:right"), ("anim", "attack:up"), ("assemble", "attack")]
    fronts = service.clean_assets({"animations": {"clips": ["hurt"], "dirs": ["down"]}}, data)     # battle fronts start relaxed too
    assert [(s["kind"], s["key"]) for s in Jobs.plan({"assets": {"sprite": {}}}, fronts)][0] == ("view", "front_relaxed")


def test_each_battle_clip_waits_only_for_the_views_it_is_made_from(world, monkeypatch):
    lib, npc_id, job = world
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    put_together = []
    monkeypatch.setattr(jobs.animator, "assemble", lambda j, npc, data, clip: put_together.append(clip))
    j = job(dirs=("right",), clips=("battle_idle", "attack"))
    j.options.update(seed=None)
    j.steps = [{"kind": "view", "key": "ready_right", "status": "error", "error": "ComfyUI went away"},
               {"kind": "view", "key": "right", "status": "done"}, {"kind": "anim", "key": "attack:right", "status": "done"}]
    jobs._run_step(j, {"kind": "assemble", "key": "attack", "label": "Assemble attack"})
    with pytest.raises(StepSkipped, match="ComfyUI went away"):
        jobs._run_step(j, {"kind": "assemble", "key": "battle_idle", "label": "Assemble battle_idle"})
    j.steps[0].update(status="done")
    j.steps[1].update(status="error", error="the side view failed")
    jobs._run_step(j, {"kind": "assemble", "key": "battle_idle", "label": "Assemble battle_idle"})
    assert put_together == ["attack", "battle_idle"]


def test_a_view_or_frame_does_not_start_when_the_view_it_is_drawn_from_failed(world, monkeypatch):
    lib, npc_id, job = world
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    drawn = []
    monkeypatch.setattr(jobs.animator, "make_view", lambda j, npc, data, key, seed: drawn.append(key))
    monkeypatch.setattr(jobs.animator, "make_direction", lambda j, step, npc, data, clip, d, seed: drawn.append(f"{clip}:{d}"))
    j = job(dirs=("down", "up"), clips=("battle_idle", "hurt"))
    j.options.update(seed=None)
    j.steps = [{"kind": "view", "key": anim.FRONT_RELAXED, "status": "error", "error": "out of memory"},
               {"kind": "view", "key": "up", "status": "done"}]
    for key in ("ready_down", "hurt:down"):
        with pytest.raises(StepSkipped, match="out of memory"):
            jobs._run_step(j, {"kind": "view" if key.startswith("ready") else "anim", "key": key, "label": key})
    jobs._run_step(j, {"kind": "view", "key": "ready_up", "label": "ready up"})
    jobs._run_step(j, {"kind": "anim", "key": "hurt:up", "label": "hurt up"})
    assert drawn == ["ready_up", "hurt:up"]


# ---- one scale per direction ---------------------------------------------------------------------------------------------------
def test_a_raised_weapon_or_a_fall_keeps_its_size():
    size = (512, 768)
    standing = cut(size, (216, 100, 296, 699))                         # 600 px tall
    raised = cut(size, (216, 100, 296, 699))
    ImageDraw.Draw(raised).rectangle((250, 20, 262, 100), fill=(200, 200, 210, 255))   # a sword held up over the head: 680 px
    lying = cut(size, (6, 580, 505, 699))                              # 120 px tall
    frames, outside = anim.align_fixed({"right": [standing, raised, lying]}, [0])
    tall = [height(f) for f in frames["right"]]
    assert abs(tall[0] - anim.BATTLE_FIGURE_H) <= 2
    assert tall[1] > tall[0] + 30 and tall[2] < tall[0] / 3            # not shrunk, not blown up
    assert all(anim.figure_box(f)[3] == anim.BASELINE for f in frames["right"]) and outside == {"right": []}
    squeezed = anim.align({"right": [standing, raised, lying]})["right"]
    assert height(squeezed[2]) > 1.5 * tall[2]                          # what one height per frame did to a fall


def test_a_fall_drawn_already_down_is_not_blown_up():
    lying = cut((512, 768), (6, 580, 505, 699))
    frames, _ = anim.align_fixed({"down": [lying, lying]}, [0])
    assert height(frames["down"][0]) < 0.3 * anim.BATTLE_FIGURE_H


def test_a_kneeling_frame_drawn_zoomed_in_is_held_to_a_bodys_height():
    size = (512, 768)
    standing = cut(size, (216, 100, 296, 699))                         # 600 px tall
    kneeling = cut(size, (180, 160, 330, 699))                         # 540 px: drawn nearly as tall as standing
    lying = cut(size, (6, 580, 505, 699))
    frames, _ = anim.align_fixed({"right": [standing, kneeling, kneeling, lying]}, [0], most=[None, 0.8, 0.7, None])
    tall = [height(f) for f in frames["right"]]
    assert abs(tall[1] - 0.8 * anim.BATTLE_FIGURE_H) <= 2 and abs(tall[2] - 0.7 * anim.BATTLE_FIGURE_H) <= 2
    assert abs(tall[3] - 120 * anim.BATTLE_FIGURE_H / 600) <= 2        # under its share: left at the clip's scale
    width = [anim.figure_box(f)[2] - anim.figure_box(f)[0] for f in frames["right"]]
    assert abs(width[1] / tall[1] - 150 / 540) < 0.02                   # shrunk whole, not squashed
    assert anim.align_fixed({"right": [standing, kneeling]}, [0], most=[None, 0.8, 0.7])[0]["right"][1].size  # wrong length: ignored


def test_a_frame_wider_than_the_canvas_is_named():
    standing = cut((600, 300), (270, 20, 330, 269))
    lunge = cut((600, 300), (10, 200, 590, 269))
    _, outside = anim.align_fixed({"right": [standing, lunge]}, [0])
    assert outside == {"right": [1]}


def test_battle_pictures_are_square_and_the_sprite_is_padded_not_stretched():
    assert anim.battle_size((512, 768)) == (624, 624) and anim.battle_size((768, 1152)) == (944, 944)
    sprite = figure((512, 768)).convert("RGB")
    padded = anim.pad_to(sprite, (624, 624))
    assert padded.size == (768, 768) and padded.getpixel((5, 400)) == MAGENTA
    assert anim.pad_to(sprite, (1024, 1536)) is sprite                 # already the shape: left alone


def test_cut_off_and_repeated_frames_are_measured():
    inside, at_edge = cut((200, 300), (60, 40, 140, 280)), cut((200, 300), (60, 0, 140, 280))
    assert not anim.touches_edge(inside) and anim.touches_edge(at_edge)
    frames, _ = anim.align_fixed({"right": [inside, inside, cut((200, 300), (20, 200, 180, 280))]}, [0])
    same, different = anim.frame_overlap(frames["right"])
    assert same == 1.0 and different < 0.5
    assert anim.frame_change(frames["right"])[0] == 0.0


def test_a_pose_that_changes_only_in_colour_is_not_a_repeat():
    """An arm thrust toward the camera, or a burst of light in front of the body, keeps the silhouette but not the colours."""
    plain = cut((200, 300), (60, 40, 140, 280))
    lit = plain.copy()
    ImageDraw.Draw(lit).rectangle((60, 100, 140, 180), fill=(250, 250, 255, 255))
    frames, _ = anim.align_fixed({"right": [plain, lit, lit.copy()]}, [0])
    overlap, change = anim.frame_overlap(frames["right"]), anim.frame_change(frames["right"])
    assert overlap[0] == 1.0 and change[0] > anim.REPEAT_COLOUR                  # the same outline, a new picture
    assert overlap[1] == 1.0 and change[1] < anim.REPEAT_COLOUR                  # drawn twice


# ---- putting a clip together ---------------------------------------------------------------------------------------------------
def test_an_attack_is_drawn_for_the_characters_weapon_and_checked(world, data):
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    j = job()
    animator.make_view(j, lib.get(npc_id), data, "right", 9)
    step = {}
    animator.make_direction(j, step, lib.get(npc_id), data, "attack", "right", 9)
    prompts = [graph_prompt(g) for g in fake.graphs[1:]]
    assert len(prompts) == 4 and "the weapon hand raised high above the shoulder" in prompts[0]      # the sword in the appearance
    assert all("still holding the sword" in text for text in prompts)
    sprite_refs = [Image.open(io.BytesIO(data_)) for name, data_ in fake.files.items() if "anim_front" in name]
    assert sprite_refs[-1].size == anim.battle_size(config.DEFAULTS["quality"]["draft"]["anim"])   # drawn square
    animator.assemble(job(), lib.get(npc_id), data, "attack")
    attack = lib.get(npc_id)["assets"]["animations"]["attack"]
    assert attack["weapon"] == "blade" and attack["weapon_guessed"] is True
    assert attack["figure_h"] == anim.BATTLE_FIGURE_H and attack["experimental"] is True
    assert attack["experimental_directions"] == ["right"] and attack["order"] == ["right"]
    report = attack["report"]
    assert report["directions"]["right"]["frame_overlap"] == [1.0, 1.0, 1.0] and report["directions"]["right"]["cut_off"] == []
    assert any("frames 1 and 2, 2 and 3, 3 and 4 are almost the same pose" in f for f in report["flags"])
    assert not any("legs" in f for f in report["flags"])                    # a pose, not a walk
    first = Image.open(io.BytesIO(lib.read_asset(npc_id, attack["files"]["right"][0])))
    assert abs(height(first) - anim.BATTLE_FIGURE_H) <= 2

    again = FakeComfy()                                                     # a weapon picked in the panel wins over the guess
    anim.Animator(again, lib, copy.deepcopy(config.DEFAULTS)).make_direction(job(weapon="bow"), {}, lib.get(npc_id), data, "attack", "right", 9)
    assert "setting an arrow to the string" in graph_prompt(again.graphs[0])
    anim.Animator(again, lib, copy.deepcopy(config.DEFAULTS)).assemble(job(), lib.get(npc_id), data, "attack")
    attack = lib.get(npc_id)["assets"]["animations"]["attack"]
    assert attack["weapon"] == "bow" and attack["weapon_guessed"] is False


def test_a_drawing_cut_off_at_the_edge_is_flagged(world, data):
    lib, npc_id, job = world
    animator = anim.Animator(FakeComfy(top=0.0), lib, copy.deepcopy(config.DEFAULTS))
    animator.make_view(job(), lib.get(npc_id), data, "right", 9)
    animator.make_direction(job(clips=("guard",)), {}, lib.get(npc_id), data, "guard", "right", 9)
    animator.assemble(job(clips=("guard",)), lib.get(npc_id), data, "guard")
    report = lib.get(npc_id)["assets"]["animations"]["guard"]["report"]
    assert report["directions"]["right"]["cut_off"] == [1, 2, 3, 4]
    assert any("frames 1, 2, 3, 4 run off the edge of the drawing" in f for f in report["flags"])
    assert not any("frames 2 and 3" in f or "frames 3 and 4" in f for f in report["flags"])     # the guard holds its pose
    assert any("frames 1 and 2 are almost the same pose" in f for f in report["flags"])


def test_the_battle_idle_stands_in_its_ready_views(world, data):
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    for view in (anim.FRONT_RELAXED, "right", anim.READY + "down", anim.READY + "right"):
        animator.make_view(job(), lib.get(npc_id), data, view, 9)
    ready = graph_prompt(fake.graphs[2])
    assert "in a ready battle stance, the sword drawn and held ready" in ready and "from the front, facing the camera" in ready
    view = lib.get(npc_id)["assets"]["animation_views"]["ready_down"]
    assert (view["weapon"], view["weapon_word"], view["weapon_guessed"]) == ("blade", "sword", True)
    uploads = list(fake.files)
    assert any("anim_view_front_relaxed" in name for name in uploads) and any("anim_view_right" in name for name in uploads)
    animator.assemble(job(dirs=("down", "right"), clips=("battle_idle",)), lib.get(npc_id), data, "battle_idle")
    idle = lib.get(npc_id)["assets"]["animations"]["battle_idle"]
    views = lib.get(npc_id)["assets"]["animation_views"]
    assert idle["order"] == ["down", "right"] and idle["figure_h"] == anim.BATTLE_FIGURE_H and "front" not in idle
    assert idle["engines"]["down"] == views["ready_down"]["engines"] and len(idle["files"]["down"]) == 4
    still = Image.open(io.BytesIO(lib.read_asset(npc_id, idle["files"]["right"][0])))
    assert abs(height(still) - anim.BATTLE_FIGURE_H) <= 2 and idle["experimental"] is False     # down and right passed (2026-12-10)


def test_a_ready_view_is_drawn_again_for_another_weapon_and_kept_for_the_same(world, data):
    """A battle idle asked for with a bow after a sword's stance draws the stance again; the same weapon reuses it."""
    lib, npc_id, job = world
    fake = FakeComfy()
    animator = anim.Animator(fake, lib, copy.deepcopy(config.DEFAULTS))
    for view in (anim.FRONT_RELAXED, "right", anim.READY + "down"):
        animator.make_view(job(), lib.get(npc_id), data, view, 9)
    drawn = len(fake.graphs)
    animator.make_view(job(), lib.get(npc_id), data, anim.READY + "down", 9)
    assert len(fake.graphs) == drawn                                        # the sword again: kept
    animator.make_view(job(weapon="bow"), lib.get(npc_id), data, anim.READY + "down", 9)
    assert len(fake.graphs) == drawn + 1 and "arrow nocked" in graph_prompt(fake.graphs[-1])
    view = lib.get(npc_id)["assets"]["animation_views"]["ready_down"]
    assert (view["weapon"], view["weapon_guessed"]) == ("bow", False)
    assert not anim._other_weapon({"assets": {"animation_views": {"ready_down": {}}}}, "ready_down", ("bow", "bow", False))

def test_a_direction_that_passed_is_no_longer_experimental(world, data):
    lib, npc_id, job = world
    passed = copy.deepcopy(data)
    passed["animations"]["clips"]["battle_idle"]["passed"] = ["right"]
    animator = anim.Animator(FakeComfy(), lib, copy.deepcopy(config.DEFAULTS))
    for view in (anim.FRONT_RELAXED, "right", anim.READY + "down", anim.READY + "right"):
        animator.make_view(job(), lib.get(npc_id), passed, view, 9)
    animator.assemble(job(dirs=("down", "left", "right"), clips=("battle_idle",)), lib.get(npc_id), passed, "battle_idle")
    idle = lib.get(npc_id)["assets"]["animations"]["battle_idle"]
    assert idle["experimental"] is True and idle["experimental_directions"] == ["down"]     # the mirrored left passed with the right
    passed["animations"]["clips"]["battle_idle"]["passed"] = ["down", "right"]
    animator.assemble(job(dirs=("down", "left", "right"), clips=("battle_idle",)), lib.get(npc_id), passed, "battle_idle")
    assert lib.get(npc_id)["assets"]["animations"]["battle_idle"]["experimental"] is False


# ---- exports -------------------------------------------------------------------------------------------------------------------
def test_a_battle_clip_exports_with_the_hero_at_the_walks_size():
    walk = export.layout(64, 96, figure_height=90)
    battle = export.layout(64, 96, figure_height=90, standing=anim.BATTLE_FIGURE_H)
    assert walk["figure_height"] == battle["figure_height"] == 90
    assert battle["scale"] * anim.BATTLE_FIGURE_H == pytest.approx(walk["scale"] * anim.FIGURE_H)
    room_above = (anim.BASELINE - battle["box"][1]) - anim.BATTLE_FIGURE_H        # canvas rows above the head inside the frame
    assert room_above > 0
