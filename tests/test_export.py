import io
import json

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import engines, export, media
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
