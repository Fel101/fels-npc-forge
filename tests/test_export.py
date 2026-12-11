import io
import json
import types

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import cli, engines, export, media, pixelkit, roll
from npcgen.library import Library

DIRS = ("down", "left", "right", "up")


def frame_png(i, canvas=512):
    """A coloured figure that shifts a little with the frame number, on a transparent working-resolution canvas."""
    im = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x = 200 + 10 * i
    d.rectangle([x, 60, x + 110, 300], fill=(30, 110, 60, 255))
    d.ellipse([x + 15, 20, x + 95, 100], fill=(200, 60, 40, 255))
    d.rectangle([x + 20, 300, x + 90, 480], fill=(40, 40, 120, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _walk_npc(tmp_path, style="pixel"):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "modern", "style": style, "seed": 1,
                      "profile": {"first_name": "Maya", "last_name": "Okafor", "age": 30, "gender": "female", "occupation": "barista"},
                      "appearance": {}})
    files = {d: [] for d in DIRS}
    for d in DIRS:
        for i in range(4):
            rel = f"animations/walk/{d}_{i}.png"
            lib.write_asset(npc["id"], rel, frame_png(i))
            files[d].append(rel)
    meta = {"kind": "generated", "label": "Walk cycle", "fps": 8, "loop": True, "frames": 4, "canvas": 512, "created": "2026-09-18",
            "order": list(DIRS), "files": files, "mirrored": {"left": "right"},
            "directions": {"down": {"seed": 11}, "right": {"seed": 22}, "up": {"seed": 33}}}
    lib.update(npc["id"], lambda n: n["assets"].update(animations={"walk": meta}))
    return lib, lib.get(npc["id"])


@pytest.fixture()
def world(tmp_path):
    return _walk_npc(tmp_path)


def test_grid4_preset_lays_out_rows_down_left_right_up(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "grid4")
    sheet = Image.open(io.BytesIO(files["hero-walk.png"]))
    assert sheet.size == (4 * 256, 4 * 256)                                            # 4 frames x 4 rows of 256px
    atlas = json.loads(files["hero-walk.json"])
    rows = [a["y"] // 256 for a in atlas["animations"].values()]
    assert list(atlas["animations"]) == ["walk_down", "walk_left", "walk_right", "walk_up"] and rows == [0, 1, 2, 3]
    assert atlas["frame"] == [256, 256] and atlas["anchor"] == [128, 240]
    alpha = np.asarray(sheet)[..., 3]
    for row in range(4):
        for col in range(4):
            assert alpha[row * 256:(row + 1) * 256, col * 256:(col + 1) * 256].any()      # every cell holds a figure


def test_grid4_needs_exactly_four_frames(world):
    lib, npc = world
    lib.update(npc["id"], lambda n: n["assets"]["animations"]["walk"].update(frames=8))
    with pytest.raises(ValueError, match="needs 4 frames"):
        export.build(lib, lib.get(npc["id"]), "walk", "grid4")


def test_atlas_preset_records_provenance_and_a_preview_page(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "atlas", {"frame": 128})
    assert set(files) == {"maya-okafor_walk.png", "maya-okafor_walk.json", "preview.html"}
    atlas = json.loads(files["maya-okafor_walk.json"])
    assert atlas["provenance"]["model"] == "Unknown"
    assert atlas["provenance"]["verdict"] == "unclear" and atlas["provenance"]["unknown"]
    assert atlas["provenance"]["seeds"] == {"down": 11, "right": 22, "up": 33}
    assert atlas["animations"]["walk_right"]["rects"][2] == [2 * 128, 2 * 128, 128, 128]
    page = files["preview.html"].decode()
    assert "Maya Okafor" in page and "walk_up" in page and "maya-okafor_walk.png" in page


def test_qwen_and_fallback_provenance_follows_only_the_exported_directions(world):
    lib, npc = world
    qwen = engines.EDIT_ENGINES["qwen2511"]["label"]
    clip = npc["assets"]["animations"]["walk"]
    clip["engines"] = {"down": ["Mage-Flow-Edit"], "left": [qwen], "right": [qwen], "up": [qwen]}
    clip["directions"]["right"]["engines"] = ["Mage-Flow-Edit"]  # an unassembled rerun
    selected = export.build(lib, npc, "walk", "godot", {"dirs": ["left"]})
    provenance = json.loads(selected["maya-okafor_walk.json"])["provenance"]
    assert provenance["engines"] == [qwen] and provenance["verdict"] == "yes"
    assert [(row["id"], row["licence"], row["effective"]) for row in provenance["models"]] == [("qwen2511", "Apache-2.0", "yes")]
    assert media.read_label(selected["maya-okafor_walk.png"])["models"] == [qwen]
    mixed = export.build(lib, npc, "walk", "godot", {"dirs": ["down", "up"]})
    provenance = json.loads(mixed["maya-okafor_walk.json"])["provenance"]
    assert provenance["verdict"] == "unclear" and provenance["models"][0]["id"] == "mage"
    assert "research" in provenance["models"][0]["licence"]
    assert media.read_label(mixed["maya-okafor_walk_down.png"])["models"] == ["Mage-Flow-Edit"]
    assert media.read_label(mixed["maya-okafor_walk_up.png"])["models"] == [qwen]


def test_godot_preset_writes_a_godot_4_spriteframes_resource(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "godot", {"frame": 48, "dirs": ["right"], "name": "maya", "res_path": "res://assets/units"})
    assert set(files) == {"maya_walk.png", "maya_walk.json", "maya.tres", "preview.html"}          # one direction: name is just 'walk'
    tres = files["maya.tres"].decode()
    assert tres.startswith('[gd_resource type="SpriteFrames" load_steps=6 format=3]')             # 1 texture + 4 regions + the resource
    assert '[ext_resource type="Texture2D" path="res://assets/units/maya_walk.png" id="tex_walk"]' in tres
    assert 'region = Rect2(96, 0, 48, 48)' in tres and '"name": &"walk"' in tres and '"speed": 8.0' in tres and '"loop": true' in tres
    assert Image.open(io.BytesIO(files["maya_walk.png"])).size == (4 * 48, 48)

    multi = export.build(lib, npc, "walk", "godot", {"frame": 32, "dirs": ["down", "up"], "name": "maya"})
    assert {"maya_walk_down.png", "maya_walk_up.png"} <= set(multi) and '&"walk_down"' in multi["maya.tres"].decode()


def test_unity_preset_has_atlas_rects_animation_order_timing_and_provenance(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "unity", {"frame": 64})
    metadata = json.loads(files["maya-okafor_walk.json"])
    assert metadata["format"] == "NPCForgeUnityAtlas"
    assert metadata["texture"] == "maya-okafor_walk.png" and metadata["frameSize"] == {"width": 64, "height": 64}
    assert metadata["textureSize"] == {"width": 256, "height": 256} and metadata["rectOrigin"] == "bottom-left"
    assert metadata["animations"][0] == {"name": "walk_down", "direction": "down",
                                        "frames": [f"walk_down_{i:03d}" for i in range(4)], "frameRate": 8, "loop": True}
    assert metadata["sprites"][4]["rect"] == {"x": 0, "y": 128, "width": 64, "height": 64}
    assert metadata["provenance"]["seeds"] == {"down": 11, "right": 22, "up": 33}
    assert Image.open(io.BytesIO(files["maya-okafor_walk.png"])).size == (4 * 64, 4 * 64)


def test_aseprite_preset_writes_hash_frames_tags_timing_and_provenance(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "aseprite", {"frame": 32})
    data = json.loads(files["maya-okafor_walk.json"])
    assert len(data["frames"]) == 16
    assert data["frames"]["frame_0000"]["frame"] == {"x": 0, "y": 0, "w": 32, "h": 32}
    assert data["frames"]["frame_0000"]["duration"] == 125
    assert [(tag["name"], tag["from"], tag["to"]) for tag in data["meta"]["frameTags"]] == [
        (f"walk_{direction}", i * 4, i * 4 + 3) for i, direction in enumerate(DIRS)]
    assert data["meta"]["size"] == {"w": 128, "h": 128}
    assert data["meta"]["npcforge"]["animations"][0] == {"name": "walk_down", "direction": "down", "frames": 4, "fps": 8, "loop": True}
    assert data["meta"]["npcforge"]["provenance"]["npc_id"] == npc["id"]
    assert Image.open(io.BytesIO(files["maya-okafor_walk.png"])).size == (128, 128)


def test_small_pixel_art_frames_are_snapped_to_a_palette_with_hard_alpha(world):
    lib, npc = world
    sheet = Image.open(io.BytesIO(export.build(lib, npc, "walk", "atlas", {"frame": 48, "colors": 6})["maya-okafor_walk.png"]))
    a = np.asarray(sheet)
    assert set(np.unique(a[..., 3])) <= {0, 255}
    assert len({tuple(p) for p in a[a[..., 3] == 255][:, :3]}) <= 6


@pytest.mark.parametrize("style,auto", [("pixel", True), ("pixel8", True), ("voxel", False), ("semi_real", False)])
def test_small_frames_auto_pixelate_only_for_the_pixel_art_styles(tmp_path, style, auto):
    """8-bit pixel art is as much a pixel-grid style as the 16-bit one and must get the same auto-pixelate export
    treatment; a blocky-but-not-pixel style like voxel must not."""
    lib, npc = _walk_npc(tmp_path, style)
    sheet = Image.open(io.BytesIO(export.build(lib, npc, "walk", "atlas", {"frame": 48, "colors": 6})["maya-okafor_walk.png"]))
    colours = len({tuple(p) for p in np.asarray(sheet)[np.asarray(sheet)[..., 3] == 255][:, :3]})
    assert (colours <= 6) == auto, (style, colours)


def test_a_small_face_keeps_its_own_colour_beside_a_robe_of_many_shades():
    """A median cut by pixel count gave a robe that filled the figure most of the palette and turned a face olive."""
    rng = np.random.default_rng(7)
    a = np.zeros((128, 128, 4), np.uint8)
    a[8:120, 24:104, :3] = np.stack([rng.integers(10, 60, (112, 80)), rng.integers(70, 200, (112, 80)),
                                    rng.integers(10, 60, (112, 80))], axis=-1)        # a green robe in many shades
    a[8:120, 24:104, 3] = 255
    skin = np.array([196, 140, 100])
    a[10:20, 56:72, :3] = skin + rng.integers(-6, 7, (10, 16, 3))                     # a face, 2% of the figure
    snapped = np.asarray(export.pixelate(Image.fromarray(a, "RGBA"), 8))[10:20, 56:72, :3].astype(int)
    assert np.abs(snapped - skin).max() < 25
    assert snapped[..., 0].mean() > snapped[..., 1].mean() + 30                     # still warm, not olive


def test_pixelate_can_add_a_dark_outline_around_the_figure():
    im = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle([5, 5, 10, 10], fill=(200, 200, 60, 255))
    plain, outlined = export.pixelate(im, 4), export.pixelate(im, 4, outline=True)
    assert (np.asarray(outlined)[..., 3] > 0).sum() > (np.asarray(plain)[..., 3] > 0).sum()


def test_clear_errors_for_unknown_presets_clips_and_directions(world):
    lib, npc = world
    with pytest.raises(ValueError, match="Unknown export preset"):
        export.build(lib, npc, "walk", "unrecognized")
    with pytest.raises(ValueError, match="no finished 'run'"):
        export.build(lib, npc, "run", "atlas")
    lib.update(npc["id"], lambda n: n["assets"]["animations"]["walk"]["files"].pop("up"))
    with pytest.raises(ValueError, match="no frames for: up"):
        export.build(lib, lib.get(npc["id"]), "walk", "grid4")


def test_zip_round_trip(world):
    import zipfile
    lib, npc = world
    files = export.build(lib, npc, "walk", "atlas")
    with zipfile.ZipFile(io.BytesIO(export.to_zip(files))) as z:
        assert set(z.namelist()) == set(files)


def test_export_names_cannot_escape_or_inject_preview_markup(world, tmp_path):
    lib, npc = world
    files = export.build(lib, npc, "walk", "atlas", {"name": "../</script><script>alert(1)</script>"})
    assert all("/" not in name and "\\" not in name and ".." not in name for name in files)
    assert b"</script><script>" not in files["preview.html"]
    with pytest.raises(ValueError, match="Unsafe export"):
        export.to_zip({"../escape.txt": b"nope"})
    with pytest.raises(ValueError, match="Unsafe export"):
        export.write_dir({"../escape.txt": b"nope"}, tmp_path / "out")
    assert not (tmp_path / "escape.txt").exists()


def test_godot_resource_path_cannot_inject_properties(world):
    lib, npc = world
    with pytest.raises(ValueError, match="safe res://"):
        export.build(lib, npc, "walk", "godot", {"res_path": 'res://sprites"\nscript = evil'})


def _cutout_npc(tmp_path, frames=24):
    """A character with a cut-out walk as Forge stores it: side views only, the left one mirrored, and the motion block."""
    lib, npc = _walk_npc(tmp_path, style="semi_real")
    files = {d: [] for d in ("left", "right")}
    for d in files:
        for i in range(frames):
            rel = f"animations/walk_cutout/{d}_{i}.png"
            lib.write_asset(npc["id"], rel, frame_png(i % 4))
            files[d].append(rel)
    meta = {"kind": "rigged", "label": "Walk, cut-out (side views)", "fps": 22.43, "loop": True, "frames": frames, "canvas": 512,
            "created": "2026-12-03", "gait": "normal", "order": ["left", "right"], "files": files, "mirrored": {"left": "right"},
            "motion": {"distance_per_loop": 313.2, "loop_seconds": 1.07, "canvas": 512, "baseline": 480}}
    lib.update(npc["id"], lambda n: n["assets"]["animations"].update(walk_cutout=meta))
    return lib, lib.get(npc["id"])


def test_a_cut_out_walk_exports_24_frames_and_how_far_it_travels(tmp_path):
    lib, npc = _cutout_npc(tmp_path)
    files = export.build(lib, npc, "walk_cutout", "godot", {"frame": 128})
    assert set(files) == {"maya-okafor_walk_cutout_left.png", "maya-okafor_walk_cutout_right.png", "maya-okafor_walk_cutout.json",
                          "maya-okafor.tres", "preview.html"}
    assert Image.open(io.BytesIO(files["maya-okafor_walk_cutout_right.png"])).size == (24 * 128, 128)
    tres = files["maya-okafor.tres"].decode()
    assert tres.count('"texture": SubResource("AtlasTexture_walk_cutout_right_') == 24 and '"speed": 22.4' in tres
    atlas = json.loads(files["maya-okafor_walk_cutout.json"])
    assert atlas["columns"] == 24 and atlas["anchor"] == [64, 120]
    motion = atlas["motion"]                                         # at the exported size: 313.2 px at 512 is 78.3 px at 128
    assert motion == {"distance_per_loop": 78.3, "distance_per_frame": 3.2625, "loop_seconds": 1.07, "pixels_per_second": 73.178,
                      "baseline": 120, "direction_x": {"walk_cutout_left": -1, "walk_cutout_right": 1}}
    one = json.loads(export.build(lib, npc, "walk_cutout", "godot", {"frame": 192, "dirs": ["right"]})["maya-okafor_walk_cutout.json"])
    assert one["motion"]["distance_per_loop"] == 117.45 and one["motion"]["direction_x"] == {"walk_cutout_right": 1}
    assert json.loads(export.build(lib, npc, "walk_cutout", "unity")["maya-okafor_walk_cutout.json"])["motion"]["distance_per_loop"] == 78.3
    aseprite = json.loads(export.build(lib, npc, "walk_cutout", "aseprite")["maya-okafor_walk_cutout.json"])
    assert aseprite["meta"]["npcforge"]["motion"]["distance_per_frame"] == 3.2625 and len(aseprite["frames"]) == 48
    assert "motion" not in json.loads(export.build(lib, npc, "walk", "atlas")["maya-okafor_walk.json"])   # the AI walk walks on the spot


def test_the_hero_sheet_refuses_a_cut_out_walk_and_says_which_presets_take_it(tmp_path):
    lib, npc = _cutout_npc(tmp_path, frames=12)
    with pytest.raises(ValueError, match=r"needs 4 frames in each of down, left, right, up, and the cut-out walk has side views "
                                         r"only \(left, right\) with 12 frames: export it with the Generic atlas, Godot, Unity or Aseprite"):
        export.build(lib, npc, "walk_cutout", "grid4")


# ---- a game's own palette (the pixel game kit, step 2) ------------------------------------------------------------------
GAME = ["#1a1c2c", "#2f5d3a", "#a8432f", "#2f4a7a", "#c68a63", "#f2d3b3", "#ffffff"]


def _pixels(png_bytes):
    a = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))
    return a, {"#%02x%02x%02x" % tuple(int(v) for v in c) for c in a[a[..., 3] > 0][:, :3]}


def test_an_export_in_a_games_palette_uses_only_its_colours_and_says_how_it_went(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "godot", {"frame": 32, "palette": GAME, "outline": True, "max_colors": 5})
    assert set(files) >= {"maya-okafor_walk_down.png", "maya-okafor_walk_palette.json", "maya-okafor.tres"}
    for name in (n for n in files if n.endswith(".png")):
        a, used = _pixels(files[name])
        assert used <= set(GAME) and set(np.unique(a[..., 3]).tolist()) <= {0, 255}          # the game's check would pass
    record = json.loads(files["maya-okafor_walk_palette.json"])
    assert record["palette"]["colors"] == GAME and record["report"]["check"]["in_palette"]
    assert len(record["report"]["colors_used"]) <= 5 and record["report"]["outline"] == "#1a1c2c"
    atlas = json.loads(files["maya-okafor_walk.json"])
    assert atlas["pixelated"] and atlas["palette"] == {"name": "custom", "colors": record["report"]["colors_used"],
                                                       "outline": "#1a1c2c"}


def test_a_saved_palette_is_used_by_name_and_also_turns_pixelating_on(tmp_path):
    lib, npc = _walk_npc(tmp_path, style="photoreal")                       # not pixel art: no palette by default
    pixelkit.PaletteStore(lib.root).save("Game", GAME)
    plain = export.build(lib, npc, "walk", "atlas", {"frame": 64})
    assert "maya-okafor_walk_palette.json" not in plain and not json.loads(plain["maya-okafor_walk.json"])["pixelated"]
    files = export.build(lib, npc, "walk", "atlas", {"frame": 64, "palette": "game"})
    assert _pixels(files["maya-okafor_walk.png"])[1] <= set(GAME)
    assert json.loads(files["maya-okafor_walk_palette.json"])["report"]["palette"] == "Game"


def test_palette_options_that_cannot_work_are_refused_in_words(world):
    lib, npc = world
    with pytest.raises(ValueError, match="No saved palette called 'nes'"):
        export.build(lib, npc, "walk", "atlas", {"palette": "nes"})
    with pytest.raises(ValueError, match="leave pixelating on"):
        export.build(lib, npc, "walk", "atlas", {"palette": GAME, "pixelate": False})
    with pytest.raises(ValueError, match="An outline colour needs a palette"):
        export.build(lib, npc, "walk", "atlas", {"outline": True, "outline_color": "#1a1c2c"})
    with pytest.raises(ValueError, match="A colour limit needs a palette"):
        export.build(lib, npc, "walk", "atlas", {"max_colors": 8})
    with pytest.raises(ValueError, match="#123456 is not in the palette"):
        export.build(lib, npc, "walk", "atlas", {"palette": GAME, "outline": True, "outline_color": "#123456"})


# ---- frames that aren't square (the pixel game kit, step 3) --------------------------------------------------------------
def _rows(png_bytes, w, h, i=0):
    """(top, bottom) opaque rows of frame i of a strip."""
    a = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))[:h, i * w:(i + 1) * w, 3]
    ys = np.nonzero(a.max(1) >= 128)[0]
    return int(ys.min()), int(ys.max())


def test_a_width_by_height_frame_fits_the_figure_with_its_feet_one_row_up(world):
    """A 16-bit game's field sprites are 16x24: every manifest says 16x24, and the figure stands 22 px tall with a row spare
    under the feet and over the head, for an outline."""
    lib, npc = world
    files = export.build(lib, npc, "walk", "godot", {"frame": "16x24"})
    strip = files["maya-okafor_walk_down.png"]
    assert Image.open(io.BytesIO(strip)).size == (4 * 16, 24)
    assert _rows(strip, 16, 24)[1] == 22                              # the feet's last row: the frame's bottom row is spare
    tres = files["maya-okafor.tres"].decode()
    assert "region = Rect2(16, 0, 16, 24)" in tres and "region = Rect2(48, 0, 16, 24)" in tres and ", 16, 16)" not in tres
    atlas = json.loads(files["maya-okafor_walk.json"])
    assert atlas["frame"] == [16, 24] and atlas["anchor"] == [8, 23] and atlas["pixelated"]
    assert atlas["animations"]["walk_up"]["rects"][1] == [16, 0, 16, 24]
    assert atlas["figure"] == {"figure_height": 22.0, "scale": 0.05, "feet_gap": 1, "fitted": False,
                               "cut_off": {"down": 0.0, "left": 0.0, "right": 0.0, "up": 0.0}, "warnings": []}
    unity = json.loads(export.build(lib, npc, "walk", "unity", {"frame": "64x96"})["maya-okafor_walk.json"])
    assert unity["frameSize"] == {"width": 64, "height": 96} and unity["textureSize"] == {"width": 256, "height": 384}
    first = unity["sprites"][0]
    assert first["rect"] == {"x": 0, "y": 288, "width": 64, "height": 96} and first["pivot"] == {"x": 0.5, "y": 1 - 95 / 96}
    aseprite = json.loads(export.build(lib, npc, "walk", "aseprite", {"frame": [64, 96]})["maya-okafor_walk.json"])
    assert aseprite["frames"]["frame_0005"]["frame"] == {"x": 64, "y": 96, "w": 64, "h": 96}
    assert aseprite["meta"]["size"] == {"w": 256, "h": 384}
    page = export.build(lib, npc, "walk", "atlas", {"frame": "16x24"})["preview.html"].decode()
    assert '"frame": [16, 24]' in page and "Math.max(DATA.frame[0], DATA.frame[1])" in page


def test_one_number_keeps_the_framing_exports_always_had(world):
    lib, npc = world
    atlas = json.loads(export.build(lib, npc, "walk", "atlas", {"frame": 128})["maya-okafor_walk.json"])
    assert atlas["frame"] == [128, 128] and atlas["anchor"] == [64, 120] and "figure" not in atlas
    assert export.frame_size("128", 256) == (128, 128, False) and export.frame_size(None, 256) == (256, 256, False)
    assert export.frame_size("16 x 24", 256) == (16, 24, True) and export.frame_size("16×24", 256) == (16, 24, True)


def test_the_figure_height_and_the_gap_under_the_feet_can_be_set(world):
    lib, npc = world
    files = export.build(lib, npc, "walk", "godot", {"frame": "16x24", "figure_height": 19, "feet_gap": 2, "palette": GAME,
                                                     "outline": True})
    atlas = json.loads(files["maya-okafor_walk.json"])
    assert atlas["anchor"] == [8, 22] and atlas["figure"]["figure_height"] == 19 and atlas["figure"]["feet_gap"] == 2
    top, bottom = _rows(files["maya-okafor_walk_down.png"], 16, 24)
    assert bottom == 22 and top >= 1                                 # the outline under the feet on row 22, rows 23 empty
    assert json.loads(export.build(lib, npc, "walk", "atlas", {"frame": 96, "figure_height": 80})["maya-okafor_walk.json"])[
        "frame"] == [96, 96]                                         # one number with a figure height: fitted, square


def _with_a_wide_attack(lib, npc):
    """An attack clip whose sword reaches far to the right of the figure: at the walk's scale it cannot fit 16 px wide."""
    files = {"down": []}
    for i in range(2):
        im = Image.open(io.BytesIO(frame_png(0))).convert("RGBA")
        ImageDraw.Draw(im).rectangle([300, 200, 500, 215], fill=(200, 200, 210, 255))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        rel = f"animations/attack/down_{i}.png"
        lib.write_asset(npc["id"], rel, buf.getvalue())
        files["down"].append(rel)
    meta = {"kind": "generated", "label": "Attack", "fps": 8, "loop": False, "frames": 2, "canvas": 512, "order": ["down"],
            "files": files}
    lib.update(npc["id"], lambda n: n["assets"]["animations"].update(attack=meta))
    return lib.get(npc["id"])


def test_a_figure_cut_off_at_the_frame_is_reported_and_fit_shrinks_it_for_the_whole_kit(world):
    """The walk and the attack at one figure height are the same size; the attack's sword is cut off, and says so. Fitting
    shrinks it until nothing is cut off, and that figure height (or the layout of both clips' boxes) sizes the kit."""
    lib, npc = world
    npc = _with_a_wide_attack(lib, npc)
    walk = json.loads(export.build(lib, npc, "walk", "atlas", {"frame": "16x24"})["maya-okafor_walk.json"])["figure"]
    attack = json.loads(export.build(lib, npc, "attack", "atlas", {"frame": "16x24"})["maya-okafor_attack.json"])["figure"]
    assert walk["scale"] == attack["scale"] == 0.05                  # the same size walking and fighting
    assert attack["cut_off"]["down"] > 0.02 and attack["warnings"] == [
        f"{attack['cut_off']['down']:.1%} of the down view is outside the 16x24 frame: lower the figure height, or fit the figure "
        "to the frame"]
    fitted = json.loads(export.build(lib, npc, "attack", "atlas", {"frame": "16x24", "fit": True})["maya-okafor_attack.json"])["figure"]
    assert fitted["fitted"] and fitted["cut_off"] == {"down": 0.0} and fitted["warnings"] == []
    assert fitted["figure_height"] < 22 and fitted["scale"] == round(7 / (501 - 256), 6)    # the sword ends at 501: 7 px from the middle
    again = json.loads(export.build(lib, npc, "walk", "atlas", {"frame": "16x24", "figure_height": fitted["figure_height"]})[
        "maya-okafor_walk.json"])["figure"]
    assert abs(again["scale"] - fitted["scale"]) < 1e-5              # the walk exported to match
    boxes = [export.figure_box(Image.open(lib.resolve(npc["id"], rel))) for clip in ("walk", "attack")
             for d, rels in npc["assets"]["animations"][clip]["files"].items() for rel in rels]
    assert round(export.layout(16, 24, boxes, fit=True)["scale"], 6) == fitted["scale"]


def test_a_cut_out_walk_travels_at_the_fitted_scale(tmp_path):
    lib, npc = _cutout_npc(tmp_path)
    atlas = json.loads(export.build(lib, npc, "walk_cutout", "godot", {"frame": "32x48"})["maya-okafor_walk_cutout.json"])
    assert atlas["motion"]["distance_per_loop"] == round(313.2 * 46 / 440, 3) and atlas["motion"]["baseline"] == 47


def test_frame_sizes_that_cannot_work_are_refused_in_words(world):
    lib, npc = world
    for bad in ("16x", "4x24", "16x2000", "big", "16x24x2"):
        with pytest.raises(ValueError, match="A frame size is a number of pixels, or width x height such as 16x24"):
            export.build(lib, npc, "walk", "atlas", {"frame": bad})
    with pytest.raises(ValueError, match="The figure height must be 4 to 23 pixels in a 16x24 frame with 1 under the feet"):
        export.build(lib, npc, "walk", "atlas", {"frame": "16x24", "figure_height": 30})
    with pytest.raises(ValueError, match="The space under the feet must be 0 to 20 pixels"):
        export.build(lib, npc, "walk", "atlas", {"frame": "16x24", "feet_gap": 21})


def test_the_command_line_exports_a_width_by_height_frame_and_says_the_figure_height(world, tmp_path, capsys):
    lib, npc = world
    app = types.SimpleNamespace(lib=lib)
    data = roll.load_data()
    a = cli.build_parser(data).parse_args(["export", npc["id"], "--preset", "godot", "--frame", "16x24", "--feet-gap", "2",
                                           "--out", str(tmp_path / "out")])
    assert cli.cmd_export(a, data, app) == 0
    assert "Figure 21 px tall in each 16x24 frame, feet 2 px above the bottom" in capsys.readouterr().out
    assert Image.open(tmp_path / "out" / "maya-okafor_walk_down.png").size == (64, 24)
    with pytest.raises(SystemExit, match="A frame size is"):
        cli.cmd_export(cli.build_parser(data).parse_args(["export", npc["id"], "--frame", "wide", "--out", str(tmp_path)]), data, app)
