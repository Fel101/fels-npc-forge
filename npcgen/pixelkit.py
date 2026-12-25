"""The pixel game kit's palette lock: a game's own palette on every frame Forge exports.

A pixel-art game draws everything from one fixed palette (the 16-bit game the kit was measured on: 42 colours and a 1px ink outline), and its tools can
refuse a picture with a single pixel outside it. `export.pixelate_set` picks a small palette of its own for each clip;
this module takes the game's instead:

- a palette is read from a Lospec .hex, a GIMP .gpl, a JASC .pal, a .png or .gif (its distinct colours), or pasted hex
  codes, and can be saved in the library by name;
- every opaque pixel of every frame goes to the palette colour that looks nearest (CIE Lab), with no dithering, and alpha
  becomes 0 or 255. One mapping serves the whole set, so a colour never flickers between frames;
- an optional limit ("at most 15 colours", as SNES sprites had) keeps the palette colours that fit the whole set best;
- an optional 1px outline in a palette colour, the darkest by default;
- a report names the parts of the drawing that landed far from any palette colour ("13% of the figure, dark teal,
  became green (#2f5d3a, delta E 18): the palette has no teal close to it"), and checks the result the way a game's own
  palette check does.

Step 1 of the kit (2026-12-08) shrank five 16-bit characters to that game's sizes this way: 303 of 303 pictures passed the
game's check, and the one miss it reported by eye, a ruddy innkeeper's skin going red-orange, is what the report is for.
"""
import io
import json
import math
import pathlib
import re
import threading
from datetime import datetime, timezone

import numpy as np
from PIL import Image

from . import atomic
from .anim import _rgb_to_lab
from .errors import NotFound

MAX_COLORS = 256
FAR_DELTA_E = 12.0           # further than this from every palette colour (CIE76): a part the palette has no colour for
REPORT_SHARE = 0.005         # far parts under half a percent of the figure are left out of the report
REPORT_PARTS = 8
WARN_SHARE = 0.01           # a change of colour (teal to green, skin to orange) is warned about from 1% of the figure
WARN_DELTA_E = 15.0         # and from this far: a grey 13 from a blue-grey is the palette's grey, not a new colour
STORE_FILE = ".npcforge-palettes.json"
NAME_LIMIT = 60
_HEX = re.compile(r"(?<![0-9A-Za-z_])#?([0-9A-Fa-f]{6})(?![0-9A-Za-z_])")
_HASHED = re.compile(r"#([0-9A-Fa-f]{6})(?![0-9A-Za-z_])")


# ---- reading palettes ----------------------------------------------------------------------------------------------------
def hex_of(rgb):
    return "#{:02x}{:02x}{:02x}".format(*(int(v) for v in rgb))


def parse_color(text):
    """(r, g, b) from '#1a1c2c' or '1a1c2c'."""
    m = re.fullmatch(r"\s*#?([0-9A-Fa-f]{6})\s*", str(text or ""))
    if not m:
        raise ValueError(f"Not a colour: {text!r} (write it as six hex digits, like #1a1c2c)")
    v = m.group(1)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _image_colors(data):
    try:
        im = Image.open(io.BytesIO(data)).convert("RGBA")
    except OSError as e:
        raise ValueError(f"Could not read the palette picture: {e}") from None
    a = np.asarray(im)
    px = a[a[..., 3] >= 128][:, :3]
    if not len(px):
        raise ValueError("The palette picture has no opaque pixels")
    keys = (px[:, 0].astype(np.int64) << 16) | (px[:, 1].astype(np.int64) << 8) | px[:, 2]
    unique, first = np.unique(keys, return_index=True)
    if len(unique) > MAX_COLORS:
        raise ValueError(f"The picture has {len(unique)} colours: a palette picture has at most {MAX_COLORS} "
                         "(a palette strip or swatch grid, not a drawing)")
    ordered = unique[np.argsort(first)]                     # in the order they first appear, as the strip shows them
    return [(int(k >> 16), int((k >> 8) & 255), int(k & 255)) for k in ordered]


def _numbers(line, count, what):
    parts = line.split()
    try:
        values = [int(p) for p in parts[:count]]
    except ValueError:
        raise ValueError(f"{what}: expected {count} numbers in {line.strip()!r}") from None
    if len(values) < count or any(not 0 <= v <= 255 for v in values):
        raise ValueError(f"{what}: expected {count} numbers from 0 to 255 in {line.strip()!r}")
    return tuple(values)


def _gpl(text):
    colors = []
    for line in text.splitlines()[1:]:
        s = line.strip()
        if not s or s.startswith("#") or re.match(r"(?i)^(name|columns)\s*:", s):
            continue
        colors.append(_numbers(s, 3, "GIMP palette"))
    return colors


def _jasc(text):
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    try:
        count = int(lines[2])
    except (IndexError, ValueError):
        raise ValueError("JASC palette: the third line should be the number of colours") from None
    body = lines[3:3 + count]
    if len(body) < count:
        raise ValueError(f"JASC palette: it says {count} colours but has {len(body)}")
    return [_numbers(s, 3, "JASC palette") for s in body]


def _hex(text):
    hashed = _HASHED.findall(text)            # text with #-codes in it: only those, so a word like "facade" is not a colour
    return [parse_color(v) for v in (hashed or _HEX.findall(text))]


def parse_palette(data):
    """[(r, g, b)] from a palette file's bytes or pasted text: a .png or .gif (its distinct opaque colours, in order), a GIMP
    .gpl, a JASC .pal, or anything with hex codes in it (a Lospec .hex file, "#1a1c2c, #5d275d", a game's own script).
    Repeats are dropped. Raises ValueError with a readable message."""
    if isinstance(data, (bytes, bytearray)) and (bytes(data[:8]) == b"\x89PNG\r\n\x1a\n" or bytes(data[:6]) in (b"GIF87a", b"GIF89a")):
        colors = _image_colors(bytes(data))
    else:
        text = bytes(data).decode("utf-8-sig", errors="replace") if isinstance(data, (bytes, bytearray)) else str(data or "")
        head = text.lstrip().split("\n", 1)[0].strip()
        if head.startswith("GIMP Palette"):
            colors = _gpl(text.lstrip())
        elif head.startswith("JASC-PAL"):
            colors = _jasc(text.lstrip())
        else:
            colors = _hex(text)
    colors = list(dict.fromkeys(colors))
    if len(colors) < 2:
        raise ValueError(f"A palette needs at least 2 colours; this one has {len(colors)}")
    if len(colors) > MAX_COLORS:
        raise ValueError(f"A palette has at most {MAX_COLORS} colours; this one has {len(colors)}")
    return colors


class Palette:
    """A game's palette: its colours (RGB and Lab) and a name for reports."""

    def __init__(self, colors, name=""):
        colors = [parse_color(c) if isinstance(c, str) else tuple(int(v) for v in c) for c in colors]
        colors = list(dict.fromkeys(colors))
        if not 2 <= len(colors) <= MAX_COLORS:
            raise ValueError(f"A palette needs 2 to {MAX_COLORS} colours; this one has {len(colors)}")
        if any(not 0 <= v <= 255 for c in colors for v in c):
            raise ValueError("Palette colours must be 0 to 255 a channel")
        self.rgb = np.array(colors, dtype=np.uint8)
        self.lab = _rgb_to_lab(self.rgb.astype(np.float64))
        self.name = str(name or "")

    def __len__(self):
        return len(self.rgb)

    @property
    def hexes(self):
        return [hex_of(c) for c in self.rgb]

    def index_of(self, color):
        rgb = parse_color(color)
        hits = np.flatnonzero((self.rgb == np.array(rgb, dtype=np.uint8)).all(1))
        if not len(hits):
            raise ValueError(f"The outline colour {hex_of(rgb)} is not in the palette")
        return int(hits[0])

    def darkest(self):
        return int(np.argmin(self.lab[:, 0]))


# ---- saved palettes ------------------------------------------------------------------------------------------------------
class PaletteStore:
    """Palettes saved by name, in the library folder (one JSON file the character library never reads)."""

    _lock = threading.Lock()

    def __init__(self, root):
        self.path = pathlib.Path(root) / STORE_FILE

    def _read(self):
        try:
            data = json.loads(atomic.read_text(self.path))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            raise ValueError(f"Could not read the saved palettes ({self.path.name}): {e}") from None
        return data.get("palettes", {}) if isinstance(data, dict) and isinstance(data.get("palettes"), dict) else {}

    def _write(self, palettes):
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"palettes": palettes}, indent=2), encoding="utf-8")
        atomic.replace(tmp, self.path)

    @staticmethod
    def clean_name(name):
        name = " ".join(str(name or "").split())
        if not name or len(name) > NAME_LIMIT or any(ord(c) < 32 for c in name):
            raise ValueError(f"A palette name is 1 to {NAME_LIMIT} characters")
        return name

    def _find(self, palettes, name):
        if name in palettes:
            return name
        folded = {k.casefold(): k for k in palettes}
        return folded.get(" ".join(str(name or "").split()).casefold())

    def list(self):
        palettes = self._read()
        return [{"name": k, "colors": v.get("colors", []), "source": v.get("source", ""), "saved": v.get("saved")}
                for k, v in sorted(palettes.items(), key=lambda kv: kv[0].casefold())]

    def get(self, name):
        palettes = self._read()
        key = self._find(palettes, name)
        if key is None:
            raise NotFound(name)
        entry = palettes[key]
        return {"name": key, "colors": entry.get("colors", []), "source": entry.get("source", ""), "saved": entry.get("saved")}

    def palette(self, name):
        """The saved palette as a Palette. ValueError (readable) when there is none by that name."""
        try:
            entry = self.get(name)
        except KeyError:
            names = ", ".join(p["name"] for p in self.list()) or "none saved yet"
            raise ValueError(f"No saved palette called {name!r} (saved: {names})") from None
        return Palette(entry["colors"], entry["name"])

    def save(self, name, colors, source=""):
        name = self.clean_name(name)
        palette = Palette(colors, name)
        with self._lock:
            palettes = self._read()
            key = self._find(palettes, name)
            if key is not None and key != name:
                palettes.pop(key)                       # saving "mygame" over "MyGame" renames it
            palettes[name] = {"colors": palette.hexes, "source": str(source or "")[:200],
                              "saved": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
            self._write(palettes)
        return self.get(name)

    def delete(self, name):
        with self._lock:
            palettes = self._read()
            key = self._find(palettes, name)
            if key is None:
                raise NotFound(name)
            palettes.pop(key)
            self._write(palettes)
        return key


def resolve(value, root=None, name=""):
    """A Palette from what a caller passed: a Palette, a list of colours, a saved palette's name (with `root`, the library
    folder), or pasted text with hex codes. ValueError when it is none of them."""
    if isinstance(value, Palette):
        return value
    if isinstance(value, (list, tuple)):
        return Palette(value, name or "custom")
    text = str(value or "").strip()
    if not text:
        raise ValueError("No palette given")
    store = PaletteStore(root) if root is not None else None
    if store is not None and store._find(store._read(), text) is not None:
        return store.palette(text)
    if _HEX.search(text) or store is None:
        return Palette(parse_palette(text), name or "custom")
    return store.palette(text)                   # not a saved name and no colours in it: say which names there are


# ---- the lock ------------------------------------------------------------------------------------------------------------
def _pack(rgb):
    rgb = rgb.astype(np.int64)
    return (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]


def _unpack(keys):
    return np.stack([(keys >> 16) & 255, (keys >> 8) & 255, keys & 255], axis=-1).astype(np.float64)


def _distances(lab, pal_lab):
    """(N, P) CIE76 distances, in float32 chunks so a 1024 px set of frames does not need gigabytes."""
    out = np.empty((len(lab), len(pal_lab)), dtype=np.float32)
    for i in range(0, len(lab), 32768):
        part = lab[i:i + 32768]
        d = ((part[:, None, :] - pal_lab[None, :, :]) ** 2).sum(-1)
        out[i:i + 32768] = np.sqrt(d)
    return out


def _best_subset(dist, weights, limit, keep=None):
    """At most `limit` palette indexes that fit these colours best: start from the colours something is nearest to, then
    drop, one at a time, the one whose loss costs least (each pixel moving to its next-nearest kept colour)."""
    kept = sorted(set(dist.argmin(1).tolist()) | ({keep} if keep is not None else set()))
    while len(kept) > limit:
        sub = dist[:, kept]
        if sub.shape[1] < 2:
            break
        two = np.partition(sub, 1, axis=1)[:, :2]
        best = sub.argmin(1)
        loss = np.zeros(len(kept))
        np.add.at(loss, best, weights * (two[:, 1] - two[:, 0]))
        if keep is not None:
            loss[kept.index(keep)] = np.inf
        kept.pop(int(np.argmin(loss)))
    return np.array(kept)


_HUES = ((20, "pink-red"), (45, "red"), (70, "orange"), (100, "yellow"), (160, "green"), (220, "teal"), (290, "blue"),
         (330, "purple"), (360, "pink-red"))


NEUTRALS = ("black", "dark grey", "grey", "light grey", "white")


def colour_name(lab):
    """A plain name for a Lab colour, for the report: 'dark blue', 'peach or tan (a skin tone)', 'grey'."""
    lightness, a, b = (float(v) for v in lab)
    chroma = math.hypot(a, b)
    if chroma < 8 or (lightness < 25 and chroma < 15):          # a game's near-black ink is often a little blue: still black
        return ("black" if lightness < 22 else "dark grey" if lightness < 40 else "grey" if lightness < 70
                else "light grey" if lightness < 92 else "white")
    hue = math.degrees(math.atan2(b, a)) % 360
    name = next(n for top, n in _HUES if hue < top)
    if 30 <= hue < 80 and 10 <= chroma < 45:
        return "peach or tan (a skin tone)" if lightness >= 55 else "brown"
    if name in ("orange", "red") and lightness < 50:
        return "brown" if name == "orange" else "dark red"
    if name == "yellow" and lightness < 55:
        return "olive"
    return f"light {name}" if lightness >= 78 else f"dark {name}" if lightness < 35 else name


def family(name):
    """What a colour name says without its lightness: a shade going darker or lighter is not a change of colour."""
    if name in NEUTRALS:
        return "neutral"
    return name.removeprefix("light ").removeprefix("dark ")


def _plain(name):
    """A colour name for "the palette has no ... close to it": its family, with the greys and white said as "grey"."""
    return "grey" if name in NEUTRALS else family(name)


def check(images, palette):
    """What a game's palette check sees: {"in_palette": bool, "off_palette_pixels", "colors_off", "soft_alpha_pixels",
    "opaque_pixels"}. Opaque means alpha 128 or more, as that game's own palette check counts it."""
    allowed = set(_pack(palette.rgb).tolist())
    off, soft, opaque, colors_off = 0, 0, 0, set()
    for im in images:
        a = np.asarray(im.convert("RGBA"))
        alpha = a[..., 3]
        soft += int(np.count_nonzero((alpha > 0) & (alpha < 255)))
        keys = _pack(a[..., :3][alpha >= 128])
        opaque += len(keys)
        bad = keys[~np.isin(keys, list(allowed))]
        off += len(bad)
        colors_off |= {hex_of(_unpack(np.array([k]))[0]) for k in np.unique(bad)[:20]}
    return {"in_palette": off == 0 and soft == 0, "off_palette_pixels": off, "colors_off": sorted(colors_off),
            "soft_alpha_pixels": soft, "opaque_pixels": opaque}


def lock(frames, palette, max_colors=None, outline=False, outline_color=None):
    """(frames, report): the frames in the palette's colours only, sharing one mapping.

    Every pixel with alpha 128 or more goes to the nearest palette colour in Lab and becomes opaque; the rest become fully
    transparent (RGB 0). `max_colors` keeps at most that many palette colours for the whole set, the outline's included.
    `outline` adds a 1px outline around each figure in `outline_color` (a hex code in the palette; default the darkest).
    """
    if max_colors is not None:
        max_colors = int(max_colors)
        if not 2 <= max_colors <= MAX_COLORS:
            raise ValueError(f"The colour limit must be 2 to {MAX_COLORS}")
    edge_index = (palette.index_of(outline_color) if outline_color else palette.darkest()) if outline else None
    arrays = [np.asarray(f.convert("RGBA")) for f in frames]
    solids = [a[..., 3] >= 128 for a in arrays]
    per_frame = [np.unique(_pack(a[..., :3][s]), return_counts=True) for a, s in zip(arrays, solids)]
    if per_frame and any(len(k) for k, _ in per_frame):
        keys = np.unique(np.concatenate([k for k, _ in per_frame]))
        counts = np.zeros(len(keys), dtype=np.int64)
        for k, c in per_frame:
            np.add.at(counts, np.searchsorted(keys, k), c)
    else:
        keys, counts = np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64)
    lab = _rgb_to_lab(_unpack(keys)) if len(keys) else np.zeros((0, 3))
    allowed = np.arange(len(palette))
    if max_colors is not None and len(keys):
        coarse = ((keys >> 19) << 10) | (((keys >> 11) & 31) << 5) | ((keys >> 3) & 31)   # 5 bits a channel: at most 32,768
        ckeys, cinv = np.unique(coarse, return_inverse=True)
        cweights = np.zeros(len(ckeys))
        np.add.at(cweights, cinv.ravel(), counts)
        clab = np.zeros((len(ckeys), 3))
        np.add.at(clab, cinv.ravel(), lab * counts[:, None])
        clab /= cweights[:, None]
        allowed = _best_subset(_distances(clab, palette.lab), cweights, max_colors, edge_index)
    choice = np.zeros(len(keys), dtype=np.int64)
    delta = np.zeros(len(keys), dtype=np.float64)
    if len(keys):
        dist = _distances(lab, palette.lab[allowed])
        local = dist.argmin(1)
        choice = allowed[local]
        delta = dist[np.arange(len(keys)), local].astype(np.float64)

    out = []
    for a, s in zip(arrays, solids):
        res = np.zeros(a.shape, dtype=np.uint8)
        if s.any():
            idx = choice[np.searchsorted(keys, _pack(a[..., :3][s]))]
            res[s, :3] = palette.rgb[idx]
            res[s, 3] = 255
            if edge_index is not None:
                p = np.pad(s, 1)
                edge = ~s & (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:])
                res[edge, :3] = palette.rgb[edge_index]
                res[edge, 3] = 255
        out.append(Image.fromarray(res, "RGBA"))
    used = sorted(set(choice.tolist()) | ({edge_index} if edge_index is not None and any(s.any() for s in solids) else set()))
    report = _report(palette, keys, counts, lab, choice, delta, used, max_colors, edge_index)
    report["check"] = check(out, palette)
    return out, report


def _report(palette, keys, counts, lab, choice, delta, used, max_colors, edge_index):
    total = int(counts.sum())
    share = {}
    for c, n in zip(choice.tolist(), counts.tolist()):
        share[c] = share.get(c, 0) + n
    report = {
        "palette": palette.name, "palette_colors": len(palette), "max_colors": max_colors,
        "outline": hex_of(palette.rgb[edge_index]) if edge_index is not None else None,
        "colors_used": [hex_of(palette.rgb[c]) for c in used],
        "shares": {hex_of(palette.rgb[c]): round(n / total, 4) for c, n in sorted(share.items(), key=lambda kv: -kv[1])} if total else {},
        "mean_delta_e": round(float((delta * counts).sum() / total), 2) if total else 0.0,
        "far_share": round(float(counts[delta > FAR_DELTA_E].sum() / total), 4) if total else 0.0,
        "far": [], "warnings": [],
    }
    if not total:
        report["warnings"].append("Nothing to map: the frames are empty")
        return report
    far = delta > FAR_DELTA_E
    groups = {}
    for i in np.flatnonzero(far):
        key = (colour_name(lab[i]), int(choice[i]))
        g = groups.setdefault(key, [0, 0.0])
        g[0] += int(counts[i])
        g[1] += float(delta[i]) * int(counts[i])
    parts = sorted(((n / total, name, c, d / n) for (name, c), (n, d) in groups.items()), reverse=True)
    for part_share, name, c, mean in parts:
        if part_share < REPORT_SHARE or len(report["far"]) >= REPORT_PARTS:
            break
        to = hex_of(palette.rgb[c])
        to_name = colour_name(palette.lab[c])
        changed = family(name) != family(to_name) and "black" not in (name, to_name)    # a shadow going black is shading
        report["far"].append({"from": name, "to": to, "to_name": to_name, "share": round(part_share, 4),
                              "delta_e": round(mean, 1), "changed_colour": changed})
        if changed and part_share >= WARN_SHARE and mean >= WARN_DELTA_E:   # shading is what a palette does
            report["warnings"].append(f"{_percent(part_share)} of the figure, {name}, became {to_name} ({to}, delta E "
                                      f"{mean:.0f}): the palette has no {_plain(name)} close to it")
    return report


def _percent(share):
    return f"{share * 100:.0f}%" if share >= 0.01 else f"{share * 100:.1f}%"


def summary(report):
    """One line for the command line: how many colours, how close, and whether the game's check would pass."""
    check_ = report.get("check") or {}
    verdict = ("every pixel is in the palette" if check_.get("in_palette")
               else f"{check_.get('off_palette_pixels', 0)} pixels outside the palette")
    limit = f" (limit {report['max_colors']})" if report.get("max_colors") else ""
    return (f"Palette {report.get('palette') or 'custom'}: {len(report.get('colors_used', []))} of "
            f"{report.get('palette_colors')} colours used{limit}, average delta E {report.get('mean_delta_e')}, {verdict}.")
