"""The picture engines (npcgen/engines.py): which model draws or edits a picture, and the careful way the big ones run.

Nothing here needs a GPU. A stand-in for ComfyUI answers the calls the guarded runner makes (/system_stats, /queue, /history,
/models, /free, /interrupt) and records them, so the memory rules can be checked step by step: when models are unloaded, when a
picture is refused, and when it falls back to the built-in engine."""
import copy
import io
import itertools
import threading
import types

import pytest
from PIL import Image

from npcgen import config, engines, gpu, service
from npcgen import jobs as jobsmod
from npcgen.comfy import (DEFAULT_MODELS, Cancelled, MING_STEPS, SENSENOVA_LORA, SENSENOVA_PASSES, SENSENOVA_STEPS,
                          edit_graph, ming_edit, ming_t2i, sensenova_edit, sensenova_t2i, t2i_graph)
from npcgen.jobs import DEFAULT_OPTIONS, Jobs
from npcgen.library import Library

GB = 1024 * 2 ** 20                                   # ComfyUI reports bytes


def png(size=(64, 64), colour=(90, 120, 150)):
    out = io.BytesIO()
    picture = Image.new("RGB", size, colour)
    picture.paste((200, 60, 40), (0, 0, max(1, size[0] // 2), max(1, size[1] // 2)))     # not one flat colour (see _blank)
    picture.save(out, "PNG")
    return out.getvalue()


# MOSS-Image's own files: what its text-to-image and edit graphs load
MOSS_FILES = sorted(set(engines.required_files(engines.t2i_graph(DEFAULT_MODELS, "", "", 64, 64, 0)))
                    | set(engines.required_files(engines.edit_graph(DEFAULT_MODELS, ["ref.png"], "", 0))))


class FakeComfy:
    """ComfyUI with a 32 GB card and plenty of RAM unless told otherwise (all in GB). `ram_during` and `vram_during` are the free
    RAM and VRAM it reports while a picture runs, which takes `polls` reads of its history (2 s each); `ram_total` is the PC's
    RAM, unknown by default; `files` is what its model folders hold (everything by default)."""
    models = DEFAULT_MODELS
    _ids = itertools.count()

    def __init__(self, ram_free=50, vram_free=31, ram_during=None, files=None, finish=True, card=32, ram_total=None,
                 vram_during=6, polls=1):
        self.base = f"fake://{next(self._ids)}"          # (not id(self): a new one may get a collected one's id, and its engine)
        self.ram_free, self.vram_free, self.ram_during, self.files, self.finish = ram_free, vram_free, ram_during, files, finish
        self.card, self.ram_total, self.vram_during, self.polls, self.waited = card, ram_total, vram_during, polls, 0
        self.events, self.graphs, self.running = [], [], None

    # what the guarded runner uses
    def get_json(self, path, timeout=30):
        if path == "/system_stats":
            ram = self.ram_during if (self.running and self.ram_during is not None) else self.ram_free
            vram_free = self.vram_during if self.running else self.vram_free
            system = {"ram_free": int(ram * GB), **({"ram_total": self.ram_total * GB} if self.ram_total else {})}
            return {"system": system, "devices": [{"vram_total": self.card * GB, "vram_free": int(vram_free * GB)}]}
        if path == "/queue":
            return {"queue_running": [], "queue_pending": []}
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            self.waited += 1
            if not self.finish or self.waited < self.polls:
                return {}
            self.running = None
            return {pid: {"status": {"completed": True, "status_str": "success"},
                          "outputs": {"9": {"images": [{"filename": "out.png", "subfolder": "", "type": "temp"}]}}}}
        if path.startswith("/models/"):
            folder = path.split("/")[2]
            if self.files is None:
                return [name for spec in (*engines.IMAGE_ENGINES.values(), *engines.EDIT_ENGINES.values()) if "build" in spec
                        for f, name in engines.engine_files(spec) if f == folder] + [n for f, n in MOSS_FILES if f == folder]
            return self.files.get(folder, [])
        raise AssertionError(path)

    def submit(self, graph):
        self.events.append("submit")
        self.graphs.append(graph)
        self.running, self.waited = f"p{len(self.graphs)}", 0
        return self.running

    def fetch_image(self, filename, subfolder="", image_type="temp"):
        return png()

    def free_memory(self):
        self.events.append("free")

    def interrupt(self):
        self.events.append("interrupt")

    # the built-in path
    def run(self, graph, cancel=None):
        self.events.append("moss")
        self.graphs.append(graph)
        return png()


@pytest.fixture(autouse=True)
def fresh_engines(monkeypatch):
    """A fake clock that sleeping moves forward, and no memory of what earlier tests loaded."""
    now = [0.0]
    monkeypatch.setattr(engines, "_clock", lambda: now[0])
    monkeypatch.setattr(engines, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    engines._LOADED.clear()
    engines._FILES.clear()
    yield
    engines._LOADED.clear()
    engines._FILES.clear()


def draw(comfy, engine="zimage", size=(1024, 1024), cancel=None):
    return engines.image(comfy, engine, "a pirate captain", "blurry", size[0], size[1], 7, 30, 5.0, cancel)


def edit(comfy, engine="qwen2511", refs=("a.png",), size=(768, 1152), cancel=None, **kw):
    # the built-in engine (MOSS-Image) uses its own cfg; the big ones ignore it. The value passed here is the app's edit_cfg.
    return engines.edit(comfy, engine, list(refs), "make her wave", 7, 30, 4.0, size=size, negative="blurry", cancel=cancel, **kw)


# ---- MOSS-Image: the built-in engine, with its own sampling -------------------------------------------------------------------
def test_moss_builds_the_graphs_the_workflow_templates_specify():
    """The built-in engine ignores the caller's steps and cfg and uses MOSS-Image's own (2.5, and 4.0 for the edit LoRA)."""
    comfy = FakeComfy()
    png_bytes, meta = draw(comfy, "moss", (768, 768))
    assert meta == {"engine": "MOSS-Image (built in)"} and comfy.events == ["moss"]      # its name goes with the picture (licences)
    assert comfy.graphs[-1] == t2i_graph(DEFAULT_MODELS, "a pirate captain", "blurry", 768, 768, 7)
    assert engines.edit(comfy, "moss", "p.png", "smile", 3, 30, 4.0, megapixels=0.6, negative="n")[1] == {"engine": "MOSS-Image Edit (built in)"}
    assert comfy.graphs[-1] == edit_graph(DEFAULT_MODELS, "p.png", "smile", 3, megapixels=0.6, negative="n")
    engines.edit(comfy, "moss", ["a.png", "b.png"], "walk", 3, 30, 4.0, size=(576, 864), negative="n")
    assert comfy.graphs[-1] == edit_graph(DEFAULT_MODELS, ["a.png", "b.png"], "walk", 3, size=(576, 864), negative="n")


@pytest.mark.parametrize("engine", [None, "", "no-such-model"])
def test_an_unknown_or_missing_engine_is_the_built_in_one(engine):
    comfy = FakeComfy()
    assert draw(comfy, engine)[1] == {"engine": "MOSS-Image (built in)"} and comfy.events == ["moss"]


# ---- SenseNova U1.6 and Ming Image 0.2 Design -----------------------------------------------------------------------------------
def test_sensenova_draws_in_its_self_correction_loop():
    """The template's loop: up to five passes of eight steps, each one handed the picture before it, and the loop ends as soon
    as the model asks for no new picture. The first pass has no picture yet, so the switch hands the conditioning node none."""
    graph = sensenova_t2i("a knight", 832, 1216, 9)
    _links_resolve(graph)
    assert graph["1"]["class_type"] == "CheckpointLoaderSimple" and graph["2"]["inputs"]["lora_name"] == SENSENOVA_LORA
    loop = graph["11"]["inputs"]
    assert loop["mode"] == "simple" and loop["mode.num_iterations"] == SENSENOVA_PASSES
    assert graph["19"]["inputs"]["termination0"] == ["16", 1]                 # ... the model's own "no more changes"
    assert graph["16"]["inputs"]["task"] == "self-correction"
    assert graph["15"]["inputs"] == {"on_false": ["14", 0], "switch": ["11", 1]}
    sampler = graph["17"]["inputs"]
    assert (sampler["steps"], sampler["cfg"], sampler["seed"]) == (SENSENOVA_STEPS, 1.0, 9)
    assert graph["43"]["inputs"]["images"] == ["42", 1]                       # the picture comes from the interleave decode
    assert graph["42"]["inputs"]["samples"] == ["41", 0]


def test_sensenova_edit_reads_its_reference_through_hidream_o1():
    graph = sensenova_edit(["a.png", "b.png"], "make her wave", "blurry", 4, size=(576, 864))
    _links_resolve(graph)
    reference = graph["6"]
    assert reference["class_type"] == "HiDreamO1ReferenceImages"
    assert reference["inputs"]["positive"] == ["3", 0] and reference["inputs"]["negative"] == ["4", 0]
    # the API's flat dotted keys: a nested "images" dict is dropped by ComfyUI and the picture is drawn from the prompt alone
    assert list(reference["inputs"]) == ["positive", "negative", "images.image_1", "images.image_2"]
    assert "images" not in reference["inputs"]
    assert graph["7"]["inputs"]["width"] == 576 and graph["7"]["inputs"]["height"] == 864
    assert graph["16"]["inputs"]["conditioning"] == ["12", 0]                 # the loop starts from the referenced prompt
    assert graph["16"]["inputs"]["negative"] == ["13", 0]


def test_ming_draws_with_its_own_sampler_and_no_negative_branch():
    """Ming's template has no negative branch at all (BasicGuider takes the positive only) and draws with the LCM sampler."""
    graph = ming_t2i("a knight", 832, 1216, 9)
    _links_resolve(graph)
    assert graph["4"]["inputs"]["max_shift"] == 1.15 and graph["4"]["inputs"]["base_shift"] == 0.5
    assert graph["5"]["inputs"]["attention"] == "comfy kitchen attention"
    assert graph["12"]["class_type"] == "SamplerLCM"
    assert graph["10"]["inputs"]["steps"] == MING_STEPS
    assert graph["8"]["inputs"]["noise_seed"] == 9
    assert graph["11"]["inputs"]["conditioning"] == ["6", 0]
    assert not [n for n in graph.values() if n["class_type"] == "CLIPTextEncode" and not n["inputs"]["text"]]
    assert graph["15"]["inputs"]["images"] == ["14", 0]


def test_ming_edit_scales_every_reference_to_the_canvas_it_draws_on():
    """TextEncodeMingImageEdit resizes every reference after the first onto the first one's canvas and the latent has to match
    it, so each reference is scaled to the canvas the latent uses. The encoder's inputs are the API's flat dotted keys."""
    graph = ming_edit(["a.png", "b.png"], "make her wave", "blurry", 4, size=(576, 864))
    _links_resolve(graph)
    encoder = graph["6"]
    assert encoder["class_type"] == "TextEncodeMingImageEdit"
    assert "images" not in encoder["inputs"]
    assert [encoder["inputs"][f"images.image_{j}"] for j in (1, 2)] == [["21", 0], ["23", 0]]
    for scale_id in ("21", "23"):
        assert graph[scale_id]["inputs"]["width"] == 576 and graph[scale_id]["inputs"]["height"] == 864
    assert graph["7"]["inputs"]["width"] == 576


@pytest.mark.parametrize("kind", ["image", "edit"])
def test_the_two_new_engines_are_offered_and_an_unknown_one_still_falls_back(kind):
    table = engines.IMAGE_ENGINES if kind == "image" else engines.EDIT_ENGINES
    offered = [row["id"] for row in engines.choices()[kind]]
    assert offered[-2:] == ["sensenova", "ming"]
    assert engines.clean("sensenova", kind) == "sensenova" and engines.clean("ming", kind) == "ming"
    comfy = FakeComfy()
    if kind == "image":
        _, meta = draw(comfy, "ming", (768, 768))
        assert meta == {"engine": "Ming Image 0.2 Design"} and comfy.events[-1] == "submit"
        assert comfy.graphs[-1] == table["ming"]["build"]("a pirate captain", 768, 768, 7, table["ming"]["steps"])
    else:
        _, meta = edit(comfy, "sensenova")
        assert meta == {"engine": "SenseNova U1.6 Edit"} and comfy.events[-1] == "submit"
    assert "moss" not in comfy.events and "interrupt" not in comfy.events


def test_options_take_only_known_engines_of_the_right_kind_and_refuse_the_rest():
    """A misspelt engine used to become the built-in engine without a word: a typo should not silently change what drew a picture."""
    clean = lambda raw: service.clean_options(raw, config.DEFAULTS)
    assert clean({})["image_model"] == "qwen2512" and clean({})["edit_model"] == "qwen2511"        # (since 2026-10-13; the built-in engine was the default before then)
    assert clean({"image_model": None, "edit_model": ""})["image_model"] == "qwen2512"             # naming none is naming the default
    assert clean({"image_model": "zimage", "edit_model": "qwen2511"}) == {**clean({}), "image_model": "zimage", "edit_model": "qwen2511"}
    for raw, said in (({"image_model": "qwen2511"}, "an edit engine, not an image engine"),
                      ({"edit_model": "zimage"}, "an image engine, not an edit engine"),
                      ({"image_model": "qwen25122"}, "unknown image engine 'qwen25122'"),
                      ({"edit_model": "qwen2511 "}, "unknown edit engine 'qwen2511 '"),
                      ({"image_model": ["zimage"]}, "unknown image engine")):
        with pytest.raises(ValueError, match=said):
            clean(raw)
    with pytest.raises(ValueError, match="image_model takes one of: moss, zimage, qwen21, qwen2512"):
        clean({"image_model": "nope"})


def test_config_json_sets_the_engines_a_request_without_them_gets():
    """A PC that has not the Qwen files, or wants the lighter built-in engine back, names its engines once, in config.json's "options"."""
    cfg = {**config.DEFAULTS, "options": {"image_model": "moss", "edit_model": "moss", "engine_fallback": True, "bogus": 1}}
    assert service.default_options(cfg)["image_model"] == "moss" and "bogus" not in service.default_options(cfg)
    got = service.clean_options({}, cfg)
    assert (got["image_model"], got["edit_model"], got["engine_fallback"]) == ("moss", "moss", True)
    chosen = service.clean_options({"image_model": "qwen2512", "engine_fallback": False}, cfg)       # a request still chooses
    assert chosen["image_model"] == "qwen2512" and chosen["edit_model"] == "moss" and chosen["engine_fallback"] is False
    built_in = service.clean_options({}, config.DEFAULTS)
    assert (built_in["image_model"], built_in["edit_model"], built_in["engine_fallback"]) == ("qwen2512", "qwen2511", False)   # Apache-2.0 pair, no quiet fallback
    with pytest.raises(ValueError, match="engine_fallback must be true or false"):
        service.clean_options({"engine_fallback": "no"}, config.DEFAULTS)
    with pytest.raises(ValueError, match="unknown image engine"):                                    # a wrong config.json says so too
        service.clean_options({}, {**config.DEFAULTS, "options": {"image_model": "typo"}})


def test_mage_flow_named_before_1_2_is_taken_as_the_built_in_moss_image():
    """The 1.1 docs told a smaller card to name Mage-Flow in config.json; after the update it must not fail every picture."""
    old = {**config.DEFAULTS, "options": {"image_model": "mage", "edit_model": "mage", "engine_fallback": True}}
    got = service.clean_options({}, old)
    assert (got["image_model"], got["edit_model"], got["engine_fallback"]) == ("moss", "moss", True)
    assert service.clean_options({"image_model": "mage"}, config.DEFAULTS)["image_model"] == "moss"   # a script that names it too
    with pytest.raises(ValueError, match="an image engine, not an edit engine"):
        service.clean_options({"edit_model": "zimage"}, old)


def test_the_default_engines_are_the_apache_licensed_qwen_pair_and_the_fallback_is_off():
    """2026-10-13, the owner's decision: Qwen-Image 2512 draws and Qwen-Image-Edit 2511 edits unless told otherwise, and a picture they cannot draw fails instead of
    the built-in engine drawing it. The licence list agrees: both defaults are rated commercial-use."""
    from npcgen import jobs, licences
    assert (jobs.DEFAULT_OPTIONS["image_model"], jobs.DEFAULT_OPTIONS["edit_model"], jobs.DEFAULT_OPTIONS["engine_fallback"]) == ("qwen2512", "qwen2511", False)
    assert jobs.DEFAULT_OPTIONS["image_model"] in engines.IMAGE_ENGINES and jobs.DEFAULT_OPTIONS["edit_model"] in engines.EDIT_ENGINES
    for kind, key in (("image", "image_model"), ("edit", "edit_model")):
        assert licences.selector_status(f"{kind}:{jobs.DEFAULT_OPTIONS[key]}") == "yes", (kind, jobs.DEFAULT_OPTIONS[key])


def test_the_command_line_names_an_engine_only_when_asked_and_the_fallback_is_a_switch_either_way():
    """Not naming one leaves it to config.json's "options" and then the built-in defaults (a command line that always said the built-in engine could not be moved off it)."""
    from npcgen import cli, roll
    parse = lambda *more: cli.build_parser(roll.load_data()).parse_args(["generate", *more])
    plain = parse("--portrait")
    assert (plain.image_model, plain.edit_model, plain.engine_fallback) == (None, None, None)
    named = parse("--portrait", "--image-model", "moss", "--edit-model", "moss", "--engine-fallback")
    assert (named.image_model, named.edit_model, named.engine_fallback) == ("moss", "moss", True)
    assert parse("--portrait", "--no-engine-fallback").engine_fallback is False
    for given, want in ((plain, ("qwen2512", "qwen2511", False)), (named, ("moss", "moss", True)), (parse("--no-engine-fallback"), ("qwen2512", "qwen2511", False))):
        got = service.clean_options({"image_model": given.image_model, "edit_model": given.edit_model,
                                     **({"engine_fallback": given.engine_fallback} if given.engine_fallback is not None else {})}, config.DEFAULTS)
        assert (got["image_model"], got["edit_model"], got["engine_fallback"]) == want


def test_strict_mode_fails_a_picture_instead_of_letting_the_built_in_engine_draw_it():
    with engines.strict():
        comfy = FakeComfy(ram_free=10)                                       # far too little RAM for a Qwen picture
        with pytest.raises(engines.EngineError, match=r"Qwen-Image 2512 \+ Lightning could not draw it: not enough free memory") as refused:
            draw(comfy, "qwen2512")
        assert refused.value.transient and "moss" not in comfy.events       # nothing was drawn by the built-in engine
        comfy = FakeComfy(ram_free=10)
        with pytest.raises(engines.EngineError, match="Qwen-Image-Edit 2511"):
            edit(comfy)
        assert "moss" not in comfy.events
        with pytest.raises(engines.EngineError, match="ComfyUI is missing") as missing:
            draw(FakeComfy(files={}), "zimage")
        assert not missing.value.transient                                    # files that are not there will not come back
        assert "engine_note" not in draw(FakeComfy(), "moss")[1]            # choosing the built-in engine is not a fallback
    comfy = FakeComfy(ram_free=10)                                            # off again: the same call falls back, as it always did
    _, meta = draw(comfy, "qwen2512")
    assert "not enough free memory" in meta["engine_note"] and comfy.events[-1] == "moss"
    assert meta["engine"] == "MOSS-Image (built in)"                          # the picture says which engine really drew it


def test_strict_mode_belongs_to_the_thread_that_asked_for_it():
    seen = []
    with engines.strict():
        worker = threading.Thread(target=lambda: seen.append(getattr(engines._STRICT, "on", False)))
        worker.start()
        worker.join()
        assert engines._STRICT.on is True
    assert seen == [False] and engines._STRICT.on is False


def test_a_gpu_that_was_busy_at_submit_is_a_transient_failure():
    class Busy(FakeComfy):
        def submit(self, graph):
            raise gpu.GpuBusy("ComfyUI still holds 4.6 GB of GPU memory")
    with engines.strict():
        with pytest.raises(engines.EngineError, match="still holds 4.6 GB") as busy:
            draw(Busy(), "qwen2512")
    assert busy.value.transient


def test_waits_inside_a_big_picture_tell_the_job_they_are_alive():
    class Flag(threading.Event):
        beats = 0

        def beat(self, note=None):
            Flag.beats += 1
    draw(FakeComfy(), "zimage", cancel=Flag())
    assert Flag.beats >= 1


# ---- the graphs -----------------------------------------------------------------------------------------------------------------
def _links_resolve(graph):
    for node in graph.values():
        for value in node["inputs"].values():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                assert value[0] in graph, (node["class_type"], value)


@pytest.mark.parametrize("engine_id", [k for k, v in engines.IMAGE_ENGINES.items() if "build" in v])
def test_each_image_engine_builds_a_complete_graph(engine_id):
    spec = engines.IMAGE_ENGINES[engine_id]
    graph = spec["build"]("a knight", 832, 1216, 9, spec["steps"])
    _links_resolve(graph)
    sampler = next((n for n in graph.values() if n["class_type"] == "KSampler"), None)
    if sampler is not None:
        inputs = sampler["inputs"]
        assert inputs["cfg"] == 1.0 and inputs["steps"] == spec["steps"] and inputs["seed"] == 9
    else:                                                                    # Ming draws with a custom sampler and a noise node
        noise = next(n for n in graph.values() if n["class_type"] == "RandomNoise")["inputs"]
        schedule = next(n for n in graph.values() if n["class_type"] == "BasicScheduler")["inputs"]
        assert noise["noise_seed"] == 9 and schedule["steps"] == spec["steps"]
    latent = next(n for n in graph.values() if "Latent" in n["class_type"])["inputs"]
    assert (latent["width"], latent["height"]) == (832, 1216)
    assert engines.engine_files(spec) and all(folder in ("diffusion_models", "text_encoders", "vae", "loras", "checkpoints")
                                              for folder, _ in engines.engine_files(spec))


@pytest.mark.parametrize("engine_id", [k for k, v in engines.EDIT_ENGINES.items() if "build" in v])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_each_edit_engine_wires_one_to_three_references(engine_id, count):
    """Animation frames send the drawn pose, the front sprite and the side view together: every reference must reach the
    text encoder (both of them, for Qwen-Image-Edit 2511's positive and negative)."""
    spec = engines.EDIT_ENGINES[engine_id]
    refs = [f"ref{j}.png" for j in range(count)]
    graph = spec["build"](refs, "walk", "blurry", 4, spec["steps"], size=(576, 864))
    _links_resolve(graph)
    loads = {n["inputs"]["image"] for n in graph.values() if n["class_type"] == "LoadImage"}
    assert loads == set(refs)
    encoders = [n["inputs"] for n in graph.values()
                if n["class_type"].startswith("TextEncode") or n["class_type"] == "HiDreamO1ReferenceImages"]
    assert encoders, engine_id
    for enc in encoders:
        images = enc.get("images")
        wired = len(images) if isinstance(images, dict) else len([k for k in enc if k.startswith("image")])
        assert wired == count, (engine_id, enc)
    latent = next(n for n in graph.values() if "Latent" in n["class_type"] and "Method" not in n["class_type"])["inputs"]
    assert (latent["width"], latent["height"]) == (576, 864)


@pytest.mark.parametrize("engine_id", [k for k, v in engines.EDIT_ENGINES.items() if "build" in v])
def test_an_edit_with_no_size_takes_the_first_references_shape(engine_id):
    spec = engines.EDIT_ENGINES[engine_id]
    graph = spec["build"](["p.png"], "smile", "", 4, spec["steps"], size=None, megapixels=0.6)
    _links_resolve(graph)
    latent = next(n for n in graph.values() if "Latent" in n["class_type"] and "Method" not in n["class_type"])["inputs"]
    assert latent["width"][0] == latent["height"][0] and graph[latent["width"][0]]["class_type"] == "GetImageSize"


def test_a_black_picture_is_not_kept_and_the_engine_is_unloaded():
    """Measured: on a card short of memory the Qwen engines finished without an error and returned a black picture."""
    comfy = FakeComfy()
    comfy.fetch_image = lambda *a, **kw: _black()
    with pytest.raises(engines.EngineError, match="came out black") as raised:
        engines._run_big(comfy, engines.IMAGE_ENGINES["zimage"], {"9": {}}, None)
    assert raised.value.transient and raised.value.code == "low_memory"
    assert comfy.events[-1] == "free" and engines._LOADED.get(engines._endpoint(comfy)) is None
    assert not engines._blank(png()) and not engines._blank(b"not a picture")


def _black(size=(64, 64)):
    out = io.BytesIO()
    Image.new("RGB", size, (1, 0, 2)).save(out, "PNG")
    return out.getvalue()


def test_sizes_are_capped_for_the_big_engines_and_scaled_back():
    assert engines._capped((1024, 1024)) == (1024, 1024)
    w, h = engines._capped((1536, 1536))
    assert w * h <= engines.MAX_BIG_MEGAPIXELS * 1e6 and w % 16 == 0 and w == h
    comfy = FakeComfy()
    out, _ = draw(comfy, "zimage", (1536, 1536))
    latent = comfy.graphs[-1]["7"]["inputs"]
    assert (latent["width"], latent["height"]) == (w, h)
    assert Image.open(io.BytesIO(out)).size == (1536, 1536)                 # downstream still gets the size it asked for
    w, h = engines.scaled_size((1024, 1536), 0.6)                           # an expression at draft quality keeps the shape
    assert w % 16 == 0 and h % 16 == 0 and abs(w * h - 0.6e6) < 0.05e6 and abs(h / w - 1.5) < 0.05


# ---- memory: the careful way -------------------------------------------------------------------------------------------------------
def test_a_big_picture_starts_from_an_empty_gpu_and_records_its_engine():
    comfy = FakeComfy()
    _, meta = draw(comfy, "zimage")
    assert meta == {"engine": "Z-Image Turbo"}
    assert comfy.events == ["free", "submit"] and engines.loaded(comfy) == "zimage"


def test_the_same_big_engine_stays_loaded_while_there_is_ram_to_spare():
    comfy = FakeComfy()
    for _ in range(3):
        edit(comfy)
    assert comfy.events == ["free", "submit", "submit", "submit"]


def test_the_same_big_engine_is_unloaded_when_ram_runs_low_between_pictures():
    comfy = FakeComfy()
    edit(comfy)
    comfy.ram_free = engines.KEEP_LOADED_FREE_RAM_MB // 1024 - 1
    edit(comfy)                                    # unloaded, then started again: a 32 GB card needs about 12 GB of RAM beside it
    assert comfy.events == ["free", "submit", "free", "submit"]
    comfy.ram_free = 11                                                       # below what any card it finished on needed
    _, meta = edit(comfy)
    assert comfy.events[-2:] == ["free", "moss"] and "not enough free memory" in meta["engine_note"]
    assert comfy.graphs[-1]["2"]["class_type"] == "CLIPLoader"               # the built-in engine drew it instead


def test_switching_between_big_engines_or_back_to_the_built_in_engine_unloads_first():
    comfy = FakeComfy()
    draw(comfy, "qwen21")
    edit(comfy, "qwen21_edit")                                              # the same weights: no unload
    edit(comfy, "qwen2511")                                                 # other weights: unload
    draw(comfy, "moss")                                                    # the built-in engine needs the room too
    assert comfy.events == ["free", "submit", "submit", "free", "submit", "free", "moss"]
    assert engines.loaded(comfy) is None


def test_release_unloads_a_big_engine_and_is_harmless_otherwise():
    comfy = FakeComfy()
    engines.release(comfy)
    assert comfy.events == []
    edit(comfy)
    engines.release(comfy)
    assert comfy.events[-1] == "free" and engines.loaded(comfy) is None


def test_running_short_of_ram_mid_picture_stops_it_and_the_built_in_engine_draws_it():
    comfy = FakeComfy(ram_during=4, finish=False)
    _, meta = edit(comfy)
    assert "short of memory" in meta["engine_note"] and "Qwen-Image-Edit 2511" in meta["engine_note"]
    assert comfy.events == ["free", "submit", "interrupt", "free", "moss"] and engines.loaded(comfy) is None


def test_a_stalled_picture_is_stopped():
    comfy = FakeComfy(finish=False)
    _, meta = draw(comfy, "qwen2512")
    assert "took more than" in meta["engine_note"] and comfy.events[-1] == "moss"


@pytest.mark.parametrize("ram_gb, guard", [(16, (3072, 6144)), (32, (3932, 7864)), (64, (7864, 15728)), (128, (8000, 16000)),
                                           (None, (8000, 16000))])
def test_the_ram_guard_scales_with_the_pcs_ram(ram_gb, guard):
    """A fixed 8 GB stopped Z-Image Turbo every time on the 32 GB laptop (2026-12-06): a picture is stopped below 12% of the
    PC's RAM, between 3 and 8 GB, and a big engine stays loaded above twice that (the owner's choice 4a, 2026-12-07)."""
    assert engines.ram_guard(ram_gb and ram_gb * 1024) == guard


def test_a_picture_on_a_32_gb_pc_runs_down_to_that_pcs_own_guard_and_the_stop_says_both_figures():
    comfy = FakeComfy(ram_total=32, ram_free=20, ram_during=5)             # 5 GB free: below the old 8 GB, above 3.8 GB
    _, meta = edit(comfy)
    assert "engine_note" not in meta and comfy.events == ["free", "submit"]
    comfy = FakeComfy(ram_total=32, ram_free=20, ram_during=3, finish=False)
    _, meta = edit(comfy)
    assert "short of memory (3.0 GB of RAM free, below the 3.8 GB it keeps free)" in meta["engine_note"]


def test_sensenova_on_a_16_gb_card_starts_with_the_ram_beside_it_and_runs_on_with_the_card_full():
    """SenseNova asked for 19 GB of free VRAM, so Forge refused it on any card below about 20 GB; it ran on 8, 12 and 16 GB
    cards at about a minute a picture, with the PC's RAM beside the card (2026-12-07). The owner's rule: a slow engine stays a
    choice. On a card size it was measured on, a full card is ComfyUI streaming from RAM, not a crawl."""
    comfy = FakeComfy(card=16, ram_total=32, ram_free=12, vram_free=15, vram_during=0.1, polls=40)   # full for 80 s
    _, meta = edit(comfy, "sensenova")
    assert meta == {"engine": "SenseNova U1.6 Edit"} and comfy.events == ["free", "submit"]
    comfy = FakeComfy(card=8, ram_total=32, ram_free=20, vram_free=7)       # an 8 GB card: more RAM beside it
    assert edit(comfy, "sensenova")[1] == {"engine": "SenseNova U1.6 Edit"}
    with engines.strict():                                                    # too little RAM: refused, saying how much
        with pytest.raises(engines.EngineError, match=r"not enough free memory \(8 GB RAM and 15 GB VRAM free; about 10 GB RAM "
                                                      r"and 14 GB VRAM needed\)"):
            edit(FakeComfy(card=16, ram_total=32, ram_free=8, vram_free=15), "sensenova")


def test_the_crawl_check_still_stops_an_engine_on_a_card_size_it_was_not_measured_on():
    comfy = FakeComfy(card=24, vram_free=23, vram_during=0.1, polls=40)    # SenseNova was not run on 24 GB
    _, meta = edit(comfy, "sensenova")
    assert "stayed full and the picture crawled" in meta["engine_note"]
    comfy = FakeComfy(vram_during=0.1, polls=40)                             # nor Qwen-Image 2.1 on anything
    _, meta = draw(comfy, "qwen21")
    assert "stayed full and the picture crawled" in meta["engine_note"]


def test_a_picture_may_take_twice_the_longest_measured_on_that_card():
    """Qwen-Image-Edit's first picture on a 12 GB card took 616 s, read from disk while RAM was short: there the limit is
    1232 s, not the usual 420 s."""
    comfy = FakeComfy(card=12, ram_total=64, ram_free=30, vram_free=11, polls=300)        # 600 s
    assert edit(comfy)[1] == {"engine": "Qwen-Image-Edit 2511 + Lightning"}
    comfy = FakeComfy(polls=300)                                                          # the same 600 s on the full card
    assert "took more than 420 s" in edit(comfy)[1]["engine_note"]


def _only_moss():
    files = {"diffusion_models": [], "text_encoders": [], "vae": [], "loras": []}
    for folder, name in MOSS_FILES:
        files.setdefault(folder, []).append(name)
    return files


def test_missing_files_fall_back_before_anything_is_unloaded():
    comfy = FakeComfy(files=_only_moss())
    _, meta = draw(comfy, "zimage")
    assert "ComfyUI is missing diffusion_models/z_image_turbo_bf16.safetensors" in meta["engine_note"]
    assert comfy.events == ["moss"]
    assert engines.availability(comfy)["zimage"] and set(engines.availability(comfy)) == {
        k for t in (engines.IMAGE_ENGINES, engines.EDIT_ENGINES) for k, v in t.items() if "build" in v}


def test_a_fallback_without_its_own_files_is_not_sent_and_both_reasons_are_said():
    """The laptop test (2026-12-04): Qwen's files were missing, MOSS-Image's graph went to ComfyUI anyway and was refused for
    its own weights, and the first reason was lost."""
    comfy = FakeComfy(files={"diffusion_models": [], "text_encoders": [], "vae": [], "loras": []})
    with pytest.raises(engines.EngineError) as caught:
        draw(comfy, "zimage")
    message = str(caught.value)
    assert message.startswith("Z-Image Turbo could not draw it: ComfyUI is missing diffusion_models/z_image_turbo_bf16.safetensors")
    assert "MOSS-Image could not draw it in its place either: ComfyUI is missing" in message
    assert DEFAULT_MODELS["unet"] in message and caught.value.code == "no_model"
    assert comfy.events == []                                               # nothing was sent, nothing unloaded
    with pytest.raises(engines.EngineError, match="MOSS-Image could not draw it in its place either"):
        edit(comfy)
    assert comfy.events == []


def test_a_small_card_is_told_no_picture_model_is_measured_for_it(monkeypatch):
    monkeypatch.setattr(engines.hardware, "_cache", {"card": {"total_mb": 6144, "device": "cuda:0 NVIDIA GeForce RTX 3050 6GB Laptop GPU"}})
    comfy = FakeComfy(files={"diffusion_models": [], "text_encoders": [], "vae": [], "loras": []})
    with engines.strict():
        with pytest.raises(engines.EngineError) as caught:
            draw(comfy, "qwen2512")
    assert "No picture model is measured on 6 GB cards yet" in str(caught.value) and caught.value.code == "no_model"
    monkeypatch.setattr(engines.hardware, "_cache", {"card": {"total_mb": 8123, "device": "cuda:0 NVIDIA GeForce RTX 5070 Laptop GPU"}})
    with engines.strict():
        with pytest.raises(engines.EngineError) as caught:
            draw(comfy, "qwen2512")
    assert "measured" not in str(caught.value)                                 # 8 GB has a tier since 1.3.2: MOSS-Image
    monkeypatch.setattr(engines.hardware, "_cache", {"card": {"total_mb": 32 * 1024, "device": "cuda:0 AMD Radeon AI PRO R9700"}})
    with engines.strict():
        with pytest.raises(engines.EngineError) as caught:
            draw(comfy, "qwen2512")
    assert "measured" not in str(caught.value)


def test_too_many_references_fall_back_rather_than_dropping_one():
    comfy = FakeComfy()
    _, meta = edit(comfy, refs=("a", "b", "c", "d"))
    assert "at most 3" in meta["engine_note"] and comfy.events == ["moss"]


def test_cancelling_stops_the_picture_and_is_not_a_fallback():
    comfy, cancel = FakeComfy(finish=False), threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        draw(comfy, "zimage", cancel=cancel)
    assert "submit" not in comfy.events


# ---- the job steps use the chosen engines --------------------------------------------------------------------------------------------
@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A library character and stub engines that record which engine each step asked for."""
    jobsmod.PORTRAIT_ENGINES.clear()
    lib = Library(tmp_path / "library")
    npc = lib.create({"setting": "pirates", "style": "render3d", "seed": 11, "freeform": False,
                      "profile": {"first_name": "Mara", "last_name": "Test", "age": 30, "gender": "female", "occupation": "ship's cook"},
                      "appearance": {"outfit": "a tricorn hat"}})
    asked, fail = [], set()

    def fake_image(comfy, engine_id, *a, **kw):
        asked.append(("image", engine_id))
        return png((1024, 1024)), ({"engine_note": "Z-Image Turbo could not draw it: test"} if engine_id in fail else {"engine": engine_id})

    def fake_edit(comfy, engine_id, refs, *a, **kw):
        asked.append(("edit", engine_id, len(refs) if isinstance(refs, list) else 1))
        return png((1024, 1024)), {"engine": engine_id}
    monkeypatch.setattr(engines, "image", fake_image)
    monkeypatch.setattr(engines, "edit", fake_edit)
    comfy = types.SimpleNamespace(models=DEFAULT_MODELS, upload_image=lambda data, name: f"npc_generator/{name} [temp]")
    jobs = Jobs(copy.deepcopy(config.DEFAULTS), comfy, lib)

    def run(kind, key=None, **options):
        job = types.SimpleNamespace(npc_id=npc["id"], cancel=threading.Event(), cache={}, ref=None,
                                    options={**DEFAULT_OPTIONS, **options})
        step = {"kind": kind, "key": key, "label": kind}
        jobs._run_step(job, step)
        return step, lib.get(npc["id"])["assets"]
    yield run, asked, fail
    jobsmod.PORTRAIT_ENGINES.clear()


def test_portrait_sprite_and_expression_use_the_chosen_engines(world):
    run, asked, _ = world
    _, assets = run("portrait", image_model="zimage", edit_model="qwen2511")
    assert asked[-1] == ("image", "zimage") and assets["portrait"]["engine"] == "zimage"
    _, assets = run("sprite", image_model="zimage", edit_model="qwen2511", sprite_mode="match", transparent_sprite=False)
    assert asked[-1] == ("edit", "qwen2511", 1) and assets["sprite"]["engine"] == "qwen2511"
    _, assets = run("sprite", image_model="zimage", edit_model="qwen2511", sprite_mode="independent", transparent_sprite=False)
    assert asked[-1] == ("image", "zimage")
    _, assets = run("expression", "happy", edit_model="qwen21_edit")
    assert asked[-1] == ("edit", "qwen21_edit", 1) and assets["expressions"]["happy"]["engine"] == "qwen21_edit"


def test_a_sprite_drawn_from_words_asks_for_the_arms_angled_down_on_any_engine(world):
    from npcgen import prompts
    run, asked, _ = world
    for engine in ("moss", "zimage", "qwen2512"):
        _, assets = run("sprite", image_model=engine, sprite_mode="independent", transparent_sprite=False)
        assert asked[-1] == ("image", engine) and prompts.A_POSE in assets["sprite"]["prompt"]


def test_a_job_saved_before_engines_existed_still_runs_on_the_built_in_engine(world):
    run, asked, _ = world
    run("portrait", image_model=None)                                    # the option is simply absent in an old job record
    assert asked[-1] == ("image", None)                                  # engines.image treats that as the built-in engine (tested above)


def test_a_fallback_is_said_on_the_step_and_kept_with_the_picture(world):
    run, asked, fail = world
    fail.add("zimage")
    step, assets = run("portrait", image_model="zimage")
    assert step["note"] == jobsmod.ENGINE_NOTE + "Z-Image Turbo could not draw it: test"
    assert assets["portrait"]["engine_note"].startswith("Z-Image Turbo")


def test_the_animator_and_the_sheeter_pass_the_edit_engine_and_its_note(monkeypatch):
    from npcgen.anim import Animator
    seen = []

    def fake_edit(comfy, engine_id, refs, *a, **kw):
        seen.append((engine_id, list(refs)))
        return png(), {"engine_note": "Qwen could not draw it: test"}
    monkeypatch.setattr(engines, "edit", fake_edit)
    animator = Animator(types.SimpleNamespace(), None, copy.deepcopy(config.DEFAULTS))
    job = types.SimpleNamespace(options={"edit_model": "qwen2511"}, cache={}, cancel=threading.Event())
    animator._edit(job, ["puppet", "front", "side"], {"positive": "walk", "negative": ""}, 5, 25, (576, 864))
    assert seen == [("qwen2511", ["puppet", "front", "side"])] and job.cache["engine_note"].startswith("Qwen")
