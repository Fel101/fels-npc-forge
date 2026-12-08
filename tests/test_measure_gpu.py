"""scripts/measure_gpu.py: what it makes before each pipeline (the measuring itself needs a GPU and is run by hand)."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_gpu.py"


@pytest.fixture(scope="module")
def measure():
    spec = importlib.util.spec_from_file_location("measure_gpu", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (ImportError, ValueError, AttributeError, OSError) as exc:        # it reads Windows' process counters
        pytest.skip(f"measure_gpu.py does not load here: {exc}")
    return module


def test_each_engines_expressions_start_from_its_own_portrait_in_the_default_order(measure):
    """The default order draws MOSS-Image's portrait, then Z-Image's and Qwen-Image's. MOSS-Image's expressions draw their
    portrait again rather than edit Qwen's, and Qwen-Image-Edit's after them draw Qwen's again (Codex's review of 1.3.2)."""
    firsts = dict(measure.plan(list(measure.PIPELINES)))
    assert list(measure.PIPELINES)[:4] == ["portrait-moss", "portrait-zimage", "portrait-qwen2512", "expressions-moss"]
    assert firsts["expressions-moss"] == ["portrait-moss"]
    assert firsts["expressions-qwen2511"] == ["portrait-qwen2512"]
    assert firsts["sprite-qwen2511"] == firsts["sheet-qwen2511"] == []           # Qwen's portrait is the current one
    assert firsts["walk-qwen2511"] == firsts["3d-hunyuan21"] == firsts["3d-trellis2"] == []    # the sprite is there
    assert all(firsts[p] == [] for p in measure.PIPELINES if p.startswith("portrait-"))


def test_a_short_list_makes_only_what_is_missing(measure):
    assert measure.plan(["portrait-moss", "expressions-moss"]) == [("portrait-moss", []), ("expressions-moss", [])]
    assert measure.plan(["expressions-moss"]) == [("expressions-moss", ["portrait-moss"])]
    assert measure.plan(["walk-qwen2511"]) == [("walk-qwen2511", ["sprite-qwen2511"])]
    assert measure.plan(["sprite-qwen2511", "walk-qwen2511"]) == [("sprite-qwen2511", ["portrait-qwen2512"]),
                                                                  ("walk-qwen2511", [])]


def test_the_new_jobs_start_from_their_own_pictures(measure):
    assert measure.plan(["3d-hunyuan21-moss"]) == [("3d-hunyuan21-moss", ["portrait-moss", "sprite-moss"])]
    assert measure.ENGINE_OF["expressions-sensenova"] == "edit:sensenova"
    assert "expressions-moss-zimage" in measure.UNLISTED


def _row(card_gb, status="done", vram_gb=7.0, job_status="done", **more):
    return {"pipeline": "expressions-moss", "card_gb": card_gb, "status": status, "job_status": job_status,
            "vram_mb": int(vram_gb * 1024), "seconds": 160, "ram_private_mb": 5900, "device": "cuda:0 AMD Radeon AI PRO R9700 : native",
            "measured": "2026-12-07", **more}


def test_a_run_past_its_card_counts_when_this_amd_cards_bigger_working_memory_explains_it(measure):
    """On the R9700 ComfyUI's working memory is 2.8 to 3.8 GB bigger than on NVIDIA (a MOSS portrait at "8 GB": 9.1 GB here,
    6.3 GB on the laptop's real 8 GB card), so such a run is marked invalid by the inside-the-card rule but still counts."""
    assert measure.over_mb(_row(32, vram_gb=30)) == 0
    assert measure.over_mb(_row(16, vram_gb=17.5)) == int(17.5 * 1024) - 15 * 1024
    assert measure.counts(_row(16, vram_gb=14))
    assert measure.counts(_row(16, status="invalid", vram_gb=18.5))                  # 3.5 GB over
    assert not measure.counts(_row(16, status="invalid", vram_gb=20))                # 5 GB over: more than the card explains
    assert not measure.counts(_row(16, status="invalid", vram_gb=16, job_status="error"))


def test_a_table_rebuilt_from_new_runs_keeps_the_old_ones_it_has_no_new_run_for(measure, tmp_path):
    import json
    runs = {"expressions-moss-16gb.json": _row(16, status="invalid", vram_gb=17.0),
            "expressions-moss-8gb.json": _row(8, helper=False), "expressions-moss-32gb.json": _row(32, vram_gb=17.2)}
    for name, row in runs.items():
        (tmp_path / name).write_text(json.dumps(row), "utf-8")
    keep = {"measured": "2026-12-05", "card": "AMD Radeon AI PRO R9700 (the 8 GB rows: NVIDIA GeForce RTX 5070 Laptop GPU)",
            "pipelines": [{"id": "expressions-moss", "runs": {"24": {"status": "done", "seconds": 134}}},
                          {"id": "portrait-mage", "what": "Portrait, Mage-Flow", "engine": "image:mage", "listed": False,
                           "runs": {"32": {"status": "done", "seconds": 40}}}]}
    table = measure.build_table(tmp_path, keep)
    assert table["measured"] == "2026-12-07" and table["card"] == keep["card"]            # the kept line names both cards
    rows = {row["id"]: row for row in table["pipelines"]}
    assert set(rows["expressions-moss"]["runs"]) == {"8", "16", "24", "32"}
    assert rows["expressions-moss"]["runs"]["16"]["status"] == "done" and rows["expressions-moss"]["runs"]["16"]["over_mb"] == 2048
    assert rows["expressions-moss"]["runs"]["8"]["helper"] is False and "helper" not in rows["expressions-moss"]["runs"]["32"]
    assert rows["expressions-moss"]["default"] is True and rows["expressions-moss"]["engine"] == "edit:moss"
    assert [row["id"] for row in table["pipelines"]][-1] == "portrait-mage"               # an old job measure_gpu.py no longer has
    assert rows["portrait-mage"]["runs"]["32"]["seconds"] == 40
