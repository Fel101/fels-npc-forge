"""Write a character's words with a text model in LM Studio: their dialogue, one line again, and what a description leaves
open on the sheet.

The built-in dialogue templates (npcgen/dialogue.py) need no model, and say the same sentences for everyone. A local model
writes in the character's own way of talking. Measured on this PC on 2026-12-24 with two characters and one description:
Qwen4 35B-A3B (the owner's choice) wrote 15 lines in 4 to 8 s, after 30 to 46 s to load; Gemma 4 26B took 34 to 44 s for
lines as good; Gemma 4 12B (5 to 6 s) and Qwen3.5 9B (4 to 12 s) are smaller.

What those tries taught, and what is done about it here:
- A list per category let labels in as lines ("idle", "farewell**: ["): every line has a slot of its own, the layout is shown
  in the request as well as enforced, and each line is checked (clean_line). Slots that fail are asked for once more.
- The first quest lines were about the character's pet peeve and forgot their goal: the request says which is which.
- Asked for a name, both Gemma models called the lighthouse keeper Elias: a described character keeps the name NPC Forge rolled, unless the
  description says one. The same goes for a race or a heritage.

The model runs on the GPU like everything else, one at a time (npcgen/gpu.py). It stays loaded between requests, because loading
is most of the wait, and is unloaded when a picture or a voice needs the card or after IDLE_SECONDS. A model that was loaded by
somebody else is used as it is and never unloaded. Beside the memory ComfyUI keeps after a picture, a mixture-of-experts model
is loaded with its experts in ordinary memory (_split): Qwen4 wrote 19 tokens a second that way, 3 the usual way."""
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request

from . import eyes, gpu, lmstudio_link, roll
from .comfy import Cancelled, ComfyError, beat
from .dialogue import CATEGORIES
from .library import now

SUGGESTED = ("qwen4-35b-a3b", "gemma-4-26b-a4b", "gemma-4-12b", "qwen3.5-9b")     # tried here, in the order they are picked ("writer_model" in config.json overrides)
CONTEXT_LENGTH = 8192
IDLE_SECONDS = 300           # how long the model stays loaded with nothing to write
CHECK_SECONDS = 30           # how long the page's "what is there" answer is kept
ANSWER_TIMEOUT = 300         # the longest wait for the next piece of an answer
PER_CATEGORY = 3
MAX_WORDS, MAX_CHARS = 25, 240      # asked for, and accepted
SLOTS = tuple(f"{category}_{i + 1}" for category in CATEGORIES for i in range(PER_CATEGORY))
BRIEFS = {
    "greeting": "said to a stranger who walks up",
    "idle": "said to themselves while nobody is talking to them",
    "trade": "said before doing business",
    "quest": "hinting at their life goal, or asking for help with it",
    "farewell": "said as the player leaves",
}
SHEET_KEYS = ("first_name", "last_name", "gender", "age", "race", "heritage", "occupation", "personality", "hobbies", "quirk", "goal",
              "peeve", "speech", "demeanor", "bio")
BLANKS = ("occupation", "personality", "hobbies", "quirk", "goal", "peeve", "speech", "demeanor", "bio")     # what a described character's sheet has no words for
LIMITS = {"occupation": 60, "quirk": 160, "goal": 160, "peeve": 160, "speech": 160, "demeanor": 160, "bio": 600}

LINE_RULES = (
    "You write short spoken lines for a character in a video game. The character says every line aloud, in the first person and in "
    f"their own way of talking. At most {MAX_WORDS} words a line. Only the words that are spoken: no narration, no stage directions, "
    "no quotation marks, no emoji. Show who they are instead of reading out their sheet, and make each line different. "
    "Do not give names to people, animals or places that the sheet does not name. "
    "Their life goal is what they want most. Their pet peeve is a small annoyance and never the subject of a quest. ")
EXPERTS = re.compile(r"(?<![a-z0-9])(?:a\d+(?:\.\d+)?b|\d+x\d+(?:\.\d+)?b)(?![a-z0-9])", re.I)      # "35b-a3b", "256x23B": a mixture of experts
LABEL = re.compile(r"^\W*(?:" + "|".join(CATEGORIES) + r")(?:[ _]?\d+)?\W*(?:$|:)", re.I)
_clock = time.monotonic      # tests replace this
_CHECKED = {}
_LOCK = threading.Lock()
_OURS = {}                   # {"cfg", "model", "instance"} of the model loaded here, while it is


class WriterError(ComfyError):
    """Nothing usable was written. The message is safe to show."""


# ---- which model ------------------------------------------------------------------------------------------------------
def short(key):
    """A model's name without its publisher, its file size and the "-it" of a chat model: "google/gemma-4-12b-it@q4_k_m" ->
    "gemma-4-12b". This is what the dialogue records and what data/licences.json lists (as "text:gemma-4-12b")."""
    return str(key or "").split("/")[-1].split("@")[0].lower().removesuffix("-it")


def _rank(key):
    return SUGGESTED.index(short(key)) if short(key) in SUGGESTED else len(SUGGESTED)


def _text_models(cfg):
    """LM Studio's own rows for the models that can write, the suggested ones first. (A "dflash" model only speeds another up.)"""
    rows = [m for m in eyes._models(cfg) if m.get("type") == "llm" and m.get("key") and "dflash" not in f"{m['key']} {m.get('architecture')}".lower()]
    return sorted(rows, key=lambda m: (_rank(m["key"]), m["key"].lower()))


def pick(cfg, rows, wanted=None):
    """The model to use: the one asked for, else config.json's "writer_model", else the first suggested one installed, else None."""
    keys = [m["key"] for m in rows]
    if wanted:
        if wanted not in keys:
            raise WriterError(f"LM Studio does not have the model '{wanted}' any more: choose another under Models & options")
        return wanted
    configured = (cfg or {}).get("writer_model")
    return configured if configured in keys else next((key for key in keys if _rank(key) < len(SUGGESTED)), None)


def availability(cfg):
    """{"model": the one used unless another is chosen, or None, "models": [{key, short (its name in the licence list), name, size_gb,
    loaded, suggested}], "missing": [...]} for the page; asked of LM Studio at most every CHECK_SECONDS."""
    key = (eyes._url(cfg), (cfg or {}).get("writer_model"))
    cached = _CHECKED.get(key)
    if cached and _clock() - cached[0] < CHECK_SECONDS:
        return cached[1]
    try:
        rows = _text_models(cfg)
        model = pick(cfg, rows)
        result = {"model": model, "missing": [] if model or rows else ["a text model in LM Studio, such as " + SUGGESTED[0]],
                  "models": [{"key": m["key"], "short": short(m["key"]), "name": m.get("display_name") or m["key"], "size_gb": round((m.get("size_bytes") or 0) / 1e9, 1),
                              "loaded": bool(m.get("loaded_instances")), "suggested": _rank(m["key"]) < len(SUGGESTED)} for m in rows]}
    except eyes.EyeError:
        result = {"model": None, "models": [], "missing": ["LM Studio, running with its local server on"]}
    _CHECKED[key] = (_clock(), result)
    return result


# ---- loading and unloading --------------------------------------------------------------------------------------------
def holding():
    """Whether a model is loaded that was loaded here."""
    return bool(_OURS)


def release():
    """Unload the model, if it was loaded here. The GPU gate calls this when something else needs the card."""
    with _LOCK:
        ours = dict(_OURS)
        _OURS.clear()
    if not ours:
        return
    try:
        eyes._call(ours["cfg"], "/api/v1/models/unload", {"instance_id": ours["instance"]}, timeout=60)
    except ComfyError:
        pass                                                    # (LM Studio was closed, or the model was unloaded there)
    finally:
        gpu.drop(("lmstudio", ours["model"]))


def _in_the_way(rows, model):
    """The big models somebody else has loaded in LM Studio. They are not ours to unload, and waiting would not free the card."""
    big = gpu.GATE.settings["other_process_mb"] * 1e6
    return [m.get("display_name") or m["key"] for m in rows
            if m.get("loaded_instances") and m["key"] not in (model, _OURS.get("model")) and (m.get("size_bytes") or 0) > big]


def _split(cfg, row, comfy):
    """Load a mixture-of-experts model beside what ComfyUI keeps of the card after a picture, its experts in ordinary memory: the
    loaded copy's id, or None when the usual way is the better one or this one does not work."""
    if not EXPERTS.search(f"{row['key']} {row.get('params_string') or ''}") or not gpu.left_behind(comfy):
        return None
    try:
        return lmstudio_link.load(eyes._url(cfg), row["key"], CONTEXT_LENGTH, eyes.LOAD_TIMEOUT)
    except lmstudio_link.LinkError as error:
        print(f"{row['key']} is loaded the slower way: {error}", file=sys.stderr)
        return None


def _instance(cfg, row, comfy, cancel):
    """The id of a loaded copy of the model: the one that is loaded, else one loaded now, with the GPU to itself."""
    model = row["key"]
    loaded = row.get("loaded_instances") or []
    if loaded:
        return loaded[0]["id"]
    if _OURS:
        release()                                               # another model of ours, or this one after it was unloaded in LM Studio
    gpu.claim(("lmstudio", model), release=release, comfy=comfy, cancel=cancel)
    beat(cancel, f"loading {row.get('display_name') or model} in LM Studio")
    try:
        instance = _split(cfg, row, comfy) or eyes._call(cfg, "/api/v1/models/load", {"model": model, "context_length": CONTEXT_LENGTH},
                                                         timeout=eyes.LOAD_TIMEOUT).get("instance_id", model)
    except ComfyError:
        gpu.drop(("lmstudio", model))
        raise
    with _LOCK:
        _OURS.update(cfg=cfg, model=model, instance=instance)
    return instance


def _stream(cfg, body, cancel):
    """The text of one answer. It is read as it is written, so that a cancelled job stops the model at once."""
    request = urllib.request.Request(eyes._url(cfg) + "/v1/chat/completions", json.dumps({**body, "stream": True}).encode(),
                                     {"Content-Type": "application/json"})
    text = []
    try:
        with urllib.request.urlopen(request, timeout=ANSWER_TIMEOUT) as reply:
            for raw in reply:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                beat(cancel, "writing")
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                piece = json.loads(line[5:])
                if piece.get("error"):
                    problem = piece["error"]
                    raise WriterError(f"LM Studio stopped: {str(problem.get('message') if isinstance(problem, dict) else problem)[:300]}")
                text.append(((piece.get("choices") or [{}])[0].get("delta") or {}).get("content") or "")
    except urllib.error.HTTPError as e:
        raise WriterError(f"LM Studio refused the request: {e.read().decode('utf-8', 'replace')[:300]}") from None
    except (urllib.error.URLError, OSError, ValueError):
        raise WriterError("LM Studio stopped answering in the middle of writing") from None
    return "".join(text)


class Session:
    """One model, ready to answer. `ask` returns the answer's JSON object ({} when it was none)."""

    def __init__(self, cfg, row, instance, cancel):
        self.cfg, self.key, self.instance, self.cancel = cfg, row["key"], instance, cancel
        options = ((row.get("capabilities") or {}).get("reasoning") or {}).get("allowed_options") or []
        self.quiet = {"reasoning_effort": "none"} if "off" in options else {}      # thinking first makes these short texts slower, not better

    def ask(self, system, user, properties, temperature=0.8):
        schema = {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}
        text = _stream(self.cfg, {
            "model": self.instance, "temperature": temperature, "max_tokens": 2500 if self.quiet else 6000, **self.quiet,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}}, self.cancel)
        match = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", text, flags=re.S), re.S)
        try:
            answer = json.loads(match.group(0))
        except (AttributeError, ValueError):
            return {}
        return answer if isinstance(answer, dict) else {}


def _with_model(cfg, wanted, comfy, cancel, work):
    """work(session) with the model loaded, nothing else on the GPU meanwhile."""
    try:
        rows = _text_models(cfg)
        model = pick(cfg, rows, wanted)
        if model is None:
            raise WriterError("Writing needs a text model in LM Studio: download " + SUGGESTED[0] + ", or choose one of yours under Models & options")
        row = next(m for m in rows if m["key"] == model)
        others = _in_the_way(rows, model) if gpu.GATE.strict and not row.get("loaded_instances") else []
        if others:
            raise WriterError(f"LM Studio has {', '.join(others)} loaded, and only one model fits on the GPU at a time. Unload it in LM Studio, "
                              "or choose it under Models & options to write with it")

        def run():
            session = Session(cfg, row, _instance(cfg, row, comfy, cancel), cancel)
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            try:
                return work(session)
            finally:
                _CHECKED.clear()                                # (what is loaded has changed)
                if not gpu.GATE.strict:
                    release()                                   # no gate makes room for a picture then
        if comfy is None:
            return run()
        with comfy.operation_lock.hold(cancel):
            return run()
    finally:
        beat(cancel)


# ---- what is asked, and what is taken ---------------------------------------------------------------------------------
def clean_line(text):
    """A line as it is kept, or None for one that is no line: a label, a piece of the layout, a stage direction, or far too long."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) > 1 and text[0] in "\"“'‘" and text[-1] in "\"”'’":
        text = text[1:-1].strip()
    if not re.search(r"\w", text) or len(text) > MAX_CHARS or len(text.split()) < 2 or LABEL.match(text) or re.search(r"[\[\]{}<>*_`|\\]", text):
        return None
    return text


def about(npc, data):
    """The character as the model is told of them: only what the sheet says."""
    profile = npc.get("profile") or {}
    setting = data["settings"].get(npc.get("setting")) or {}
    sheet = {key: profile[key] for key in SHEET_KEYS if profile.get(key) not in (None, "", [])}
    out = [f"World: {setting.get('label') or npc.get('setting')}. {setting.get('blurb') or ''}".strip()]
    if npc.get("freeform"):
        out.append("Described as: " + str((npc.get("appearance") or {}).get("extra") or "").strip())
    return "\n".join(out) + "\nCharacter sheet:\n" + json.dumps(sheet, ensure_ascii=False, indent=1)


def _layout(keys):
    return "Answer with one JSON object and nothing else: {" + ", ".join(f'"{key}": "..."' for key in keys) + "}"


def _slot(maximum):
    return {"type": "string", "minLength": 3, "maxLength": maximum}


def write_dialogue(session, npc, data):
    """A dialogue pack in the character's own voice, PER_CATEGORY lines a category (fewer where the model gave no good ones)."""
    system = LINE_RULES + " ".join(f"{category}: {brief}." for category, brief in BRIEFS.items()) + " "
    who, lines = about(npc, data), {}
    for _try in range(2):
        todo = [slot for slot in SLOTS if slot not in lines]
        if not todo:
            break
        asked = who if not lines else who + "\nLines they already have:\n" + "\n".join(lines.values())
        answer = session.ask(system + _layout(todo), asked, {slot: _slot(MAX_CHARS) for slot in todo})
        for slot in todo:
            text = clean_line(answer.get(slot))
            if text and text.casefold() not in {line.casefold() for line in lines.values()}:
                lines[slot] = text
    rows = {category: [{"id": slot, "text": lines[slot]} for slot in SLOTS if slot in lines and slot.rsplit("_", 1)[0] == category]
            for category in CATEGORIES}
    empty = [category for category in CATEGORIES if not rows[category]]
    if empty:
        raise WriterError(f"{session.key} wrote no usable lines for: {', '.join(empty)}. The dialogue was left as it was: try again, or choose another model")
    profile = npc.get("profile") or {}
    return {"version": 1, "generator": "npcforge-local-model", "models": [short(session.key)], "created": now(), "npc_id": npc.get("id"),
            "voice": {"speech": profile.get("speech", ""), "demeanor": profile.get("demeanor", "")}, "lines": rows}


def write_line(session, npc, data, category, text, others):
    """Another line to say instead of `text`, unlike it and unlike the `others` the character has."""
    system = LINE_RULES + f"Write one line, {BRIEFS[category]}. " + _layout(["line"])
    taken = [text, *others]
    asked = about(npc, data) + "\nLines they already have, so say something else and do not repeat what these tell:\n" + "\n".join(taken)
    for _try in range(2):
        line = clean_line(session.ask(system, asked, {"line": _slot(MAX_CHARS)}, temperature=1.0).get("line"))
        if line and line.casefold() not in {t.casefold() for t in taken}:
            return line
    raise WriterError(f"{session.key} wrote no usable line. The line was left as it was: try again, or choose another model")


def _said(description, words):
    """Whether the description itself says `words` ("halfling", "Sera Brightwood"), so that a made-up one is never taken for a fact."""
    words = str(words or "").strip()
    return bool(words) and re.search(r"(?<!\w)" + re.escape(words) + r"(?!\w)", description, re.I) is not None


def _brief(value, limit):
    """One field of the sheet as it is kept: on one line, without a list's dash in front, and cut between words when it is too long."""
    text = re.sub(r"^[\s\-–—•*]+", "", re.sub(r"\s+", " ", str(value or ""))).strip()
    return text if len(text) <= limit else text[:limit + 1].rsplit(" ", 1)[0][:limit].strip(" ,;")


def write_sheet(session, npc, data):
    """{field: value} for what a described character's sheet leaves open. What the description says is kept, the rest is made up to
    fit it. The looks are not touched: the description itself is what the pictures are drawn from."""
    profile, description = npc.get("profile") or {}, str((npc.get("appearance") or {}).get("extra") or "").strip()
    setting = data["settings"].get(npc.get("setting")) or {}
    origin = "race" if "races" in setting else "heritage"
    want = [key for key in BLANKS if not profile.get(key)]
    grown = npc.get("adult") is True or setting.get("_extension_adult")
    lowest = max(roll.ADULT_AGE if grown else 1, int(setting.get("min_age") or 1))
    text = {"type": "string"}
    properties = {"name": text, origin: text, "age": {"type": "integer", "minimum": lowest, "maximum": 110}}
    for key in want:
        properties[key] = ({"type": "array", "items": _slot(100), "minItems": 3 if key == "personality" else 2, "maxItems": 3 if key == "personality" else 2}
                           if key in ("personality", "hobbies") else _slot(LIMITS[key]))
    system = (
        "You fill in a character sheet for a game from a short description. Keep every fact the description gives. Make up the rest so that "
        "it fits the description and the world, plainly and specifically. "
        f"name: the character's name only if the description says one, otherwise an empty text. {origin}: only if the description says one, otherwise an empty text. "
        "age: what the description says or suggests, and an adult's when it says nothing about it. occupation: a few words, in lower case. personality: three traits of one or two words. "
        "hobbies: two, such as 'mending nets'. quirk: one habit, such as 'humming while working'. goal: what they want most in life, such as 'opening a tavern'. "
        "peeve: one small thing that annoys them. speech: how they talk. demeanor: how they come across. "
        "bio: two or three sentences about their life, in the third person. Use the name and the pronouns of the sheet. "
        "Answer with one JSON object and nothing else, with the keys: " + ", ".join(properties) + ".")
    answer = session.ask(system, about(npc, data), properties, temperature=0.7)
    out = {}
    for key in want:
        value = answer.get(key)
        if key in ("personality", "hobbies"):
            value = [item for item in (_brief(v, 100) for v in (value if isinstance(value, list) else [])) if item]
        else:
            value = _brief(value, LIMITS[key])
            value = value if key == "bio" else value.rstrip(".")
        if value:
            out[key] = value
    if not out and want:
        raise WriterError(f"{session.key} did not fill in the sheet: try again, or choose another model")
    if not profile.get(origin) and _said(description, answer.get(origin)):
        table = setting["races"] if origin == "race" else data["common"]["heritages"]
        listed = roll.find_id(table, answer[origin])
        if listed or origin == "heritage":                       # (the sheet offers only the races its world has)
            out[origin] = table[listed]["label"] if listed else _brief(answer[origin], 60)
    if profile.get("age_source") == "rolled" and isinstance(answer.get("age"), int) and lowest <= answer["age"] <= 110:
        out["age"] = answer["age"]
    name = _brief(answer.get("name"), 80)
    if _said(description, name) and name[:1].isupper():
        out["first_name"], _, out["last_name"] = name.partition(" ")
    if out:
        out["text_models"] = sorted({*(profile.get("text_models") or []), short(session.key)})
    return out


# ---- the job steps (npcgen/jobs.py) -------------------------------------------------------------------------------------
def steps(kind, key=None):
    label = {"write_dialogue": "Write the dialogue", "write_line": "Write another line", "write_sheet": "Fill in the sheet"}[kind]
    return [{"kind": kind, "key": key, "label": label, "status": "pending", "error": None}]


def find_line(npc, line_id):
    """(category, the line) of a saved character's dialogue, or (None, None)."""
    for category, rows in ((npc.get("dialogue") or {}).get("lines") or {}).items():
        for row in rows:
            if row.get("id") == line_id:
                return category, row
    return None, None


CHANGED = "The dialogue was changed while this was being written, so the new text was not used. Ask again to replace it."


def _run_dialogue(jobs, job, step, request, session, data):
    npc = jobs.lib.get(job.npc_id)
    was = (npc.get("dialogue") or {}).get("lines")
    pack = write_dialogue(session, npc, data)

    def apply(record):
        if (record.get("dialogue") or {}).get("lines") != was:
            raise WriterError(CHANGED)
        record["dialogue"] = pack
    jobs.lib.update(job.npc_id, apply)


def _run_line(jobs, job, step, request, session, data):
    npc = jobs.lib.get(job.npc_id)
    category, row = find_line(npc, step["key"])
    if row is None:
        raise WriterError("That line is not in the dialogue any more")
    others = [r["text"] for rows in npc["dialogue"]["lines"].values() for r in rows if r["id"] != step["key"]]
    text = write_line(session, npc, data, category, row["text"], others)

    def apply(record):
        _category, saved = find_line(record, step["key"])
        if saved is None or saved["text"] != row["text"]:
            raise WriterError(CHANGED)
        saved["text"] = text
        record["dialogue"]["models"] = sorted({*(record["dialogue"].get("models") or []), short(session.key)})
    jobs.lib.update(job.npc_id, apply)


def _run_sheet(jobs, job, step, request, session, data):
    step["result"] = write_sheet(session, request["npc"], data)          # (the page puts it in the open sheet: it may not be saved yet)


RUNNERS = {"write_dialogue": _run_dialogue, "write_line": _run_line, "write_sheet": _run_sheet}


def run(jobs, job, step):
    request, data = job.options.get("writing") or {}, roll.load_data()
    _with_model(jobs.cfg, request.get("model"), jobs.comfy, job.cancel,
                lambda session: RUNNERS[step["kind"]](jobs, job, step, request, session, data))
