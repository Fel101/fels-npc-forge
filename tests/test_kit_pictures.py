"""The pixel game kit's dialog busts and item icons (npcgen/crops.py, export.build_busts and export.build_icons)."""
import io
import json
import types

import numpy as np
import pytest
from PIL import Image, ImageDraw

from npcgen import cli, crops, export, items, pixelkit, roll
from npcgen.itemstore import ItemStore
from npcgen.library import Library

GAME = ["#1a1c2c", "#2f5d3a", "#a8432f", "#2f4a7a", "#c68a63", "#f2d3b3", "#ffffff", "#8b8b9b", "#c8a050"]
SKIN = (220, 170, 140, 255)


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def portrait(mouth=(150, 40, 40), top=40, staff=True, backdrop=None):
    """A head-and-shoulders picture like Forge's portraits: a head 160 px wide whose top is at `top`, shoulders to the
    bottom, and a staff held beside the head (which the bust must not count as head)."""
    im = Image.new("RGBA", (512, 512), backdrop or (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([60, top + 190, 420, 511], fill=(40, 90, 160, 255))                # shoulders
    d.rectangle([210, top + 150, 270, top + 200], fill=SKIN)                        # neck
    d.ellipse([160, top, 320, top + 180], fill=SKIN)                                # head: 160 wide, centred on x 240
    d.ellipse([195, top + 90, 205, top + 100], fill=(26, 28, 44, 255))
    d.ellipse([275, top + 90, 285, top + 100], fill=(26, 28, 44, 255))
    d.rectangle([215, top + 130, 265, top + 142], fill=mouth)
    if staff:
        d.rectangle([360, top + 30, 375, 511], fill=(120, 80, 40, 255))
    return im


def _expression(mouth):
    """Forge's expressions are a 992 px crop of the 1024 px portrait: here 16 px off each side of 512."""
    return portrait(mouth).crop((16, 16, 496, 496))


def _character(tmp_path, style="pixel", pictures=None):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "fantasy", "style": style, "seed": 1, "appearance": {},
                      "profile": {"first_name": "Maren", "last_name": "Vale", "age": 30, "gender": "female", "occupation": "healer"}})
    pictures = pictures or {"portrait": portrait(), "angry": _expression((26, 28, 44)), "happy": _expression((250, 250, 250))}
    assets = {"expressions": {}}
    for name, im in pictures.items():
        rel = "portrait.png" if name == "portrait" else f"expressions/{name}.png"
        lib.write_asset(npc["id"], rel, _png(im))
        if name == "portrait":
            assets["portrait"] = {"file": rel, "seed": 3, "engine": "Qwen-Image 2512 + Lightning", "created": "2026-12-09"}
        else:
            assets["expressions"][name] = {"file": rel, "seed": 4, "engine": "Qwen-Image-Edit 2511 + Lightning"}
    lib.update(npc["id"], lambda n: n["assets"].update(assets))
    return lib, lib.get(npc["id"])


def _rgba(png_bytes):
    return np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))


def _colours(a):
    return {"#%02x%02x%02x" % tuple(int(v) for v in c) for c in a[a[..., 3] > 0][:, :3]}


def _run(row):
    xs = np.flatnonzero(row)
    return int(xs[0]), int(xs[-1])


# ---- busts ------------------------------------------------------------------------------------------------------------
def test_the_head_is_measured_without_the_staff_held_beside_it():
    head = crops.head(portrait())                       # the median of the head's rows 10-35% down: a little under 160
    assert head["top"] == 40 and 150 <= head["right"] - head["left"] <= 161 and (head["left"] + head["right"]) // 2 == 240
    assert np.flatnonzero(np.asarray(portrait())[120, :, 3])[-1] == 375   # the staff, which a plain span of the row takes in


def test_busts_frame_the_head_one_and_a_half_heads_wide_and_line_up_across_expressions(tmp_path):
    lib, npc = _character(tmp_path)
    files = export.build_busts(lib, npc, {"palette": GAME, "outline": True})
    stems = ["portrait", "happy", "angry"]                                          # the portrait, then Forge's order
    assert set(files) == {*(f"maren-vale_bust_{s}.png" for s in stems), "maren-vale_busts.png", "maren-vale_busts.json",
                          "maren-vale_busts.tres", "maren-vale_busts_palette.json", "preview.html"}
    busts = {s: _rgba(files[f"maren-vale_bust_{s}.png"]) for s in stems}
    for s, a in busts.items():
        assert a.shape == (48, 48, 4) and set(np.unique(a[..., 3]).tolist()) <= {0, 255}
        assert _colours(a) <= set(GAME)
    head = busts["portrait"]
    left, right = _run(head[20, :, 3] > 0)                                         # a row through the eyes: the head, outlined
    assert right - left + 1 in range(32, 37) and abs((left + right) / 2 - 23.5) <= 1   # 32 px of head (+ outline), centred
    assert not head[0, :, 3].any() or head[0, :, 3].sum() < head[2, :, 3].sum()        # room above the hair for the outline
    assert head[47, :, 3].all()                                                    # the shoulders run off the bottom edge
    # the expressions sit 16 px further up and left in their pictures, but their busts line up with the portrait's
    assert np.array_equal(busts["happy"][..., 3], head[..., 3]) and np.array_equal(busts["angry"][..., 3], head[..., 3])
    assert not np.array_equal(busts["happy"][..., :3], busts["angry"][..., :3])     # only the mouth differs
    record = json.loads(files["maren-vale_busts.json"])
    assert record["frame"] == [48, 48] and record["order"] == stems and record["head_widths"] == 1.5
    assert record["busts"]["happy"] == {"file": "maren-vale_bust_happy.png", "x": 48, "y": 0, "w": 48, "h": 48,
                                        "expression": "happy", "mirrored": False}
    assert record["palette"]["name"] == "custom" and record["warnings"] == [] and record["skipped"] == {}
    assert record["provenance"]["engines"] == ["Qwen-Image 2512 + Lightning", "Qwen-Image-Edit 2511 + Lightning"]
    assert record["provenance"]["seeds"] == {"portrait": 3, "happy": 4, "angry": 4}
    sheet = _rgba(files["maren-vale_busts.png"])
    assert sheet.shape == (48, 144, 4) and np.array_equal(sheet[:, 48:96], busts["happy"])
    report = json.loads(files["maren-vale_busts_palette.json"])["report"]
    assert report["check"]["in_palette"] and report["outline"] == "#1a1c2c"


def test_a_mirrored_set_and_a_godot_spriteframes_with_one_texture(tmp_path):
    lib, npc = _character(tmp_path)
    files = export.build_busts(lib, npc, {"mirror": True, "expressions": ["happy", "portrait"], "res_path": "res://faces"})
    happy, flipped = _rgba(files["maren-vale_bust_happy.png"]), _rgba(files["maren-vale_bust_happy_mirrored.png"])
    assert np.array_equal(flipped, happy[:, ::-1])
    record = json.loads(files["maren-vale_busts.json"])
    assert record["order"] == ["happy", "portrait"] and record["mirrored"]
    assert record["busts"]["portrait_mirrored"]["x"] == 48 and record["busts"]["portrait_mirrored"]["y"] == 48
    tres = files["maren-vale_busts.tres"].decode()
    assert tres.count("[ext_resource") == 1 and 'path="res://faces/maren-vale_busts.png"' in tres
    assert tres.count("[sub_resource") == 4 and "region = Rect2(48, 48, 48, 48)" in tres
    assert '"name": &"portrait_mirrored"' in tres and '"loop": false' in tres
    assert _rgba(files["maren-vale_busts.png"]).shape == (96, 96, 4)


def test_a_tall_bust_shows_more_of_the_body_and_still_reaches_the_bottom_edge(tmp_path):
    lib, npc = _character(tmp_path)
    tall = export.build_busts(lib, npc, {"size": "32x96"})                          # taller than the portrait can fill
    for name in ("portrait", "happy", "angry"):
        a = _rgba(tall[f"maren-vale_bust_{name}.png"])
        assert a.shape == (96, 32, 4) and a[95, 4:28, 3].all()                      # the body runs off the bottom, no gap
    assert np.array_equal(_rgba(tall["maren-vale_bust_happy.png"])[..., 3], _rgba(tall["maren-vale_bust_portrait.png"])[..., 3])
    wide = export.build_busts(lib, npc, {"size": "96x48", "head_widths": 2})
    assert _rgba(wide["maren-vale_bust_portrait.png"]).shape == (48, 96, 4)


def test_a_head_cut_off_by_the_picture_is_warned_about(tmp_path):
    lib, npc = _character(tmp_path, pictures={"portrait": portrait(top=0)})
    record = json.loads(export.build_busts(lib, npc)["maren-vale_busts.json"])
    assert record["warnings"] == ["The portrait picture cuts off the top of the head, so its bust is flat on top"]


def test_an_expression_is_found_in_the_portrait_by_its_outline():
    assert crops.place(portrait(), _expression((250, 250, 250))) == (16, 16)
    assert crops.place(portrait(), portrait().crop((40, 0, 512, 512))) == (40, 0)
    assert crops.place(portrait(), Image.new("RGBA", (512, 512), (90, 90, 90, 255))) is None    # not the same drawing


def test_hair_that_runs_off_the_top_still_lines_up_and_is_warned_about_once(tmp_path):
    # The portrait shows the top of the hair 8 px down; the expressions, cut 16 px smaller, lose it. A bow tip at the
    # picture's top edge, beside the head, is not the top of the head.
    def drawn(mouth):
        im = portrait(mouth, top=8)
        ImageDraw.Draw(im).rectangle([450, 0, 460, 300], fill=(120, 80, 40, 255))
        return im
    cut = (16, 16, 496, 496)
    lib, npc = _character(tmp_path, pictures={"portrait": drawn((150, 40, 40)), "angry": drawn((26, 28, 44)).crop(cut),
                                              "happy": drawn((250, 250, 250)).crop(cut)})
    files = export.build_busts(lib, npc)
    busts = {s: _rgba(files[f"maren-vale_bust_{s}.png"])[..., 3] for s in ("portrait", "happy", "angry")}
    assert np.array_equal(busts["happy"], busts["portrait"]) and np.array_equal(busts["angry"], busts["portrait"])
    assert busts["portrait"][0].any()                                               # cut where the expressions are
    assert json.loads(files["maren-vale_busts.json"])["warnings"] == [
        "The portrait, happy and angry pictures cut off the top of the head, so their busts are flat on top"]
    lib, npc = _character(tmp_path / "bow", pictures={"portrait": drawn((150, 40, 40))})
    assert crops.head(drawn((150, 40, 40)))["top"] == 8
    assert json.loads(export.build_busts(lib, npc)["maren-vale_busts.json"])["warnings"] == []


def test_a_picture_with_its_backdrop_is_keyed_and_one_that_cannot_be_is_skipped(tmp_path):
    noisy = Image.fromarray(np.random.default_rng(1).integers(0, 255, (512, 512, 3), dtype=np.uint8), "RGB").convert("RGBA")
    lib, npc = _character(tmp_path, pictures={"portrait": portrait(backdrop=(255, 0, 255, 255)), "sad": noisy})
    files = export.build_busts(lib, npc)
    record = json.loads(files["maren-vale_busts.json"])
    assert record["order"] == ["portrait"] and record["skipped"] == {"sad": "its backdrop could not be cut out"}
    assert not _rgba(files["maren-vale_bust_portrait.png"])[0, 0, 3]                # the magenta was keyed out
    lib2, npc2 = _character(tmp_path / "two", pictures={"portrait": noisy})
    with pytest.raises(ValueError, match="No bust could be made: portrait: its backdrop could not be cut out"):
        export.build_busts(lib2, npc2)


def test_bust_options_that_cannot_work_are_refused_in_words(tmp_path):
    lib, npc = _character(tmp_path)
    with pytest.raises(ValueError, match="1 to 4 head widths"):
        export.build_busts(lib, npc, {"head_widths": 6})
    with pytest.raises(ValueError, match=r"No sad picture to make a bust from \(this character has: portrait, happy, angry\)"):
        export.build_busts(lib, npc, {"expressions": ["sad"]})
    with pytest.raises(ValueError, match="A palette is for pixel art"):
        export.build_busts(lib, npc, {"palette": GAME, "pixelate": False})
    bare = lib.create({"setting": "fantasy", "style": "pixel", "seed": 2, "appearance": {},
                       "profile": {"first_name": "Nobody", "last_name": "", "age": 30, "gender": "male", "occupation": "guard"}})
    with pytest.raises(ValueError, match="no portrait yet"):
        export.build_busts(lib, bare)


def test_smooth_busts_for_a_painted_character_keep_soft_edges(tmp_path):
    lib, npc = _character(tmp_path, style="painted")
    files = export.build_busts(lib, npc, {"size": 256})
    a = _rgba(files["maren-vale_bust_portrait.png"])
    assert a.shape == (256, 256, 4) and len(np.unique(a[..., 3])) > 2 and len(_colours(a)) > 64
    assert not json.loads(files["maren-vale_busts.json"])["pixelated"]


def test_the_command_line_writes_busts_and_says_what_it_made(tmp_path, capsys):
    lib, npc = _character(tmp_path)
    data = roll.load_data()
    a = cli.build_parser(data).parse_args(["export-busts", npc["id"], "--palette", ",".join(GAME), "--outline", "--mirror",
                                           "--expressions", "portrait", "happy", "--out", str(tmp_path / "out")])
    assert cli.cmd_export_busts(a, data, types.SimpleNamespace(lib=lib)) == 0
    out = capsys.readouterr().out
    assert "2 busts at 48x48: portrait, happy, and each mirrored" in out and "every pixel is in the palette" in out
    assert (tmp_path / "out" / "maren-vale_bust_happy_mirrored.png").exists()
    with pytest.raises(SystemExit, match="head widths"):
        cli.cmd_export_busts(cli.build_parser(data).parse_args(["export-busts", npc["id"], "--head-widths", "9", "--out",
                                                                str(tmp_path)]), data, types.SimpleNamespace(lib=lib))


# ---- icons ------------------------------------------------------------------------------------------------------------
def backdrop(size=512):
    """A studio backdrop as Forge's item pictures have: light grey, a little darker towards the bottom and the corners."""
    ys, xs = np.mgrid[0:size, 0:size] / size
    base = 244 - 16 * ys - 30 * ((xs - 0.5) ** 2 + (ys - 0.5) ** 2)
    return Image.fromarray(np.dstack([base, base, base + 3]).clip(0, 255).astype(np.uint8), "RGB")


def item_picture(kind):
    im = backdrop()
    d = ImageDraw.Draw(im)
    if kind in ("sword", "staff"):                                                  # upright, its wider end at the top
        if kind == "sword":
            d.ellipse([240, 40, 272, 72], fill=(200, 160, 80))                     # pommel, grip, cross guard, then the blade
            d.rectangle([248, 70, 264, 130], fill=(40, 30, 30))
            d.rectangle([186, 130, 326, 148], fill=(200, 160, 80))
            d.polygon([(242, 148), (270, 148), (256, 470)], fill=(150, 150, 165))
        else:
            d.ellipse([220, 40, 292, 112], fill=(110, 70, 40))
            d.rectangle([248, 100, 264, 470], fill=(120, 80, 45))
    elif kind == "shield":
        d.ellipse([136, 136, 376, 376], fill=(120, 80, 40))
        d.ellipse([226, 226, 286, 286], fill=(150, 150, 165))
    return im


def _items(tmp_path, kinds=("sword", "staff", "shield")):
    lib = Library(tmp_path / "library")
    store = ItemStore(lib)
    made = []
    for kind in kinds:
        family = "armor" if kind == "shield" else "weapon"
        item = store.create(items.clean_item({"family": family, "kind": kind, "name": f"Old {kind}"}))
        store.write_asset(item["id"], "hero.png", _png(item_picture(kind)))
        store.update(item["id"], lambda n: n["assets"].update(hero={"file": "hero.png", "created": "h", "seed": 9,
                                                                     "engine": "Z-Image Turbo"}))
        made.append(store.get(item["id"]))
    return lib, store, made


def test_a_studio_backdrop_is_keyed_out_and_the_item_kept():
    cut = crops.cut_out(item_picture("sword"))
    a = np.asarray(cut)[..., 3]
    assert not a[0, 0] and not a[511, 511] and not a[480, 256]                     # the corners, and under the blade's point
    assert a[300, 256] and a[420, 256] and a[60, 256] and a[139, 190]               # the blade to near its point, the pommel, the guard
    noisy = Image.fromarray(np.random.default_rng(2).integers(0, 255, (256, 256, 3), dtype=np.uint8), "RGB")
    assert crops.cut_out(noisy) is None
    already = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    assert crops.cut_out(already) is already or np.array_equal(np.asarray(crops.cut_out(already)), np.asarray(already))


def test_long_upright_things_turn_to_the_diagonal_a_blade_point_first():
    sword, staff, shield = (crops.cut_out(item_picture(k)) for k in ("sword", "staff", "shield"))
    assert crops.icon_angle(sword, "sword") == 135                                  # the point (at the bottom) goes up and right
    assert crops.icon_angle(staff, "staff") == -45                                  # the knob (at the top) goes up and right
    assert crops.icon_angle(shield, "shield") == 0
    assert crops.icon_angle(sword, "sword", upright=False) == 0


def test_flecks_shadows_under_a_tip_and_a_noisy_alpha_do_not_fool_the_icon():
    # a 2 px fleck of floor shadow by the edge, and a dark contact shadow wider than the blade under its point
    im = item_picture("sword")
    d = ImageDraw.Draw(im)
    d.rectangle([4, 460, 5, 461], fill=(90, 90, 95))
    d.rectangle([226, 466, 286, 470], fill=(60, 60, 66))
    cut = crops.cut_out(im)
    a = np.asarray(cut)[..., 3]
    assert not a[460:462, 4:6].any() and np.flatnonzero(a.any(0))[0] > 150         # the fleck is dropped, not kept as item
    assert crops.icon_angle(cut, "sword") == 135                                    # the guard is still the wide end
    # Ming saves an alpha channel that is opaque but for noise: that is not a cut-out, so the backdrop is still keyed
    noisy = item_picture("shield").convert("RGBA")
    noisy.putalpha(Image.fromarray(np.random.default_rng(3).integers(251, 256, (512, 512), dtype=np.uint8), "L"))
    assert not crops.has_transparency(noisy) and crops.has_transparency(crops.cut_out(item_picture("shield")))


def test_icons_fit_the_item_with_a_margin_in_the_games_palette(tmp_path):
    lib, store, made = _items(tmp_path)
    files = export.build_icons(lib, store, made, {"palette": GAME, "outline": True, "columns": 2})
    assert set(files) == {"old-sword_icon.png", "old-staff_icon.png", "old-shield_icon.png", "icons.png", "icons.json",
                          "icons_palette.json"}
    record = json.loads(files["icons.json"])
    assert record["order"] == ["old-sword", "old-staff", "old-shield"] and record["frame"] == [32, 32]
    assert [record["icons"][s]["angle"] for s in record["order"]] == [135, -45, 0]
    assert record["icons"]["old-shield"] == {"file": "old-shield_icon.png", "x": 0, "y": 32, "w": 32, "h": 32,
                                             "item_id": made[2]["id"], "name": "Old shield", "kind": "shield", "angle": 0,
                                             "seed": 9}
    assert record["provenance"]["engines"] == ["Z-Image Turbo"] and record["skipped"] == {}
    for slug in record["order"]:
        a = _rgba(files[f"{slug}_icon.png"])
        assert a.shape == (32, 32, 4) and _colours(a) <= set(GAME) and set(np.unique(a[..., 3]).tolist()) <= {0, 255}
    shield = _rgba(files["old-shield_icon.png"])[..., 3] > 0
    rows, cols = np.flatnonzero(shield.any(1)), np.flatnonzero(shield.any(0))
    assert (rows[0], rows[-1], cols[0], cols[-1]) == (0, 31, 0, 31)                 # 30 px of shield and its outline in the margin
    sword = _rgba(files["old-sword_icon.png"])[..., 3] > 0
    assert sword[:16, 16:].sum() > 20 and sword[16:, :16].sum() > 20                 # along the diagonal, point up and right
    assert sword[:12, :12].sum() == 0 and sword[20:, 20:].sum() == 0
    assert _rgba(files["icons.png"]).shape == (64, 64, 4)
    assert json.loads(files["icons_palette.json"])["report"]["check"]["in_palette"]


def test_icons_can_keep_the_drawing_upright_and_name_what_they_skipped(tmp_path):
    lib, store, made = _items(tmp_path, ("sword",))
    bare = store.create(items.clean_item({"family": "prop", "kind": "bottle", "name": "Empty bottle"}))
    files = export.build_icons(lib, store, [*made, store.get(bare["id"])], {"angle": 0, "size": 24, "name": "Kit icons"})
    record = json.loads(files["kit-icons.json"])
    assert record["skipped"] == {"empty-bottle": "it has no main picture yet"} and record["pixelated"]
    sword = _rgba(files["old-sword_icon.png"])[..., 3] > 0
    rows, cols = np.flatnonzero(sword.any(1)), np.flatnonzero(sword.any(0))
    assert rows[-1] - rows[0] > 2 * (cols[-1] - cols[0]) and set(files) >= {"kit-icons.png", "old-sword_icon.png"}


def test_icon_options_that_cannot_work_are_refused_in_words(tmp_path):
    lib, store, made = _items(tmp_path, ("shield",))
    with pytest.raises(ValueError, match="margin must be 0 to 8 pixels in a 32x32 icon"):
        export.build_icons(lib, store, made, {"margin": 9})
    with pytest.raises(ValueError, match="auto or a number of degrees"):
        export.build_icons(lib, store, made, {"angle": "sideways"})
    with pytest.raises(ValueError, match="No items"):
        export.build_icons(lib, store, [])
    with pytest.raises(ValueError, match="An outline colour needs a palette"):
        export.build_icons(lib, store, made, {"outline_color": "#000000"})


def test_the_command_line_writes_icons_for_items_by_name(tmp_path, capsys):
    lib, store, _made = _items(tmp_path)
    pixelkit.PaletteStore(lib.root).save("Game", GAME)
    data = roll.load_data()
    app = types.SimpleNamespace(lib=lib, items=store)
    a = cli.build_parser(data).parse_args(["item", "icons", "sword", "shield", "--palette", "game", "--out", str(tmp_path / "out")])
    assert cli.cmd_item(a, data, app) == 0
    out = capsys.readouterr().out
    assert "2 icons at 32x32: old-sword (turned 135 degrees), old-shield" in out and "Palette Game" in out
    a = cli.build_parser(data).parse_args(["item", "icons", "all", "--size", "16", "--out", str(tmp_path / "all")])
    assert cli.cmd_item(a, data, app) == 0 and "3 icons at 16x16" in capsys.readouterr().out
