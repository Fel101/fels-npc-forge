"""What this PC can make: the tiers measured in data/hardware.json (docs/hardware.md, scripts/measure_gpu.py), which tier
the card ComfyUI draws on is, and the picture engines each tier starts with.

A tier is a size of graphics card: 8, 12, 16, 24 or 32 GB, or "none" for a PC without one big enough (and without ComfyUI).
What a tier makes is measured, not guessed: a pipeline is in a tier when it ran on a card of that size (the measuring
script makes the R9700 look smaller; the 8 GB MOSS-Image runs are a real 8 GB card, an RTX 5070 Laptop GPU), or, where it was
not run at that size, when its peak on the full card fits. One that finished there but took more than SLOW times as long as
on the full card is listed as slow.

ComfyUI keeps what does not fit on the card in the PC's RAM and streams it across (measured 2026-12-07): on a smaller card a
picture is slower and needs more RAM beside the card, so the engines a tier starts with are the best ones that run there at
their usual speed and leave the PC two thirds of its RAM (RAM_SHARE). The others stay a choice, listed with what they need."""

import json
import pathlib
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "hardware.json"
TIERS = (("32", 32), ("24", 24), ("16", 16), ("12", 12), ("8", 8))   # largest first
SLACK_MB = 1536            # a card sold as N GB reports a little less (a 16 GB card: about 16,300 MB)
HEADROOM_MB = 1024         # the desktop and the driver keep about this much of the card
SLOW = 3                   # slower than this many times its time on the full card: it crawled, and does not count
                           # (memory used through the card from the PC's own is shown in the table, but decides nothing: a
                           # Qwen portrait on a 24 GB card used 4.7 GB of it and took 36 s against 26 s on the full card)
SHARED_ROOM_MB = 8192      # what a small voice model and a chat model take beside the pictures (the owner's Kokoro + LM Studio)
NO_CARD = ["Characters: their details, personalities and backstories", "Dialogue packs (JSON, Ink, Yarn Spinner)",
           "Cast packs", "Scenes' scripts", "The MCP server for AI agents"]
# The engines a tier may start with, best first (all commercially clear).
IMAGE_ORDER = ("qwen2512", "zimage")
EDIT_ORDER = ("qwen2511",)
# MOSS-Image draws and edits on an 8 GB card (the RTX 5070 laptop, 2026-12-05), where none of those fits. A tier starts its
# portraits with it only when none of them runs there (or fits the PC's RAM).
LAST_RESORT = "moss"
# Below the full card, expressions start with MOSS-Image Edit: on 24 and 16 GB it took about 33 and 40 s an edit against
# Qwen-Image-Edit 2511's 60 and 65 s, with half the RAM, and kept the face on a Z-Image Turbo portrait (the owner's choice 2a,
# from the 2026-12-07 measurements). The full card keeps Qwen-Image-Edit.
FAST_EDIT = "moss"
FAST_EDIT_BELOW_GB = 32
# A tier starts with an engine only when the RAM ComfyUI used beside a card of that size is at most this share of the PC's RAM:
# Windows, the browser, NPC Forge and a voice or chat model need the rest (on the 32 GB laptop, 2026-12-05, about 26 GB was in
# use at times). Unknown RAM counts as USUAL_RAM_MB, what a PC with an 8 to 16 GB card usually has.
RAM_SHARE = 1 / 3
USUAL_RAM_MB = 32 * 1024

_lock = threading.Lock()
_cache = {}


def load():
    """The measured table: {"measured", "card", "pipelines": [{"id", "what", "engine", "runs": {"32": {...}, ...}}]}."""
    with _lock:
        if "table" not in _cache:
            try:
                _cache["table"] = json.loads(DATA.read_text("utf-8"))
            except (OSError, ValueError):
                _cache["table"] = {"pipelines": []}
        return _cache["table"]


def tier_for(total_mb):
    """The tier of a card with `total_mb` of memory: "32", "24", "16", "8" or "none"; None when it is not known."""
    if not total_mb:
        return None
    for tier, gb in TIERS:
        if total_mb >= gb * 1024 - SLACK_MB:
            return tier
    return "none"


def _gb(tier):
    return dict(TIERS).get(tier, 0)


_RANK = {None: 0, "slow": 1, "yes": 2}


def fit(row, tier, rows=None):
    """How a measured pipeline runs on a card of this tier: "yes", "slow" (it finished there, but took more than SLOW times
    as long as on the full card), or None (it failed there; or, not run there, its peak on the full card does not fit).
    A pipeline made from another's pictures (row["needs"]: a 3D model from the model sheet) runs no better than that one."""
    own = _own_fit(row, tier)
    for need in row.get("needs") or []:
        other = next((r for r in (rows if rows is not None else load().get("pipelines") or []) if r.get("id") == need), None)
        if other is not None:
            own = min(own, fit(other, tier, rows), key=_RANK.get)
    return own


def _own_fit(row, tier):
    gb = _gb(tier)
    if not gb:
        return None
    runs = row.get("runs") or {}
    run = runs.get(tier)
    full = runs.get("32")
    if run is not None:
        if run.get("status") != "done":
            return None
        return "slow" if slower(row, tier) > SLOW else "yes"
    if full and full.get("status") == "done" and (full.get("vram_mb") or 0) <= gb * 1024 - HEADROOM_MB:
        return "yes"
    # Not run here, and too big on the full card to say: a smaller card it ran on at its usual speed says it (ComfyUI fills
    # the full card with what it may keep; MOSS-Image's expressions ran on 8 GB, 2026-12-05).
    return "yes" if any(0 < _gb(small) < gb and _own_fit(row, small) == "yes" for small in runs) else None


def slower(row, tier):
    """How many times as long the pipeline took on this tier's card as on the full card (1.0 when not measured there)."""
    runs = row.get("runs") or {}
    run, full = runs.get(tier), runs.get("32")
    if not run or not full or run is full or not full.get("seconds"):
        return 1.0
    return (run.get("seconds") or 0) / full["seconds"]


def fits(row, tier, rows=None):
    """Whether a measured pipeline runs on a card of this tier at about its usual speed."""
    return fit(row, tier, rows) == "yes"


def _times(row, tier, rows):
    """How many times as long as on the full card, counting the pictures it is made from."""
    needed = [r for r in rows if r.get("id") in (row.get("needs") or [])]
    return max([slower(row, tier)] + [_times(r, tier, rows) for r in needed])


def ram_mb(row, tier):
    """The RAM ComfyUI used for this pipeline beside a card of this tier: its run there, else the nearest smaller card's it ran
    on (a smaller card needs more RAM beside it), else the full card's; 0 when never measured."""
    runs = row.get("runs") or {}
    for size, gb in TIERS:
        if gb <= _gb(tier) and runs.get(size) and runs[size].get("status") == "done":
            return runs[size].get("ram_private_mb") or 0
    return (runs.get("32") or {}).get("ram_private_mb") or 0


def filled(row, tier):
    """Whether the run at this tier had the card really that size: a real card, or the R9700 with the helper holding the rest.
    One with ComfyUI's own setting alone (the 8 GB SenseNova and Z-Image runs, 2026-12-07) had the rest of the card to spill
    into, so it shows what can run there, not what a tier should start with."""
    run = (row.get("runs") or {}).get(tier)
    return run is None or run.get("helper") is not False


def ram_room(pc_ram_mb=None):
    """The RAM an engine may use beside the card and still be a tier's default, on a PC with this much RAM."""
    return int((pc_ram_mb or USUAL_RAM_MB) * RAM_SHARE)


def _first(kind, tier, rows, pc_ram_mb=None):
    """The best engine of this kind whose deciding pipelines all run on the tier, at their usual speed if one does, else slowly,
    within the RAM a default may use below the full card (where nothing streams from RAM, what ComfyUI keeps there is its
    usual footprint); MOSS-Image only when none of the others does. Expressions start with MOSS-Image Edit below the full card
    (FAST_EDIT)."""
    order = IMAGE_ORDER if kind == "image" else EDIT_ORDER
    if kind == "edit" and _gb(tier) < FAST_EDIT_BELOW_GB:
        order = (FAST_EDIT,) + tuple(e for e in order if e != FAST_EDIT)
    room = ram_room(pc_ram_mb)
    below_full = _gb(tier) < TIERS[0][1]
    for engines, mind_ram in ((order, below_full), ((LAST_RESORT,), False)):
        for wanted in (("yes",), ("yes", "slow")):
            for engine in engines:
                deciding = [row for row in rows if row.get("engine") == f"{kind}:{engine}" and row.get("default")]
                if deciding and all(fit(row, tier, rows) in wanted
                                    and (not mind_ram or (ram_mb(row, tier) <= room and filled(row, tier)))
                                    for row in deciding):
                    return engine
    return None


def tier_summary(tier, table=None, pc_ram_mb=None):
    """{"tier", "makes", "slow", "more_ram", "defaults", "start_ram_gb", ...} for one tier: what it makes from the table, what
    it makes slowly (with the RAM it used beside the card), what else needs more RAM beside the card than a default may use
    on this PC, the engines it starts with (and the RAM they use when that is more: MOSS-Image beside an 8 GB card), and
    whether One model at a time is likely needed there."""
    table = table or load()
    rows = table.get("pipelines") or []
    if tier in (None, "none"):
        return {"tier": tier, "makes": list(NO_CARD), "slow": [], "more_ram": [], "defaults": {}, "start_ram_gb": None,
                "needs_switch": None, "need_mb": None, "need_engine": None, "whole_card": False}
    makes = [row.get("makes") or row["what"] for row in rows if fits(row, tier, rows) and row.get("listed", True)]
    slow = [{"what": row.get("makes") or row["what"], "times": round(_times(row, tier, rows), 1),
             "ram_gb": round(ram_mb(row, tier) / 1024)}
            for row in rows if fit(row, tier, rows) == "slow" and row.get("listed", True)]
    room = ram_room(pc_ram_mb)
    defaults = {key: engine for key, engine in (("image_model", _first("image", tier, rows, pc_ram_mb)),
                                                ("edit_model", _first("edit", tier, rows, pc_ram_mb))) if engine}
    started = {f"image:{defaults.get('image_model')}", f"edit:{defaults.get('edit_model')}"}
    below_full = _gb(tier) < TIERS[0][1]                  # (the full card streams nothing from RAM: it decides nothing there)
    more_ram = [{"what": row.get("makes") or row["what"], "ram_gb": round(ram_mb(row, tier) / 1024)}
                for row in rows if below_full and fits(row, tier, rows) and row.get("listed", True)
                and row.get("engine") not in started and ram_mb(row, tier) > room]
    start_ram = max((ram_mb(row, tier) for row in rows if row.get("default") and row.get("engine") in started), default=0)
    # What each chosen engine needs to run at its usual speed: the room of the smallest card its deciding pipelines all ran
    # on that way (ComfyUI fills a bigger card with what it may keep, so a peak on the full card says little), else its peak
    # on this tier's card. The switch line names the engine that needs the most.
    need, need_engine = 0, None
    for kind, engine in (("image", defaults.get("image_model")), ("edit", defaults.get("edit_model"))):
        deciding = [row for row in rows if row.get("default") and row.get("engine") == f"{kind}:{engine}"]
        if not engine or not deciding:
            continue
        room = next((gb * 1024 - HEADROOM_MB for small, gb in reversed(TIERS) if gb <= _gb(tier)
                     and all(row["runs"].get(small) and fits(row, small, rows) for row in deciding)), None)
        if room is None:
            room = max((row["runs"].get(tier) or row["runs"].get("32") or {}).get("vram_mb") or 0 for row in deciding)
        if room > need:
            need, need_engine = room, f"{kind}:{engine}"
    room = _gb(tier) * 1024 - HEADROOM_MB
    needs = bool(need and need + SHARED_ROOM_MB >= room)      # (only just fits: keep it on)
    return {"tier": tier, "makes": list(NO_CARD) + makes, "slow": slow, "more_ram": more_ram, "defaults": defaults,
            "start_ram_gb": round(start_ram / 1024) if below_full and start_ram > ram_room(pc_ram_mb) else None,
            "needs_switch": needs, "need_mb": need or None, "need_engine": need_engine, "whole_card": bool(need and need >= room)}


RAM_MARGIN_MB = 4096       # over the RAM ComfyUI's process used at that card size
VRAM_MARGIN_MB = 512       # under what a card of that size leaves free


def _engine_rows(engine):
    """The pipelines that measure an engine: those that decide a tier's defaults, else all of its own (SenseNova's)."""
    rows = [row for row in load().get("pipelines") or [] if row.get("engine") == engine]
    return [row for row in rows if row.get("default")] or rows


def start_options(engine):
    """[(free RAM MB, free VRAM MB), ...] a big picture engine ("image:zimage") may start with, one for each card size its
    pipelines all finished on (slowly or not: a slow picture beats a refused one), smallest card first. A smaller card needs
    more RAM beside it, since ComfyUI keeps there what the card cannot hold (SenseNova: 15 GB beside an 8 GB card, 6 GB beside
    a 16 GB one, 2026-12-07), so enough of either card or RAM with the other will do. [] when the table has no such run (the
    engine's own figures stand)."""
    rows, options = _engine_rows(engine), []
    for tier, gb in reversed(TIERS):                      # smallest first
        runs = [row.get("runs", {}).get(tier) for row in rows]
        if rows and all(run is not None for run in runs) and all(fit(row, tier) for row in rows):
            ram = max(run.get("ram_private_mb") or 0 for run in runs)
            options.append((ram + RAM_MARGIN_MB, gb * 1024 - HEADROOM_MB - VRAM_MARGIN_MB))
    return options


def start_needs(engine):
    """(free RAM MB, free VRAM MB) for the smallest card size the engine finished on (start_options' first), or None."""
    options = start_options(engine)
    return options[0] if options else None


def measured_on(engine, total_mb):
    """Whether the engine's pipelines finished on a card of this size (slowly or not): there a full card is the RAM working
    with it, not a crawl, and its measured time says how long a picture may take."""
    tier = tier_for(total_mb)
    rows = _engine_rows(engine)
    return bool(rows and tier and tier != "none" and all(fit(row, tier) for row in rows)
                and all(row.get("runs", {}).get(tier) for row in rows))


def picture_limit(engine, total_mb, usual):
    """How long one picture may take on a card of this size: twice the longest one measured there, when that is more than the
    `usual` limit (Qwen-Image-Edit's first picture on 12 GB took 616 s, read from disk while RAM was short)."""
    if not measured_on(engine, total_mb):
        return usual
    tier = tier_for(total_mb)
    longest = max((max(run.get("step_seconds") or [run.get("seconds") or 0])
                   for row in _engine_rows(engine) for run in [row["runs"][tier]]), default=0)
    return max(usual, int(2 * longest))


def remember(total_mb, device=None, ram_mb=None):
    """What /api/health last read of ComfyUI's card (and of the RAM of the PC it runs on), for the defaults of a request that
    names no engine."""
    with _lock:
        _cache["card"] = {"total_mb": total_mb, "device": device, "ram_mb": ram_mb}


def small_card(total_mb, device=None):
    """Whether this is a graphics card smaller than the smallest measured tier (a 4 or 6 GB card), as against no card at all
    (ComfyUI on the CPU, or no reading yet). No picture engine is measured for such a card, so none is picked for it."""
    return tier_for(total_mb) == "none" and not str(device or "").lower().startswith("cpu")


def your_pc(total_mb=None, device=None, ram_mb=None):
    """The "Your PC" box: {"device", "total_mb", "ram_mb", "ram_room_mb", "tier", "small_card", ...the tier's summary}; from the
    last reading when none is given."""
    if total_mb is None:
        with _lock:
            card = dict(_cache.get("card") or {})
        total_mb, device, ram_mb = card.get("total_mb"), card.get("device"), card.get("ram_mb")
    tier = tier_for(total_mb)
    return {"device": device, "total_mb": total_mb, "ram_mb": ram_mb, "ram_room_mb": ram_room(ram_mb), "tier": tier,
            "small_card": small_card(total_mb, device), **tier_summary(tier, pc_ram_mb=ram_mb)}


def small_card_note():
    """A sentence for a picture that failed on a card below the measured tiers, or "" on any other PC: the files a default
    engine lacks there are not a download to make, since nothing is measured to fit (the 8 GB RTX 5070 test, 2026-12-04,
    before 8 GB had a tier)."""
    pc = your_pc()
    if not pc["small_card"]:
        return ""
    gb = round(pc["total_mb"] / 1024)
    return (f" No picture model is measured on {gb} GB cards yet (the smallest measured is {TIERS[-1][1]} GB): before "
            "downloading these files, see Your PC in Models & options.")


def default_engines():
    """The picture engines the tier of the last-read card starts with ({} while no card has been read)."""
    with _lock:
        card = dict(_cache.get("card") or {})
    tier = tier_for(card.get("total_mb"))
    return tier_summary(tier, pc_ram_mb=card.get("ram_mb"))["defaults"] if tier else {}
