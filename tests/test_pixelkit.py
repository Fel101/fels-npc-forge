"""The pixel game kit's palette lock (npcgen/pixelkit.py): reading palettes, saving them, the mapping and its report."""
import io
import json
import types

import numpy as np
import pytest
from PIL import Image

from npcgen import cli, pixelkit, roll
from npcgen.library import Library

# A 16-bit game's 42 colours, as its own palette check script lists them (the game the kit was first measured on)
MY_GAME = """$palette = @(
  '1a1c2c','2e3047','4a4e69','6d7290','9a9db8','c7c9de','e8e6f0','ffffff',
  '8a5a44','c68a63','e0b088','f2d3b3',
  '3b2f2f','6b4a2f','d9a441','a8432f','b8bcc9','2f8a7d',
  '3d4257','5c637a','8b93ad','8a6d1f','c9a227','f0d357',
  '2f5d3a','4a8a4a','7ab55c','5d4a37','8a6d4a','b89a6d',
  '2f4a7a','4a7ab5','7ab5d9','b8d9e8','5d6b8a',
  '8a2f1f','d9542f','f0a03c','7a3d8a','b05cd9','4ad964','3d8ae8'
)
$palSet = @{}"""


def png(colors, mode="RGBA"):
    im = Image.new(mode, (len(colors), 1))
    for x, c in enumerate(colors):
        im.putpixel((x, 0), c)
    buf = io.BytesIO()
    im.save(buf, "PNG" if mode == "RGBA" else "GIF")
    return buf.getvalue()


def figure(colors, size=(24, 32)):
    """A figure in horizontal bands of these colours on a transparent canvas, with a soft-edged pixel at one corner."""
    a = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    band = (size[1] - 4) // len(colors)
    for i, c in enumerate(colors):
        a[2 + i * band:2 + (i + 1) * band, 4:size[0] - 4] = [*c, 255]
    a[1, 4] = [200, 30, 30, 90]                      # under half opaque: becomes transparent
    a[2, 4, 3] = 200                                 # over half: becomes fully opaque
    return Image.fromarray(a, "RGBA")


# ---- reading -------------------------------------------------------------------------------------------------------------
def test_a_palette_reads_from_every_format_it_is_offered_in():
    expected = [(26, 28, 44), (244, 244, 244), (217, 84, 47)]
    assert pixelkit.parse_palette("1a1c2c\nf4f4f4\nd9542f\n") == expected                           # Lospec .hex
    assert pixelkit.parse_palette(b"\xef\xbb\xbf1A1C2C\r\nF4F4F4\r\nD9542F\r\n") == expected          # with a BOM and CRLF
    assert pixelkit.parse_palette("#1a1c2c, #f4f4f4, #d9542f") == expected                          # pasted
    gpl = "GIMP Palette\nName: Test\nColumns: 3\n#\n 26  28  44\tInk\n244 244 244 Paper\n217 84 47\n"
    assert pixelkit.parse_palette(gpl) == expected
    jasc = "JASC-PAL\r\n0100\r\n3\r\n26 28 44\r\n244 244 244\r\n217 84 47\r\n"
    assert pixelkit.parse_palette(jasc.encode()) == expected
    assert pixelkit.parse_palette(png([(*c, 255) for c in expected] + [(1, 2, 3, 0)])) == expected   # transparent ignored
    assert pixelkit.parse_palette(png(expected + [expected[0]], mode="RGB")) == expected             # a GIF, repeats dropped
    assert len(pixelkit.parse_palette(MY_GAME)) == 42                                                 # a game's own script


def test_hex_codes_with_a_hash_win_over_words_that_look_like_hex():
    """'facade' and 'decade' are six hex letters: in text that writes its colours with #, only those count."""
    assert pixelkit.parse_palette("The facade palette: #1a1c2c and #ffffff (a decade old)") == [(26, 28, 44), (255, 255, 255)]


def test_a_palette_that_is_too_small_too_large_or_broken_is_refused_in_words():
    with pytest.raises(ValueError, match="at least 2 colours; this one has 1"):
        pixelkit.parse_palette("#1a1c2c #1A1C2C")
    with pytest.raises(ValueError, match="at most 256"):
        pixelkit.parse_palette(" ".join(f"{i:06x}" for i in range(0, 257 * 3, 3)))
    with pytest.raises(ValueError, match="says 3 colours but has 2"):
        pixelkit.parse_palette("JASC-PAL\n0100\n3\n1 2 3\n4 5 6\n")
    with pytest.raises(ValueError, match="0 to 255"):
        pixelkit.parse_palette("GIMP Palette\n300 0 0\n0 0 0\n")
    a = np.random.default_rng(1).integers(0, 255, (20, 20, 3), dtype=np.uint8)            # a drawing, not a palette
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, "PNG")
    with pytest.raises(ValueError, match="a palette picture has at most 256"):
        pixelkit.parse_palette(buf.getvalue())
    with pytest.raises(ValueError, match="Not a colour"):
        pixelkit.Palette(["#1a1c2c", "white"])


def test_the_darkest_colour_and_a_named_outline_colour():
    pal = pixelkit.Palette(pixelkit.parse_palette(MY_GAME), "MyGame")
    assert pixelkit.hex_of(pal.rgb[pal.darkest()]) == "#1a1c2c" and pal.index_of("D9542F") == pal.hexes.index("#d9542f")
    with pytest.raises(ValueError, match="#123456 is not in the palette"):
        pal.index_of("#123456")


# ---- the lock ------------------------------------------------------------------------------------------------------------
def test_every_pixel_ends_in_the_palette_with_hard_alpha_and_one_mapping_for_every_frame():
    pal = pixelkit.Palette(pixelkit.parse_palette(MY_GAME), "MyGame")
    a = figure([(200, 60, 40), (30, 110, 60), (40, 40, 120)])
    b = figure([(40, 40, 120), (200, 60, 40), (31, 111, 61)])
    out, report = pixelkit.lock([a, b], pal)
    check = pixelkit.check(out, pal)
    assert check["in_palette"] and check["off_palette_pixels"] == 0 and check["soft_alpha_pixels"] == 0
    assert report["check"] == check
    oa, ob = np.asarray(out[0]), np.asarray(out[1])
    assert oa[1, 4, 3] == 0 and tuple(oa[1, 4]) == (0, 0, 0, 0) and oa[2, 4, 3] == 255       # soft alpha: 0 or 255
    assert tuple(oa[5, 10]) == tuple(ob[13, 10])                     # the same red maps to the same colour in both frames
    assert set(map(tuple, oa[oa[..., 3] == 255][:, :3])) <= set(map(tuple, pal.rgb))


def test_a_colour_limit_keeps_the_colours_the_set_needs_most():
    """Three big areas in exact palette colours and a speck in a fourth: at most 3 colours keeps the three areas."""
    pal = pixelkit.Palette(["#1a1c2c", "#d9542f", "#2f5d3a", "#2f4a7a", "#ffffff"], "five")
    im = figure([(217, 84, 47), (47, 93, 58), (47, 74, 122)])
    a = np.asarray(im).copy()
    a[20, 10] = [255, 255, 255, 255]
    out, report = pixelkit.lock([Image.fromarray(a)], pal, max_colors=3)
    used = {pixelkit.hex_of(c) for c in np.asarray(out[0])[np.asarray(out[0])[..., 3] == 255][:, :3]}
    assert used == {"#d9542f", "#2f5d3a", "#2f4a7a"} and report["colors_used"] == sorted(used, key=pal.hexes.index)
    out, report = pixelkit.lock([Image.fromarray(a)], pal, max_colors=3, outline=True)       # the outline counts towards it
    assert len(report["colors_used"]) == 3 and report["outline"] == "#1a1c2c" and "#1a1c2c" in report["colors_used"]
    with pytest.raises(ValueError, match="limit must be 2 to 256"):
        pixelkit.lock([im], pal, max_colors=1)


def test_the_outline_goes_round_the_figure_in_the_darkest_or_the_chosen_colour():
    pal = pixelkit.Palette(pixelkit.parse_palette(MY_GAME), "MyGame")
    im = figure([(200, 60, 40)])
    out, report = pixelkit.lock([im], pal, outline=True)
    a = np.asarray(out[0])
    assert tuple(a[10, 3]) == (26, 28, 44, 255) and tuple(a[10, 4])[:3] != (26, 28, 44)     # just outside the figure
    assert report["outline"] == "#1a1c2c"
    out, report = pixelkit.lock([im], pal, outline=True, outline_color="#3b2f2f")
    assert tuple(np.asarray(out[0])[10, 3]) == (59, 47, 47, 255) and pixelkit.check(out, pal)["in_palette"]


def test_the_report_names_a_colour_the_palette_has_no_match_for_and_not_a_shadow_going_dark():
    """A ruddy innkeeper's skin went red-orange in a 42-colour game palette at 64x96 (kit step 1, 2026-12-08); a palette with no
    skin tone at all says so, while the same palette's black taking a dark shadow is shading, not a warning."""
    pal = pixelkit.Palette(["#1a1c2c", "#d9542f", "#2f5d3a", "#2f4a7a", "#ffffff"], "no skin")
    im = figure([(232, 190, 160), (47, 93, 58), (20, 25, 30)])
    _, report = pixelkit.lock([im], pal)
    assert report["warnings"] and "peach or tan (a skin tone)" in report["warnings"][0]
    assert "the palette has no peach or tan (a skin tone) close to it" in report["warnings"][0]
    assert not any(w.startswith("black") or ", black," in w for w in report["warnings"])
    skin = next(p for p in report["far"] if p["from"].startswith("peach"))
    assert skin["changed_colour"] and 0.3 < skin["share"] < 0.4 and skin["delta_e"] > pixelkit.FAR_DELTA_E
    _, report = pixelkit.lock([figure([(217, 84, 47), (47, 93, 58)])], pal)                   # colours the palette has
    assert report["warnings"] == [] and report["mean_delta_e"] == 0 and report["far_share"] == 0
    assert "every pixel is in the palette" in pixelkit.summary(report)


def test_the_check_catches_what_a_games_palette_check_would():
    pal = pixelkit.Palette(["#1a1c2c", "#ffffff"])
    a = np.zeros((4, 4, 4), dtype=np.uint8)
    a[0, 0] = [26, 28, 44, 255]
    a[0, 1] = [27, 28, 44, 255]                      # one step off
    a[0, 2] = [255, 255, 255, 100]                   # soft alpha under half: not counted as opaque, but not hard either
    got = pixelkit.check([Image.fromarray(a)], pal)
    assert not got["in_palette"] and got["off_palette_pixels"] == 1 and got["colors_off"] == ["#1b1c2c"]
    assert got["soft_alpha_pixels"] == 1 and got["opaque_pixels"] == 2


def test_empty_frames_are_reported_not_failed():
    pal = pixelkit.Palette(["#1a1c2c", "#ffffff"])
    out, report = pixelkit.lock([Image.new("RGBA", (8, 8))], pal, outline=True)
    assert np.asarray(out[0]).sum() == 0 and report["warnings"] == ["Nothing to map: the frames are empty"]


@pytest.mark.parametrize("lab,name", [((75, 10, 18), "peach or tan (a skin tone)"), ((35, 12, 20), "brown"),
                                      ((11, 2, -11), "black"), ((30, 0, -40), "dark blue"), ((50, -40, 30), "green"),
                                      ((95, 0, 0), "white"), ((56, 52, 52), "orange")])
def test_colour_names(lab, name):
    assert pixelkit.colour_name(lab) == name


# ---- saved palettes ------------------------------------------------------------------------------------------------------
def test_palettes_are_saved_in_the_library_by_name_and_the_library_ignores_the_file(tmp_path):
    lib = Library(tmp_path / "library")
    store = pixelkit.PaletteStore(lib.root)
    saved = store.save("  MyGame  ", pixelkit.parse_palette(MY_GAME), "palette_check.ps1")
    assert saved["name"] == "MyGame" and len(saved["colors"]) == 42 and saved["colors"][0] == "#1a1c2c"
    assert (lib.root / ".npcforge-palettes.json").is_file()
    assert [p["name"] for p in store.list()] == ["MyGame"] and store.get("mygame")["source"] == "palette_check.ps1"
    store.save("MYGAME", ["#000000", "#ffffff"])                     # the same name in other letters replaces it
    assert [(p["name"], len(p["colors"])) for p in store.list()] == [("MYGAME", 2)]
    lib.refresh_index()
    assert lib.list() == [] and lib.trashed() == []                  # not a character, not something in the trash
    assert pixelkit.resolve("mygame", lib.root).name == "MYGAME"
    assert pixelkit.resolve("#1a1c2c,#ffffff", lib.root).hexes == ["#1a1c2c", "#ffffff"]
    with pytest.raises(ValueError, match="No saved palette called 'nes' \\(saved: MYGAME\\)"):
        pixelkit.resolve("nes", lib.root)
    assert store.delete("MyGame") == "MYGAME" and store.list() == []
    with pytest.raises(KeyError):
        store.delete("MyGame")
    with pytest.raises(ValueError, match="1 to 60 characters"):
        store.save("", ["#000000", "#ffffff"])


# ---- the command line ----------------------------------------------------------------------------------------------------
def test_the_palette_command_saves_lists_shows_and_deletes(tmp_path, capsys):
    app = types.SimpleNamespace(lib=Library(tmp_path / "library"))
    source = tmp_path / "mygame.ps1"
    source.write_text(MY_GAME, encoding="utf-8")
    data = roll.load_data()

    def run(*argv):
        return cli.cmd_palette(cli.build_parser(data).parse_args(["palette", *argv]), data, app)
    assert run("save", "MyGame", str(source)) == 0 and "Saved MyGame: 42 colours" in capsys.readouterr().out
    assert run("save", "Two", "#1a1c2c,#ffffff") == 0 and "Saved Two: 2 colours" in capsys.readouterr().out
    assert run("list") == 0 and capsys.readouterr().out.splitlines() == ["MyGame: 42 colours (from mygame.ps1)",
                                                                         "Two: 2 colours (from pasted)"]
    assert run("show", "two") == 0 and capsys.readouterr().out.splitlines()[1] == "#1a1c2c #ffffff"
    assert run("delete", "Two") == 0
    with pytest.raises(SystemExit, match="No saved palette called 'Two'"):
        run("show", "Two")
    with pytest.raises(SystemExit, match="needs a palette file or hex codes"):
        run("save", "Empty")
    assert json.loads((app.lib.root / ".npcforge-palettes.json").read_text("utf-8"))["palettes"].keys() == {"MyGame"}
