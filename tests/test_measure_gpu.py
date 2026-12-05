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
