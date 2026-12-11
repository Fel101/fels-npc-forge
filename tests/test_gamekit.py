"""The pixel game kit (npcgen/gamekit.py): game profiles, one export with every part a game needs, and what is missing."""
import base64
import io
import json
import types
import zipfile

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import cli, gamekit, pixelkit, roll
from npcgen.library import Library
from test_kit_pictures import GAME, _expression, _items, portrait

DIRS = ("down", "left", "right", "up")
QWEN_EDIT = "Qwen-Image-Edit 2511 + Lightning"
SENSENOVA = "SenseNova U1.6 Edit"
MY_GAME = {"name": "MyGame", "target": "godot", "palette": "MyGame", "max_colors": 15, "outline": True,
          "field": {"frame": "16x24", "body": "small", "clips": ["walk", "idle"], "feet_gap": 2},
          "battle": {"frame": "96x96", "clips": ["attack", "hurt"], "directions": ["up"], "fit": True, "feet_gap": 10},
          "busts": {"size": "48x48"}, "icons": {"size": "32x32"},
          "engines": {"portrait": "qwen2512", "edit": "qwen2511", "backup": "sensenova", "items": "ming"}}


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def figure(i, top=40, reach=0):
    """A working frame (512 px) with a figure whose feet are on row 480, its head at `top`, stepping with the frame number;
    `reach` raises a weapon above the head."""
    im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x = 216 + 6 * (i % 2)
    d.ellipse([x, top, x + 80, top + 80], fill=(240, 200, 160, 255))                       # head
    d.rectangle([x - 10, top + 80, x + 90, 360], fill=(60, 130, 70, 255))                  # body
    d.rectangle([x + 5, 360, x + 35, 480], fill=(40, 40, 120, 255))                        # legs
    d.rectangle([x + 45 + 8 * i, 360, x + 75 + 8 * i, 480], fill=(40, 40, 120, 255))
    if reach:
        d.rectangle([x + 90, top - reach, x + 100, top + 120], fill=(160, 160, 175, 255))  # a raised sword
    return im


def _clip(lib, npc_id, stored, dirs, frames=4, top=40, reach=0, engine=QWEN_EDIT, **meta):
    files = {}
    for d in dirs:
        files[d] = []
        for i in range(frames):
            rel = f"animations/{stored}/{d}_{i}.png"
            lib.write_asset(npc_id, rel, _png(figure(i, top, reach if i == 1 else 0)))
            files[d].append(rel)
    entry = {"kind": "generated", "label": stored, "fps": 8, "loop": True, "frames": frames, "canvas": 512, "created": "2026-12-10",
             "order": list(dirs), "files": files, "engines": {d: [engine] for d in dirs}, "experimental": False, **meta}
    lib.update(npc_id, lambda n: n["assets"].setdefault("animations", {}).update({stored: entry}))


def hero(tmp_path, battle=True, small=True, faces=True, palette=True):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "fantasy", "style": "pixel", "seed": 1, "appearance": {},
                      "profile": {"first_name": "Kael", "last_name": "Dorn", "age": 20, "gender": "male", "occupation": "squire"}})
    i = npc["id"]
    if small:
        _clip(lib, i, "small_walk", DIRS, top=200, engine=SENSENOVA, clip="walk", body="small", experimental_directions=[],
              mirrored={"left": "right"})
        _clip(lib, i, "small_idle", DIRS, top=200, kind="procedural", clip="idle", body="small", front="small", fps=5)
    _clip(lib, i, "walk", DIRS, mirrored={"left": "right"})
    _clip(lib, i, "idle", DIRS, kind="procedural", front="relaxed", fps=5)
    if battle:
        for clip in ("attack", "hurt"):
            _clip(lib, i, clip, ["up", "right"], top=150, reach=120 if clip == "attack" else 0, figure_h=330, loop=False,
                  experimental=True, experimental_directions=["right"])
    if faces:
        lib.write_asset(i, "portrait.png", _png(portrait()))
        lib.write_asset(i, "expressions/happy.png", _png(_expression((250, 250, 250))))
        lib.update(i, lambda n: n["assets"].update(
            portrait={"file": "portrait.png", "seed": 3, "engine": "Qwen-Image 2512 + Lightning"},
            expressions={"happy": {"file": "expressions/happy.png", "seed": 4, "engine": QWEN_EDIT}}))
    if palette:
        pixelkit.PaletteStore(lib.root).save("MyGame", GAME, "test")
    return lib, lib.get(i)


def _rgba(data):
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"))


def _rows(data):
    alpha = _rgba(data)[..., 3]
    ys = np.flatnonzero(alpha.any(1))
    return int(ys[0]), int(ys[-1])


# ---- profiles -------------------------------------------------------------------------------------------------------------
def test_the_built_in_profiles_read_and_a_saved_one_round_trips(tmp_path):
    data = roll.load_data()
    store = gamekit.ProfileStore(tmp_path)
    names = [p["name"] for p in store.list(data)]
    assert names == ["16-bit, 32x48", "RPG Maker MZ"]
    saved = store.save(MY_GAME, data)
    assert saved["field"] == {"frame": "16x24", "body": "small", "clips": ["walk", "idle"], "directions": list(DIRS),
                              "figure_height": None, "feet_gap": 2, "fit": False}
    assert saved["battle"]["directions"] == ["up"] and saved["engines"]["backup"] == "sensenova"
    assert store.get("mygame", data) == saved                                       # case does not matter
    assert [p["name"] for p in store.list(data)] == ["16-bit, 32x48", "RPG Maker MZ", "MyGame"]
    with pytest.raises(ValueError, match="built-in profile's name"):
        store.save({**MY_GAME, "name": "rpg maker mz"}, data)
    with pytest.raises(ValueError, match="built in and cannot be deleted"):
        store.delete("RPG Maker MZ")
    assert store.delete("MYGAME") == "MyGame" and len(store.list(data)) == 2
    with pytest.raises(KeyError):
        store.delete("MyGame")


@pytest.mark.parametrize("change, words", [
    ({"target": "gameboy"}, "Unknown target"),
    ({"battle": {"body": "small"}}, "small body is for field sprites"),
    ({"field": {"body": "small", "clips": ["walk", "battle_idle"]}}, "unknown .battle_idle."),
    ({"field": {"clips": ["attack"]}}, "unknown 'attack'"),
    ({"field": {"frame": "4x4"}}, "frame size"),
    ({"palette": None}, "needs a palette"),
    ({"engines": {"edit": "qwen2512"}}, "not an edit engine"),
    ({"engines": {"video": "x"}}, "unknown video"),
    ({"name": ""}, "name is 1 to 60"),
    ({"target": "rpgmaker", "field": {"directions": ["down"]}}, "all four directions"),
    ({"target": "rpgmaker", "busts": {"size": 48}}, "144x144"),
    ({"busts": {"expressions": ["portrait", "grumpy"]}}, "busts expressions: unknown 'grumpy'"),
])
def test_profiles_that_cannot_work_are_refused_in_words(change, words):
    with pytest.raises(ValueError, match=words):
        gamekit.clean_profile({**MY_GAME, **change}, roll.load_data())


# ---- the Godot kit --------------------------------------------------------------------------------------------------------
def test_a_godot_kit_has_each_part_in_its_folder_one_spriteframes_each_and_no_clip_extras(tmp_path):
    lib, npc = hero(tmp_path)
    lib_, store, things = _items(tmp_path / "items")
    files = gamekit.build(lib, npc, MY_GAME, store=store, items=things)
    kit = json.loads(files["kit.json"])
    assert set(kit["parts"]) == {"field", "battle", "busts", "icons"} and kit["target"] == "godot"
    assert {"field/kael-dorn_field.tres", "battle/kael-dorn_battle.tres", "busts/kael-dorn_busts.tres", "preview.html",
            "field/kael-dorn_small_walk_down.png", "battle/kael-dorn_attack.png",
            "icons/kael-dorn-icons.png"} <= set(files)
    assert not [n for n in files if n.endswith("preview.html") and n != "preview.html"]      # one preview, at the top
    assert not [n for n in files if n.endswith(".tres") and not n.endswith(("_field.tres", "_battle.tres", "_busts.tres"))]
    tres = files["field/kael-dorn_field.tres"].decode()
    assert '&"walk_down"' in tres and '&"idle_up"' in tres and "small_walk" not in tres.split("[resource]")[1]
    assert 'path="res://kael-dorn/field/kael-dorn_small_walk_down.png"' in tres
    assert kit["parts"]["field"]["clips"]["walk"]["animations"]["walk_down"] == "small_walk_down"
    assert sorted(kit["files"]) == sorted(files)


def test_every_clip_of_a_part_has_one_figure_height_and_the_feet_on_one_row(tmp_path):
    lib, npc = hero(tmp_path)
    files = gamekit.build(lib, npc, MY_GAME)
    field = json.loads(files["kit.json"])["parts"]["field"]
    assert field["frame"] == [16, 24] and field["feet_gap"] == 2 and field["anchor"] == [8, 22]
    walk, idle = _rows(files["field/kael-dorn_small_walk_down.png"]), _rows(files["field/kael-dorn_small_idle_down.png"])
    assert walk[1] == idle[1] and abs((walk[1] - walk[0]) - (idle[1] - idle[0])) <= 1     # the same size, the same feet
    battle = json.loads(files["kit.json"])["parts"]["battle"]
    attack = json.loads(files["battle/kael-dorn_attack.json"])["figure"]
    hurt = json.loads(files["battle/kael-dorn_hurt.json"])["figure"]
    assert battle["figure_height"] == attack["figure_height"] == hurt["figure_height"] < 86     # fitted to the raised sword
    assert attack["cut_off"] == {"up": 0.0}


def test_one_colour_limit_is_shared_by_the_whole_part_and_every_pixel_is_in_the_palette(tmp_path):
    lib, npc = hero(tmp_path)
    files = gamekit.build(lib, npc, {**MY_GAME, "max_colors": 5})
    for part in ("field", "battle"):
        pngs = [Image.open(io.BytesIO(d)) for n, d in files.items() if n.startswith(part + "/") and n.endswith(".png")]
        assert pixelkit.check(pngs, pixelkit.Palette(GAME))["in_palette"]
        used = {tuple(c) for im in pngs for c in np.asarray(im.convert("RGBA")).reshape(-1, 4) if c[3]}
        assert len(used) <= 5
    kit = json.loads(files["kit.json"])
    assert kit["palette"]["name"] == "MyGame" and len(kit["parts"]["field"]["palette"]["colors"]) <= 5


def test_what_is_missing_is_named_and_what_to_look_at_is_listed(tmp_path):
    lib, npc = hero(tmp_path, battle=False)
    lib.update(npc["id"], lambda n: (n["assets"]["animations"]["small_idle"].update(front="sprite", stale=True),
                                     n["assets"].pop("expressions")))
    lib.update(npc["id"], lambda n: n["assets"]["animations"]["small_walk"].update(experimental_directions=["left", "right"]))
    kit = json.loads(gamekit.build(lib, lib.get(npc["id"]), {**MY_GAME, "battle": {**MY_GAME["battle"], "clips": ["attack", "guard"]}})
                     ["kit.json"])
    assert "No attack yet: make it in the Animation panel" in kit["missing"]
    assert "No guard yet: make it in the Animation panel" in kit["missing"]
    notes = "\n".join(kit["notes"])
    assert "The walk cycle, small body from the side is experimental" in notes
    assert "idle (breathing), small body is out of date" in notes
    assert "front still stands in the sprite's A-pose" in notes and "make it again" in notes
    assert "Only the portrait has a dialog face" in notes
    assert "No item icons" in notes
    assert "battle" not in kit["parts"]


def test_a_profile_asking_only_for_faces_the_character_lacks_gets_none_not_every_face(tmp_path):
    lib, npc = hero(tmp_path)                                               # the portrait and happy
    files = gamekit.build(lib, npc, {**MY_GAME, "busts": {"size": "48x48", "expressions": ["angry"]}})
    kit = json.loads(files["kit.json"])
    assert "busts" not in kit["parts"] and not [n for n in files if n.startswith("busts/")]
    assert "No angry picture for a dialog face: make it in the Expressions panel" in kit["missing"]
    assert {"field", "battle"} <= set(kit["parts"])


def test_items_with_no_picture_to_cut_an_icon_from_leave_the_rest_of_the_kit(tmp_path):
    lib, npc = hero(tmp_path)
    _, store, things = _items(tmp_path / "items")
    bare = [{**thing, "assets": {}} for thing in things]                    # no main pictures
    files = gamekit.build(lib, npc, MY_GAME, store=store, items=bare)
    kit = json.loads(files["kit.json"])
    assert set(kit["parts"]) == {"field", "battle", "busts"}
    assert any(m.startswith("No icon could be made") and "no main picture yet" in m for m in kit["missing"])

def test_faces_that_cannot_be_cut_out_leave_the_rest_of_the_kit(tmp_path):
    lib, npc = hero(tmp_path)
    noisy = Image.fromarray(np.random.default_rng(1).integers(0, 255, (512, 512, 3), dtype=np.uint8), "RGB").convert("RGBA")
    lib.write_asset(npc["id"], "portrait.png", _png(noisy))
    lib.write_asset(npc["id"], "expressions/happy.png", _png(noisy))
    kit = json.loads(gamekit.build(lib, lib.get(npc["id"]), MY_GAME)["kit.json"])
    assert set(kit["parts"]) == {"field", "battle"}
    assert any(m.startswith("No bust could be made") and "could not be cut out" in m for m in kit["missing"])


def test_an_rpg_maker_kit_names_what_the_palette_had_no_colour_for_as_a_godot_kit_does(tmp_path):
    lib, npc = hero(tmp_path, small=False)
    pixelkit.PaletteStore(lib.root).save("Greens", ["#0b2a12", "#1f5a2a", "#3f9a4a", "#9be08a"], "test")
    godot = gamekit.resolve(MY_GAME, lib.root, roll.load_data())
    godot = {**godot, "palette": "Greens", "field": {**godot["field"], "body": "normal"}, "busts": None, "icons": None}
    rpg = {**gamekit.resolve("RPG Maker MZ", lib.root, roll.load_data()), "palette": "Greens", "busts": None}

    def colour_notes(profile):
        files = gamekit.build(lib, npc, profile)
        notes = json.loads(files["kit.json"])["notes"]
        return files, {n.split(":")[0] for n in notes if " of the figure, " in n}

    _, parts = colour_notes(godot)
    assert parts == {"Field", "Battle"}
    files, parts = colour_notes(rpg)
    assert parts == {"Field", "Battle"}                                     # the packed sheets keep their reports
    assert "characters/kael-dorn_walk_palette.json" in files and "sv_actors/kael-dorn_attack_palette.json" in files

def test_engines_other_than_the_profiles_are_noted_and_the_backup_is_not(tmp_path):
    lib, npc = hero(tmp_path, small=False)
    profile = {**MY_GAME, "field": {**MY_GAME["field"], "body": "normal"}}
    kit = json.loads(gamekit.build(lib, npc, profile)["kit.json"])
    assert not [n for n in kit["notes"] if "not this profile's" in n]                # Qwen 2511, and SenseNova as the backup
    lib.update(npc["id"], lambda n: n["assets"]["animations"]["walk"].update(engines={d: ["MOSS-Image Edit (built in)"] for d in DIRS}))
    kit = json.loads(gamekit.build(lib, lib.get(npc["id"]), profile)["kit.json"])
    assert [n for n in kit["notes"] if "not this profile's" in n] == [
        "the walk cycle from the front, the walk cycle from the side and the walk cycle from behind were drawn by MOSS-Image Edit "
        "(built in), not this profile's Qwen-Image-Edit 2511 + Lightning or SenseNova U1.6 Edit"]
    assert kit["provenance"]["engines"] and kit["provenance"]["note"].startswith("AI-generated")


def test_a_kit_with_nothing_in_it_is_refused_and_an_unsaved_palette_is_named(tmp_path):
    lib, npc = hero(tmp_path, battle=False, small=False, faces=False)
    lib.update(npc["id"], lambda n: n["assets"].pop("animations"))
    with pytest.raises(ValueError, match="Nothing to put in the MyGame kit yet: No walk cycle, small body yet"):
        gamekit.build(lib, lib.get(npc["id"]), MY_GAME)
    with pytest.raises(ValueError, match="No game profile called 'Nope'"):
        gamekit.build(lib, npc, "Nope")
    with pytest.raises(ValueError, match="No saved palette called 'Other'"):
        gamekit.build(lib, npc, {**MY_GAME, "palette": "Other"})


def test_the_preview_shows_every_part_at_4x(tmp_path):
    lib, npc = hero(tmp_path)
    page = gamekit.build(lib, npc, MY_GAME)["preview.html"].decode()
    data = json.loads(page.split("const DATA = ", 1)[1].split(";\n", 1)[0])
    assert data["scale"] == 4 and [p["title"] for p in data["parts"]] == ["Field", "Battle", "Dialog faces"]
    walk = next(a for a in data["parts"][0]["anims"] if a["name"] == "walk_right")
    assert walk["image"] == "field/kael-dorn_small_walk_right.png" and walk["cells"] == [[0, 0], [16, 0], [32, 0], [48, 0]]
    assert "<script>alert" not in page


def test_the_page_sees_the_same_kit_with_its_pictures_inlined(tmp_path):
    lib, npc = hero(tmp_path)
    files = gamekit.build(lib, npc, MY_GAME)
    seen = gamekit.look(lib, npc, MY_GAME)
    record = json.loads(files["kit.json"])
    assert seen["kit"]["parts"] == record["parts"] and seen["kit"]["missing"] == record["missing"]
    assert [p["title"] for p in seen["preview"]["parts"]] == ["Field", "Battle", "Dialog faces"]
    for part in seen["preview"]["parts"]:
        for anim in part["anims"]:
            url = seen["images"][anim["image"]]
            assert url.startswith("data:image/png;base64,") and base64.b64decode(url.split(",", 1)[1]) == files[anim["image"]]


# ---- RPG Maker MZ ---------------------------------------------------------------------------------------------------------
def test_rpg_maker_mz_gets_a_character_sheet_a_face_sheet_and_a_side_view_battler(tmp_path):
    lib, npc = hero(tmp_path, small=False)
    files = gamekit.build(lib, npc, "RPG Maker MZ")
    kit = json.loads(files["kit.json"])
    sheet = _rgba(files["characters/$kael-dorn.png"])
    assert sheet.shape == (192, 144, 4)                                              # 3 frames x 4 rows of 48x48
    for row in range(4):
        for col in range(3):
            assert sheet[row * 48:(row + 1) * 48, col * 48:(col + 1) * 48, 3].any()
    field = kit["parts"]["field"]
    assert field["rows"] == list(DIRS) and field["frames_from_clip"] == [0, 1, 2] and field["played"] == [1, 2, 1, 0]
    faces = _rgba(files["faces/kael-dorn.png"])
    assert faces.shape == (288, 576, 4) and kit["parts"]["busts"]["faces"]["happy"] == {"file": "faces/kael-dorn.png", "index": 1}
    assert faces[:144, 144:288, 3].any() and not faces[144:, :, 3].any()
    battler = _rgba(files["sv_actors/kael-dorn.png"])
    assert battler.shape == (384, 576, 4)
    motions = kit["parts"]["battle"]["motions"]
    assert list(motions)[:4] == ["walk", "wait", "chant", "guard"] and len(motions) == 18
    assert motions["thrust"] == {"index": 6, "loops": False, "from": "attack", "frames": [0, 1, 2], "facing": "left",
                                 "stand_in": False}
    assert motions["escape"]["facing"] == "right" and motions["escape"]["from"] == "walk"
    thrust = battler[0:64, 192:384]                                                  # motion 6: column block 1, row 0
    assert thrust[..., 3].any()
    assert any("stands in the" in m and "chant" in m for m in kit["missing"])        # no cast or battle idle made yet
    assert not [n for n in files if n.startswith(("field/", "battle/"))]


def test_rpg_maker_battlers_face_left_mirrored_from_a_right_side_pose(tmp_path):
    lib, npc = hero(tmp_path, small=False)
    files = gamekit.build(lib, npc, "RPG Maker MZ")
    battler = _rgba(files["sv_actors/kael-dorn.png"])
    thrust = battler[0:64, 192 + 64:192 + 128]                                       # its raised-sword frame
    sword = np.flatnonzero(thrust[..., 3].any(0))
    body = np.flatnonzero(thrust[40:, :, 3].any(0))
    assert sword.size and body.size
    centre = (body[0] + body[-1]) / 2
    assert sword[0] < centre                                                          # the sword is out in front, to the left


# ---- the command line and saved profiles ---------------------------------------------------------------------------------
def test_the_command_line_saves_a_profile_and_writes_a_kit(tmp_path, capsys):
    lib, npc = hero(tmp_path)
    data = roll.load_data()
    app = types.SimpleNamespace(lib=lib, items=None)
    source = tmp_path / "mygame.json"
    source.write_text(json.dumps({k: v for k, v in MY_GAME.items() if k != "name"}), encoding="utf-8")
    parse = cli.build_parser(data).parse_args
    assert cli.cmd_game_profile(parse(["game-profile", "save", "MyGame", str(source)]), data, app) == 0
    assert cli.cmd_game_profile(parse(["game-profile", "list"]), data, app) == 0
    out = capsys.readouterr().out
    assert "Saved MyGame" in out and "MyGame (saved): Godot 4, palette MyGame; field 16x24, battle 96x96, busts 48x48" in out
    assert cli.cmd_kit(parse(["kit", npc["id"], "--profile", "mygame", "--out", str(tmp_path / "kit")]), data, app) == 0
    out = capsys.readouterr().out
    assert "Kael Dorn: the MyGame kit (Godot 4)" in out and "field: 16x24, walk, idle" in out
    assert (tmp_path / "kit" / "kit.json").exists() and (tmp_path / "kit" / "field" / "kael-dorn_field.tres").exists()
    with pytest.raises(SystemExit, match="No game profile called"):
        cli.cmd_kit(parse(["kit", npc["id"], "--profile", "nope", "--out", str(tmp_path / "x")]), data, app)


def test_a_zipped_kit_keeps_its_folders(tmp_path):
    from npcgen import export
    lib, npc = hero(tmp_path)
    with zipfile.ZipFile(io.BytesIO(export.to_zip(gamekit.build(lib, npc, MY_GAME)))) as z:
        names = z.namelist()
    assert "kit.json" in names and "field/kael-dorn_field.tres" in names and "busts/kael-dorn_busts.png" in names
