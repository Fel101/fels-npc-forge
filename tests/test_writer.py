"""Writing with a local text model in LM Studio (npcgen/writer.py): which model, loading and unloading it, what is taken from its
answers and what is refused, the jobs, and the routes. LM Studio is a small stand-in here (class Studio), so nothing needs a GPU."""
import copy
import importlib
import json
import struct
import threading
import time
import types
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from npcgen import dialogue, eyes, gpu, licences, roll, writer
from npcgen.library import Library

DATA = roll.load_data()
QWEN, GEMMA, OWN = "qwen4-35b-a3b", "gemma-4-12b-it", "someones/own-finetune-7b"


def good_line(slot):
    return f"Here is what I say for {slot.replace('_', ' number ')}."


def good_answer(body):
    """What a well-behaved model answers: something for every key that was asked for."""
    out = {}
    for key, rule in body["response_format"]["json_schema"]["schema"]["properties"].items():
        out[key] = {"array": [f"{key} one", f"{key} two", f"{key} three"][:rule.get("maxItems", 3)], "integer": 63}.get(rule["type"], good_line(key))
    return out


class Studio:
    """An LM Studio with some models. `answers`: functions that turn a request into the next answers (the last one repeats)."""

    def __init__(self):
        self.models = [
            self.row("text-embedding-nomic", 0.1, type="embedding"), self.row("a-small-one-1b", 1.0), self.row(OWN, 7.0, thinks=False),
            self.row(GEMMA, 7.8), self.row(QWEN, 37.0), self.row("qwen4-35b-a3b-dflash2", 1.2, architecture="dflash")]
        self.asked, self.answers, self.calls, self.hold = [], [good_answer], [], None
        self.link, self.linked = "success", []       # what the SDK's connection answers to a load, and the settings it was given
        studio = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, data, status=200):
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                if self.headers.get("Upgrade") == "websocket" and studio.link:
                    return self.talk()
                self.reply({"models": studio.models})

            def frame(self, data, kind=129):
                size = bytes([len(data)]) if len(data) < 126 else bytes([126]) + struct.pack(">H", len(data))
                self.wfile.write(bytes([kind]) + size + data)

            def hear(self):
                size = self.rfile.read(2)[1] & 127
                size = struct.unpack(">H", self.rfile.read(2))[0] if size == 126 else size
                mask = self.rfile.read(4)
                return bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(size)))

            def talk(self):
                """The SDK's connection: who is there, then one load."""
                self.close_connection = True
                self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
                assert json.loads(self.hear())["authVersion"] == 1
                self.frame(json.dumps({"success": True}).encode())
                wanted = json.loads(self.hear())["creationParameter"]
                studio.linked.append({f["key"]: f["value"] for f in wanted["loadConfigStack"]["layers"][0]["config"]["fields"]})
                self.frame(b"still there?", 137)                            # a ping, which must be answered
                assert self.hear() == b"still there?"
                if studio.link == "hang up":
                    return
                if studio.link == "error":
                    return self.frame(json.dumps({"type": "channelError", "channelId": 1, "error": {"title": "not today"}}).encode())
                say = {"type": "channelSend", "channelId": 1}
                self.frame(json.dumps({**say, "message": {"type": "progress", "progress": 0.5}}).encode())
                studio.find(wanted["modelKey"])["loaded_instances"] = [{"id": wanted["identifier"]}]
                raw = json.dumps({**say, "message": {"type": "success", "info": {"identifier": wanted["identifier"], "about": "x" * 300}}}).encode()
                self.frame(raw[:50], 1)                                     # one message in two pieces
                self.frame(raw[50:], 128)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                studio.calls.append(self.path.rsplit("/", 1)[-1])
                if self.path.endswith("/load"):
                    studio.find(body["model"])["loaded_instances"] = [{"id": body["model"] + ":1"}]
                    return self.reply({"instance_id": body["model"] + ":1"})
                if self.path.endswith("/unload"):
                    studio.find(body["instance_id"].split(":")[0])["loaded_instances"] = []
                    return self.reply({})
                studio.asked.append(body)
                answer = studio.answers.pop(0) if len(studio.answers) > 1 else studio.answers[0]
                answer = answer(body)
                if isinstance(answer, int):
                    return self.reply({"error": {"message": "no such luck"}}, answer)
                text = answer if isinstance(answer, str) else json.dumps(answer)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for i in range(0, len(text), 40):
                        self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': text[i:i + 40]}}]})}\n\n".encode())
                        self.wfile.flush()
                        if studio.hold:
                            studio.hold.wait(5)
                    self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    studio.calls.append("hung up")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.cfg = {"lmstudio_url": f"http://127.0.0.1:{self.httpd.server_address[1]}"}

    @staticmethod
    def row(key, size, type="llm", architecture="llama", thinks=True):
        return {"type": type, "key": key, "display_name": key.upper(), "architecture": architecture, "size_bytes": int(size * 1e9), "loaded_instances": [],
                "capabilities": {"reasoning": {"allowed_options": ["off", "on"]}} if thinks else {}}

    def find(self, key):
        return next(m for m in self.models if m["key"] == key)

    def loaded(self):
        return [m["key"] for m in self.models if m["loaded_instances"]]


@pytest.fixture
def studio(monkeypatch):
    """The stand-in, an empty GPU, and nothing left from another test."""
    monkeypatch.setattr(gpu, "_processes", lambda shared=False: [])
    monkeypatch.setattr(gpu, "GATE", gpu.Gate())
    for name in ("claim", "drop"):
        monkeypatch.setattr(gpu, name, getattr(gpu.GATE, name))
    writer._OURS.clear()
    writer._CHECKED.clear()
    fake = Studio()
    yield fake
    if fake.hold:
        fake.hold.set()
    writer._OURS.clear()
    writer._CHECKED.clear()
    fake.httpd.shutdown()
    fake.httpd.server_close()


def fenwick(**profile):
    npc = {**roll.roll_npc(DATA, "fantasy", seed=5), "style": "cartoon", "id": "fenwick-fairweather-751367"}
    npc["profile"].update({"goal": "opening a tavern", "peeve": "bandits on the road", **profile})
    return npc


def described(text, setting="modern", **locked):
    return {**roll.roll_npc(DATA, setting, seed=3, freeform=text, locked=locked), "style": "cartoon"}


def use(studio, work, wanted=None, comfy=None, cancel=None):
    return writer._with_model(studio.cfg, wanted, comfy, cancel, work)


# ---- which model ------------------------------------------------------------------------------------------------------------------
def test_qwen4_writes_unless_another_model_is_named(studio):
    found = writer.availability(studio.cfg)
    assert found["model"] == QWEN and found["missing"] == []
    assert [m["key"] for m in found["models"]] == [QWEN, GEMMA, "a-small-one-1b", OWN]         # no embeddings, no draft model; the suggested ones first
    assert [m["suggested"] for m in found["models"]] == [True, True, False, False] and found["models"][0]["size_gb"] == 37.0
    rows = writer._text_models(studio.cfg)
    assert writer.pick({"writer_model": OWN}, rows) == OWN and writer.pick({"writer_model": "gone"}, rows) == QWEN
    assert writer.pick({"writer_model": OWN}, rows, GEMMA) == GEMMA
    with pytest.raises(writer.WriterError, match="does not have the model 'gone'"):
        writer.pick({}, rows, "gone")


def test_a_model_that_was_not_tried_is_offered_but_never_picked_by_itself(studio):
    studio.models = [m for m in studio.models if m["key"] == OWN]
    found = writer.availability(studio.cfg)
    assert found["model"] is None and [m["key"] for m in found["models"]] == [OWN] and found["missing"] == []
    with pytest.raises(writer.WriterError, match="choose one of yours under Models & options"):
        use(studio, lambda session: None)
    assert use(studio, lambda session: session.key, wanted=OWN) == OWN
    studio.models, writer._CHECKED["x"] = [], None
    writer._CHECKED.clear()
    assert "a text model in LM Studio" in writer.availability(studio.cfg)["missing"][0]


def test_a_closed_lm_studio_is_said_plainly(studio):
    studio.cfg["lmstudio_url"] = "http://127.0.0.1:9"
    assert writer.availability(studio.cfg) == {"model": None, "models": [], "missing": ["LM Studio, running with its local server on"]}
    with pytest.raises(eyes.EyeError, match="Cannot reach LM Studio"):
        use(studio, lambda session: None)


# ---- loading and unloading ----------------------------------------------------------------------------------------------------------
def test_the_model_stays_for_the_next_line_and_leaves_when_something_else_needs_the_gpu(studio):
    for _ in range(2):
        use(studio, lambda session: session.ask("", "", {"line": {"type": "string"}}))
    assert studio.calls == ["load", "completions", "completions"] and studio.loaded() == [QWEN] and writer.holding()
    gpu.GATE.claim(("voice", "qwen"))                                         # a voice, or a picture
    assert studio.loaded() == [] and studio.calls[-1] == "unload" and not writer.holding()


@pytest.fixture
def after_a_picture(monkeypatch):
    """ComfyUI keeps some of the card, as it does once it has drawn something."""
    monkeypatch.setattr(gpu, "left_behind", lambda comfy: 4693)


def test_after_a_picture_the_experts_stay_in_ordinary_memory(studio, after_a_picture):
    """Measured 2026-12-24 beside the 4.7 GB that ComfyUI keeps: 19 tokens a second this way, 3 to 5 the usual way."""
    assert use(studio, lambda s: s.key) == QWEN and studio.loaded() == [QWEN]
    assert studio.linked == [{"llm.load.contextLength": writer.CONTEXT_LENGTH, "llm.load.llama.autoFit": False,
                              "llm.load.llama.acceleration.offloadRatio": "max", "llm.load.numCpuExpertLayersRatio": "max"}]
    assert "load" not in studio.calls and writer.holding()
    use(studio, lambda s: s.key)
    assert len(studio.linked) == 1                                          # it stays loaded, as the other way
    writer.release()
    assert studio.loaded() == [] and not writer.holding()


def test_an_empty_card_gets_the_whole_model(studio):
    use(studio, lambda s: s.key)
    assert studio.linked == [] and "load" in studio.calls


def test_a_model_without_experts_is_loaded_the_usual_way(studio, after_a_picture):
    use(studio, lambda s: s.key, wanted=GEMMA)
    assert studio.linked == [] and studio.loaded() == [GEMMA] and "load" in studio.calls


@pytest.mark.parametrize("trouble", [None, "error", "hang up"])
def test_when_that_does_not_work_the_model_is_loaded_the_usual_way(studio, after_a_picture, trouble, capsys):
    studio.link = trouble
    assert use(studio, lambda s: s.key) == QWEN
    assert studio.loaded() == [QWEN] and "load" in studio.calls and "the slower way" in capsys.readouterr().err


@pytest.mark.parametrize("name, experts", [("qwen4-35b-a3b", True), ("Mixtral 8x7B", True), ("some-model 256x23B", True), ("gemma-4-26b-a4b-it@q4_k_m", True),
                                           ("gemma-4-12b-it 12B", False), ("qwen3.5-9b", False), ("llama3b", False), ("lfm3-1.7b", False)])
def test_a_mixture_of_experts_is_known_by_its_name(name, experts):
    assert bool(writer.EXPERTS.search(name)) is experts


def test_another_model_takes_the_place_of_the_one_loaded_here(studio):
    use(studio, lambda session: None)
    use(studio, lambda session: None, wanted=GEMMA)
    assert studio.calls == ["load", "unload", "load"] and studio.loaded() == [GEMMA]


def test_a_model_somebody_else_loaded_is_used_and_never_unloaded(studio):
    studio.find(QWEN)["loaded_instances"] = [{"id": "theirs"}]
    use(studio, lambda session: session.ask("", "", {"line": {"type": "string"}}))
    writer.release()
    assert studio.calls == ["completions"] and studio.asked[0]["model"] == "theirs" and studio.loaded() == [QWEN]


def test_another_big_model_in_lm_studio_is_named_at_once_and_left_alone(studio):
    studio.find(GEMMA)["loaded_instances"] = [{"id": "theirs"}]
    with pytest.raises(writer.WriterError, match="LM Studio has GEMMA-4-12B-IT loaded"):
        use(studio, lambda session: None)
    assert studio.calls == [] and studio.loaded() == [GEMMA]
    studio.find(GEMMA)["loaded_instances"], studio.find("a-small-one-1b")["loaded_instances"] = [], [{"id": "theirs"}]
    use(studio, lambda session: None)                                         # a small one is not in the way
    assert studio.loaded() == ["a-small-one-1b", QWEN]


def test_without_one_model_at_a_time_nothing_stays_loaded(studio):
    gpu.GATE.configure({"gpu": {"one_model_at_a_time": False}})
    use(studio, lambda session: None)
    assert studio.calls == ["load", "unload"]


def test_the_gpu_status_does_not_blame_lm_studio_for_our_own_model(monkeypatch):
    gate = gpu.Gate()
    monkeypatch.setattr(gpu, "_stats", lambda comfy: {"used_mb": 300, "free_mb": 32000, "total_mb": 32624, "name": "Card", "cpu": False})
    monkeypatch.setattr(gpu, "_adapters", lambda: None)
    monkeypatch.setattr(gpu, "_comfy_pid", lambda comfy: 1)
    monkeypatch.setattr(gpu, "_queue_busy", lambda comfy: False)
    monkeypatch.setattr(gpu, "_processes", lambda shared=False: [{"pid": 7, "adapter": "a", "mb": 30000}])
    monkeypatch.setattr(gpu, "_process_name", lambda pid: "llama-server.exe")
    comfy = types.SimpleNamespace(base="http://127.0.0.1:8188", get_json=lambda *a, **k: {})
    assert gate.check(comfy)["code"] == "gpu_busy"
    gate._holder = (("lmstudio", QWEN), lambda: None)
    report = gate.check(comfy)
    assert report["ready"] and report["holders"] == [] and report["forge_loaded"] == f"{QWEN} in LM Studio"


# ---- what is taken from an answer ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kept", [
    ("  Well met, stranger.  ", "Well met, stranger."), ('"Mind the hives."', "Mind the hives."), ("Two  spaces\nand a line", "Two spaces and a line"),
    ("Trade is slow today.", "Trade is slow today."), ("Quest? Me? No, no.", "Quest? Me? No, no."), ("[laugh] Good one!", None),
    ("idle", None), ("greeting_2", None), ("farewell**: [", None), ("Greeting: Hello there!", None), ("*waves* Hello there", None), ("", None), ("...", None),
    ("Hm.", None), (None, None), ("word " * 60, None)])
def test_a_line_is_something_to_say(text, kept):
    assert writer.clean_line(text) == kept


def test_the_dialogue_asks_for_every_line_by_name_and_records_who_wrote_it(studio):
    pack = use(studio, lambda session: writer.write_dialogue(session, fenwick(), DATA))
    assert {c: [row["id"] for row in rows] for c, rows in pack["lines"].items()} == {
        c: [f"{c}_{n}" for n in (1, 2, 3)] for c in dialogue.CATEGORIES}
    assert pack["generator"] == "npcforge-local-model" and pack["models"] == [QWEN] and len(studio.asked) == 1
    assert dialogue.validate(pack)["models"] == [QWEN]                        # (a save keeps it)
    body = studio.asked[0]
    system, user = (m["content"] for m in body["messages"])
    assert body["reasoning_effort"] == "none" and list(body["response_format"]["json_schema"]["schema"]["properties"]) == list(writer.SLOTS)
    assert '"quest_3": "..."' in system and "never the subject of a quest" in system
    assert "opening a tavern" in user and "bandits on the road" in user and "seed" not in user


def test_a_bad_line_is_asked_for_once_more_and_then_left_out(studio):
    def first(body):
        return {**good_answer(body), "idle_2": "idle", "quest_1": good_line("greeting_1"), "trade_3": "**: ["}

    def second(body):
        return {"idle_2": "The clover is thick today.", "quest_1": "One day I will open a tavern.", "trade_3": "trade"}
    studio.answers = [first, second]
    pack = use(studio, lambda session: writer.write_dialogue(session, fenwick(), DATA))
    assert list(studio.asked[1]["response_format"]["json_schema"]["schema"]["properties"]) == ["idle_2", "trade_3", "quest_1"]
    assert "Lines they already have" in studio.asked[1]["messages"][1]["content"] and len(studio.asked) == 2
    assert [row["id"] for row in pack["lines"]["trade"]] == ["trade_1", "trade_2"]
    assert pack["lines"]["idle"][1]["text"] == "The clover is thick today."


@pytest.mark.parametrize("answer", ["I would rather not.", {}, {"greeting_1": "idle"}, "{broken"])
def test_no_usable_answer_changes_nothing_and_says_so(studio, answer):
    studio.answers = [lambda body: answer]
    with pytest.raises(writer.WriterError, match="wrote no usable lines for: greeting, idle, trade, quest, farewell"):
        use(studio, lambda session: writer.write_dialogue(session, fenwick(), DATA))


def test_an_error_from_lm_studio_is_passed_on(studio):
    studio.answers = [lambda body: 400]
    with pytest.raises(writer.WriterError, match="LM Studio refused the request.*no such luck"):
        use(studio, lambda session: writer.write_dialogue(session, fenwick(), DATA))


def test_a_model_that_only_thinks_gets_room_for_it(studio):
    studio.answers = [lambda body: "<think>{hm}</think>" + json.dumps(good_answer(body))]
    pack = use(studio, lambda session: writer.write_dialogue(session, fenwick(), DATA), wanted=OWN)
    assert "reasoning_effort" not in studio.asked[0] and studio.asked[0]["max_tokens"] > 2500 and len(pack["lines"]["idle"]) == 3


def test_another_line_is_really_another_one(studio):
    studio.answers = [lambda body: {"line": "Welcome, friend."}, lambda body: {"line": "New here, are you?"}]
    line = use(studio, lambda session: writer.write_line(session, fenwick(), DATA, "greeting", "Hello again.", ["Welcome, friend."]))
    assert line == "New here, are you?"
    studio.answers = [lambda body: {"line": "Hello again."}]
    with pytest.raises(writer.WriterError, match="The line was left as it was"):
        use(studio, lambda session: writer.write_line(session, fenwick(), DATA, "greeting", "Hello again.", []))


# ---- a described character's sheet ------------------------------------------------------------------------------------------------
def sheet(studio, npc, **answer):
    studio.answers = [lambda body: {**good_answer(body), **answer}]
    return use(studio, lambda session: writer.write_sheet(session, npc, DATA))


def test_only_the_blanks_are_filled_and_the_forge_keeps_the_name(studio):
    npc = described("a weathered lighthouse keeper in his sixties, white beard", **{"profile.goal": "seeing the sea freeze"})
    out = sheet(studio, npc, name="Elias Thorne", heritage="Norwegian", occupation="lighthouse keeper", age=64)
    assert out["occupation"] == "lighthouse keeper" and out["age"] == 64 and len(out["personality"]) == 3 and len(out["hobbies"]) == 2
    assert not {"goal", "first_name", "last_name", "heritage", "gender", "appearance"} & set(out) and out["text_models"] == [QWEN]
    assert "goal" not in studio.asked[0]["response_format"]["json_schema"]["schema"]["properties"]


def test_what_the_description_itself_says_is_used(studio):
    npc = described("Sera Brightwood, a halfling baker with flour on her nose", "fantasy")
    out = sheet(studio, npc, name="Sera Brightwood", race="halfling")
    assert (out["first_name"], out["last_name"], out["race"]) == ("Sera", "Brightwood", "Halfling")
    assert "name" not in out
    assert "race" not in sheet(studio, described("a clockwork baker", "fantasy"), race="clockwork")      # not a race of that world
    out = sheet(studio, described("a baker with flour on her nose", "fantasy"), name="baker", race="human")
    assert not {"first_name", "race"} & set(out)                              # a job is not a name, and "human" is a guess


def test_an_age_somebody_chose_is_kept_and_a_grown_adult_stays_one(studio):
    assert "age" not in sheet(studio, described("a baker", **{"profile.age": 41}), age=63)
    assert sheet(studio, described("an 8-year-old girl with a kite"), age=8)["age"] == 8
    grown = {**described("a girl with a kite"), "adult": True}
    assert "age" not in sheet(studio, grown, age=8)
    assert studio.asked[-1]["response_format"]["json_schema"]["schema"]["properties"]["age"]["minimum"] == 18


def test_the_filled_sheet_is_one_the_library_takes(studio):
    npc = described("a weathered lighthouse keeper")
    npc["profile"].update(sheet(studio, npc, bio="b " * 900, quirk="tapping the glass."))
    clean = roll.normalize(DATA, npc)
    assert clean["profile"]["quirk"] == "tapping the glass" and len(clean["profile"]["bio"]) <= 600
    assert clean["profile"]["text_models"] == [QWEN]


# ---- the licence list ---------------------------------------------------------------------------------------------------------------
def test_the_licence_report_counts_who_wrote_the_words():
    npc = {"dialogue": {"models": [QWEN]}, "profile": {"text_models": ["gemma-4-12b"]}}
    report = licences.check(npc)
    assert report["verdict"] == "yes" and {r["id"]: r["used_for"] for r in report["models"]} == {
        "qwen4-text": ["dialogue"], "gemma4-12b-text": ["character sheet"]}
    unknown = licences.check({"dialogue": {"models": ["own-finetune-7b"]}})
    assert unknown["verdict"] == "unclear" and "own-finetune-7b" in unknown["unknown"][0]
    assert licences.verdict({"dialogue": {"lines": {}}}) == "none"            # the templates use no model
    assert [licences.selector_status(f"text:{name}") for name in writer.SUGGESTED] == ["yes"] * len(writer.SUGGESTED)
    assert writer.short("google/gemma-4-12b-it@q4_k_m") == "gemma-4-12b"


# ---- the jobs and the routes --------------------------------------------------------------------------------------------------------
@pytest.fixture
def api(studio, tmp_path, monkeypatch):
    monkeypatch.setenv("NPCGEN_LIBRARY", str(tmp_path / "library"))
    monkeypatch.setenv("NPCGEN_COMFY_URL", "http://127.0.0.1:9")              # nothing listens there: writing needs no ComfyUI
    server = importlib.import_module("server")
    app = server.App()
    app.cfg["lmstudio_url"] = studio.cfg["lmstudio_url"]
    app.jobs.cfg["lmstudio_url"] = studio.cfg["lmstudio_url"]
    httpd = server.create_server(("127.0.0.1", 0), app)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def call(method, path, body=None):
        data = None if method == "GET" else json.dumps(body or {}).encode()
        request = urllib.request.Request(base + path, data, {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def finish(job, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            row = next(r for r in call("GET", "/api/jobs")[1] if r["id"] == job["id"])
            if row["status"] in ("done", "error", "cancelled"):
                return row
            time.sleep(0.01)
        raise AssertionError("the job did not finish")
    call.finish, call.app, call.base = finish, app, base
    call.new = lambda: call("POST", "/api/npcs", fenwick())[1]
    yield call
    if studio.hold:
        studio.hold.set()
    httpd.shutdown()
    httpd.server_close()
    app.close()


def test_the_dialogue_is_written_by_a_job_and_one_line_again(api, studio):
    assert api("GET", "/api/writer")[1]["model"] == QWEN
    npc = api.new()
    row = api.finish(api("POST", f"/api/npcs/{npc['id']}/dialogue/write")[1]["job"])
    assert (row["status"], row["error"], row["steps"][0]["kind"]) == ("done", None, "write_dialogue")
    before = api("GET", f"/api/npcs/{npc['id']}")[1]["dialogue"]
    assert before["models"] == [QWEN] and before["lines"]["quest"][0]["text"] == good_line("quest_1")

    studio.answers = [lambda body: {"line": "A tavern needs a good door."}]
    row = api.finish(api("POST", f"/api/npcs/{npc['id']}/dialogue/write", {"line": "quest_2", "model": GEMMA})[1]["job"])
    after = api("GET", f"/api/npcs/{npc['id']}")[1]["dialogue"]
    assert row["status"] == "done" and after["models"] == ["gemma-4-12b", QWEN]
    changed = {r["id"]: r["text"] for c in after["lines"] for r, old in zip(after["lines"][c], before["lines"][c], strict=True) if r != old}
    assert changed == {"quest_2": "A tavern needs a good door."}
    bare = {k: v for k, v in after.items() if k != "models"}                  # a program that does not know the field
    assert api("PUT", f"/api/npcs/{npc['id']}/dialogue", {"dialogue": bare})[1]["dialogue"]["models"] == ["gemma-4-12b", QWEN]
    assert api("POST", f"/api/npcs/{npc['id']}/dialogue/generate")[1]["dialogue"].get("models") is None      # the templates again


def test_a_failed_job_leaves_the_old_lines_and_says_why(api, studio):
    npc = api.new()
    old = api("POST", f"/api/npcs/{npc['id']}/dialogue/generate")[1]["dialogue"]
    studio.answers = [lambda body: "no"]
    row = api.finish(api("POST", f"/api/npcs/{npc['id']}/dialogue/write")[1]["job"])
    assert row["status"] == "error" and "wrote no usable lines" in row["error"]
    assert api("GET", f"/api/npcs/{npc['id']}")[1]["dialogue"]["lines"] == old["lines"]


def test_lines_changed_while_the_model_wrote_are_not_overwritten(api, studio):
    npc, studio.hold = api.new(), threading.Event()
    path = f"/api/npcs/{npc['id']}/dialogue"
    job = api("POST", path + "/write")[1]["job"]
    assert api("POST", path + "/write")[0] == 409                             # one at a time
    while not studio.asked:
        time.sleep(0.01)
    mine = api("POST", path + "/generate")[1]["dialogue"]
    studio.hold.set()
    row = api.finish(job)
    assert row["status"] == "error" and "was changed while this was being written" in row["error"]
    assert api("GET", f"/api/npcs/{npc['id']}")[1]["dialogue"]["lines"] == mine["lines"]


def test_cancel_stops_the_model_in_the_middle(api, studio):
    npc, studio.hold = api.new(), threading.Event()
    job = api("POST", f"/api/npcs/{npc['id']}/dialogue/write")[1]["job"]
    while not studio.asked:
        time.sleep(0.01)
    api("POST", f"/api/jobs/{job['id']}/cancel")
    studio.hold.set()
    assert api.finish(job)["status"] == "cancelled"
    end = time.monotonic() + 5
    while "hung up" not in studio.calls and time.monotonic() < end:
        time.sleep(0.02)
    assert not api("GET", f"/api/npcs/{npc['id']}")[1].get("dialogue") and "completions" in studio.calls


def test_a_described_sheet_comes_back_on_the_step_and_nothing_is_saved(api, studio):
    npc = described("a weathered lighthouse keeper in his sixties")
    status, answer = api("POST", "/api/write/sheet", {"npc": npc})
    row = api.finish(answer["job"])
    assert (status, row["status"], row["target_type"], row["npc_id"]) == (200, "done", "draft", None)
    assert row["steps"][0]["result"]["occupation"] == good_line("occupation").rstrip(".")
    assert api("GET", "/api/npcs")[1] == []
    assert api("POST", "/api/write/sheet", {"npc": fenwick()})[0] == 400      # a rolled one has no blanks to fill
    assert api("POST", "/api/write/sheet", {})[0] == 400


def test_filling_in_the_sheet_changes_no_picture(api, studio):
    """The pictures of a described character follow the description alone, so the page keeps them fresh (web/writer.js)."""
    import pathlib
    import re
    from npcgen.jobs import STALE_KINDS
    npc = described("a weathered lighthouse keeper in his sixties")
    before = api("POST", "/api/preview", {"npc": npc})[1]
    result = api.finish(api("POST", "/api/write/sheet", {"npc": npc})[1]["job"])["steps"][0]["result"]
    npc["profile"].update(result)
    after = api("POST", "/api/preview", {"npc": npc})[1]
    assert before["portrait"] and before == after and npc["profile"]["bio"]
    js = (pathlib.Path(__file__).resolve().parent.parent / "web" / "writer.js").read_text("utf-8")
    assert set(re.findall(r"'(\w+)'", re.search(r"keep_fresh = \[(.*?)\]", js).group(1))) == set(STALE_KINDS)


def test_what_is_refused_before_a_job_is_made(api):
    npc = api.new()
    assert api("POST", "/api/npcs/nobody-000000/dialogue/write")[0] == 404
    assert api("POST", f"/api/npcs/{npc['id']}/dialogue/write", {"line": "idle_1"})[0] == 404
    assert api("POST", f"/api/npcs/{npc['id']}/dialogue/write", {"model": 5})[0] == 400
    row = api.finish(api("POST", f"/api/npcs/{npc['id']}/dialogue/write", {"model": "gone"})[1]["job"])
    assert row["status"] == "error" and "does not have the model 'gone'" in row["error"]


def test_a_writing_job_survives_a_restart(studio, tmp_path):
    from npcgen.jobs import Jobs
    library = Library(tmp_path / "library")
    studio.hold = threading.Event()
    jobs = Jobs({**studio.cfg}, None, library, state_path=tmp_path / "jobs.json")
    job = jobs.submit_writing("write_sheet", described("a weathered lighthouse keeper"))
    while not studio.asked:
        time.sleep(0.01)
    jobs.close()
    studio.hold.set()
    again = Jobs({**studio.cfg}, None, library, state_path=tmp_path / "jobs.json")
    end = time.monotonic() + 10
    while (row := next(r for r in again.snapshot() if r["id"] == job["id"]))["status"] != "done":
        assert time.monotonic() < end, copy.deepcopy(row)
        time.sleep(0.01)
    assert row["steps"][0]["result"]["speech"]
    again.close()
