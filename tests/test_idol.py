"""Idol (Sperid Labs' TripoSplat fine-tune): the graph, what it needs, and how its colour survives the clean-up.

Nothing here needs a GPU. The graph is checked the way tests/test_trellis2.py checks Trellis2's: every link goes to a node
that is there, the settings are the template's own, and the step feeds it the one picture it needs.
"""
import copy
import io
import threading
import types

import pytest
from PIL import Image

from npcgen import config, three_d
from npcgen.jobs import Jobs
from npcgen.library import Library

VIEWS = three_d.PIXAL_SHEET_VIEWS


# ---- the graph -------------------------------------------------------------------------------------------------------
def test_every_link_in_the_graph_goes_to_a_node_that_is_there():
    g = three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9)
    for node_id, node in g.items():
        for value in node["inputs"].values():
            for ref in (value if isinstance(value, list) and value and isinstance(value[0], str) else []):
                if isinstance(ref, list):
                    assert ref[0] in g, f"node {node_id} points at a node that is not there: {ref}"
    assert "20" not in g and "21" not in g


def test_the_graph_is_the_templates_own_settings():
    g = three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9)
    assert g["1"]["inputs"]["unet_name"] == three_d.IDOL_UNET
    assert g["2"]["inputs"]["clip_name"] == three_d.IDOL_CLIP
    assert g["3"]["inputs"]["vae_name"] == three_d.IDOL_DECODER
    assert g["4"]["inputs"]["vae_name"] == three_d.IDOL_ENCODER
    assert g["8"]["inputs"]["size"] == three_d.IDOL_SIZE
    assert g["10"]["inputs"]["steps"] == three_d.IDOL_STEPS
    assert g["10"]["inputs"]["cfg"] == three_d.IDOL_CFG
    assert g["10"]["inputs"]["sampler_name"] == "dpmpp_2m"
    assert g["11"]["inputs"]["num_gaussians"] == three_d.IDOL_GAUSSIANS
    assert g["12"]["inputs"]["solid"] is True
    assert g["12"]["inputs"]["color_sharpen"] == 2.0


def test_the_picture_is_cut_out_and_squared_before_the_model_sees_it():
    g = three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9)
    assert g["7"]["class_type"] == "RemoveBackground" and g["7"]["inputs"]["image"] == ["5", 0]
    assert g["8"]["inputs"]["image"] == ["5", 0] and g["8"]["inputs"]["mask"] == ["7", 0]
    assert g["9"]["inputs"]["image"] == ["8", 0]           # conditioning reads the cut-out, not the raw picture


def test_the_quality_setting_moves_only_the_grid():
    draft = three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9, quality="draft")
    standard = three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9)
    assert draft["12"]["inputs"]["resolution"] < standard["12"]["inputs"]["resolution"]
    # nothing else about the run changes: the same model, the same sampler, the same gaussians
    for node in ("1", "2", "3", "4", "10", "11"):
        assert draft[node] == standard[node]
    assert three_d.clean_idol_quality("bogus") == "standard" and three_d.clean_idol_quality("draft") == "draft"


def test_a_missing_seed_is_drawn_and_the_seed_fits_the_samplers_integer():
    g = three_d.idol_graph("ref.png [temp]", "npc1", "job1", None)
    assert 0 <= g["10"]["inputs"]["seed"] < 2 ** 31
    assert g["10"]["inputs"]["seed"] == g["11"]["inputs"]["seed"]


def test_the_saved_model_and_picture_are_found_by_their_node_not_by_order():
    entry = {"outputs": {"99": {"images": [{"filename": "decoy.png"}]},
                         "13": {"3d": [{"filename": "model.glb"}]},
                         "15": {"images": [{"filename": "preview.png"}]}}}
    assert three_d.saved_file(entry, "3d", "GLB model", node=three_d.IDOL_OUTPUTS[0])["filename"] == "model.glb"
    assert three_d.saved_file(entry, "images", "3D preview", node=three_d.IDOL_OUTPUTS[1])["filename"] == "preview.png"
    assert three_d.saved_file(entry, "3d", "GLB model", node="13")["filename"] == "model.glb"


def test_the_gpu_gate_sees_every_model_the_graph_loads():
    from npcgen import gpu
    models = gpu.graph_models(three_d.idol_graph("ref.png [temp]", "npc1", "job1", 9))
    for name in (three_d.IDOL_UNET, three_d.IDOL_CLIP, three_d.IDOL_DECODER, three_d.IDOL_ENCODER):
        assert name in models, name
    # (birefnet is not counted, for any generator: graph_models reads *Loader* nodes and this one is "Load...", a
    # pre-existing gap that affects Pixal3D and Trellis2 the same way. It costs one extra model load on a switch.)
    assert "ref.png [temp]" not in models                   # a LoadImage input is not a model


# ---- what it needs ---------------------------------------------------------------------------------------------------
def test_a_comfyui_with_every_file_and_node_is_ready():
    from npcgen.comfy import Comfy
    got = three_d.availability(Comfy())
    assert got["idol"] == [], got["idol"]


def test_a_missing_file_or_node_is_named():
    """A ComfyUI that has every file but Idol's model and every node but TripoSplatConditioning (a stand-in: no ComfyUI runs)."""
    spec = three_d.GENERATORS["idol"]

    class Stand:
        base = "http://stand-in.idol.test"

        def get_json(self, path, timeout=30):
            if path.startswith("/models/"):
                folder = path.split("/", 2)[2]
                return [name for kind, name in spec["files"] if kind == folder and name != three_d.IDOL_UNET]
            if path == "/object_info":
                return {name: {} for name in spec["nodes"] if name != "TripoSplatConditioning"}
            return {}

    three_d._FILES.clear()                            # the file list is cached for 30 s; don't let a passing test hide this one
    three_d._NODES.clear()                            # (and so is the node list)
    got = three_d.availability(Stand())["idol"]
    assert got == [f"diffusion_models/{three_d.IDOL_UNET}", "nodes/TripoSplatConditioning"], got


# ---- the plan ------------------------------------------------------------------------------------------------------------------------
IDOL = {"three_d_model": "idol"}


def _have(views=True, sprite=True):
    have = {}
    if sprite:
        have["sprite"] = {"file": "sprite.png", "created": "t"}
    if views:
        have["sheet"] = {"views": {v: {"file": f"sheet/{v}.png", "source_sprite_created": "t"} for v in VIEWS}}
    return {"assets": have}


def _kinds(steps):
    return [s["kind"] for s in steps]


def test_an_idol_model_needs_one_picture_and_no_four_views():
    steps = Jobs.plan(_have(views=False), {"model_3d": True}, IDOL)
    assert _kinds(steps) == ["model_3d"] and steps[-1]["label"] == "Idol model (shape and colour)"


def test_idol_from_the_model_sheet_asks_for_the_front_picture_first():
    steps = Jobs.plan(_have(views=False), {"model_3d": True}, {**IDOL, "three_d_idol_source": "turnaround"})
    assert _kinds(steps) == ["sheet", "model_3d"] and steps[0]["key"] == "front"


def test_idol_needs_a_sprite_even_though_it_only_reads_one_picture():
    assert _kinds(Jobs.plan(_have(views=False, sprite=False), {"model_3d": True}, IDOL)) == ["sprite", "model_3d"]


def test_painting_an_idol_model_needs_no_picture_it_did_not_already_need():
    # Idol carries colour, so the clean-up does not have to repaint it from the four views
    steps = Jobs.plan(_have(views=False), {"model_3d": True, "refine_3d": True}, IDOL)
    assert _kinds(steps) == ["model_3d", "refine_3d"]


# ---- the model step --------------------------------------------------------------------------------------------------
class FakeComfy:
    def __init__(self):
        self.uploads, self.graphs, self.fetched = [], [], []

    def upload_image(self, data, name, **kw):
        self.uploads.append((name, data))
        return f"{name} [temp]"

    def run_entry(self, graph, cancel=None, timeout=900, unload_models=False):
        self.graphs.append((graph, timeout, unload_models))
        return {"outputs": {"13": {"3d": [{"filename": "model.glb", "subfolder": "npcforge", "type": "output"}]},
                            "15": {"images": [{"filename": "preview.png", "subfolder": "npcforge", "type": "output"}]}}}

    def fetch_file(self, filename, subfolder="", image_type="temp", byte_range=None):
        self.fetched.append(filename)
        return {"model.glb": b"GLB BYTES", "preview.png": b"PREVIEW"}[filename]


@pytest.fixture()
def bench(tmp_path):
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "modern", "style": "render3d", "seed": 3, "appearance": {},
                      "profile": {"first_name": "Mira", "last_name": "Vale", "age": 30, "gender": "female", "occupation": "tester"}})
    # a real PNG, because the step composites the sprite on white before it uploads it
    buf = io.BytesIO()
    Image.new("RGBA", (64, 128), (200, 80, 40, 255)).save(buf, "PNG")
    sprite = buf.getvalue()
    front = io.BytesIO()
    Image.new("RGB", (128, 128), (240, 240, 240)).save(front, "PNG")
    lib.write_asset(npc["id"], "sprite.png", sprite)
    lib.write_asset(npc["id"], "sheet/front.png", front.getvalue())
    lib.update(npc["id"], lambda n: n["assets"].update(
        sprite={"file": "sprite.png", "created": "t"},
        sheet={"views": {"front": {"file": "sheet/front.png", "source_sprite_created": "t", "created": "c-front"}}}))
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), None, lib)
    comfy = FakeComfy()
    jobs.comfy = comfy

    def run(**options):
        job = types.SimpleNamespace(id="job1", npc_id=npc["id"], cancel=threading.Event(), cache={}, ref=None,
                                    options={"quality": "standard", "seed": 9, "three_d_model": "idol", **options})
        run.step = {"kind": "model_3d", "label": "model"}
        jobs._run_step(job, run.step)
        return lib.get(npc["id"])["assets"]
    yield lib, npc["id"], comfy, run
    jobs.close()


def test_the_step_sends_the_picture_runs_the_graph_and_keeps_the_model(bench):
    lib, npc_id, comfy, run = bench
    assets = run(three_d_idol_quality="draft")

    assert [name for name, _data in comfy.uploads] == [f"{npc_id}_idol_input.png"]
    graph, timeout, unload = comfy.graphs[0]
    # (the graph's own image name, so the test checks the wiring rather than the library's naming)
    assert graph == three_d.idol_graph(comfy.uploads[0][0] + " [temp]", npc_id, "job1", 9, quality="draft")
    assert timeout == 1800 and unload is True
    meta = assets["model_3d"]
    assert meta["engine_id"] == "idol" and meta["engine"] == three_d.GENERATORS["idol"]["label"]
    assert meta["textured"] is True
    assert meta["quality"] == "draft" and meta["quality_label"] == "Draft"
    assert meta["source_picture"] == "sprite"
    assert lib.read_asset(npc_id, "model_3d.glb") == b"GLB BYTES"


def test_from_the_model_sheet_it_sends_the_front_picture_and_says_so(bench):
    lib, npc_id, comfy, run = bench
    assets = run(three_d_idol_source="turnaround")
    assert assets["model_3d"]["source_picture"] == "turnaround"


def test_the_graph_uses_the_seed_the_job_was_given(bench):
    lib, npc_id, comfy, run = bench
    run()
    assert comfy.graphs[0][0]["10"]["inputs"]["seed"] == 9