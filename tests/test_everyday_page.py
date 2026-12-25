"""Everyday use of the page: a save that keeps what is typed after it and what another tab saved, the Library's ticks, "Select
all" and sorting, which jobs the queue still shows, and links, Back and Forward. The rules run under node; the whole of it, in
Chrome."""
import copy
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

from npcgen import service

WEB = Path(__file__).resolve().parent.parent / "web"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

STUBS = r"""
import assert from 'node:assert/strict';
const kept = {};
globalThis.document = { createElement: () => ({}) };
globalThis.window = { Facets: { TRAITS: [] } };
globalThis.localStorage = { getItem: k => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; } };
globalThis.matchMedia = () => ({ matches: false, addEventListener: () => {} });
const load = name => import(process.env.WEB + '/' + name);
const { S } = await load('core.js');
"""


def node(script):
    result = subprocess.run(["node", "--input-type=module", "-e", STUBS + script], capture_output=True, text=True, timeout=30,
                            encoding="utf-8", env={**os.environ, "WEB": WEB.as_uri()})
    assert result.returncode == 0, result.stderr


@needs_node
def test_an_address_names_a_tab_or_a_character_and_nothing_else():
    node(r"""
    const { parseRoute, routeOf, pageTitle } = await load('route.js');
    for (const view of ['create', 'library', 'items', 'creatures', 'voices', 'scenes']) {
      assert.equal(routeOf({ view }), `#/${view}`); assert.deepEqual(parseRoute(`#/${view}`), { view, id: null });
    }
    const open = { view: 'create', draft: { id: 'ada-vale-1a2b3c' } };
    assert.equal(routeOf(open), '#/character/ada-vale-1a2b3c');
    assert.deepEqual(parseRoute(routeOf(open)), { view: 'create', id: 'ada-vale-1a2b3c' });
    assert.equal(routeOf({ view: 'create', draft: {} }), '#/create');                 // not saved yet: nothing to name
    assert.equal(routeOf({ ...open, view: 'library' }), '#/library');
    for (const other of ['', '#', '#/', '#setup-comfyui', '#/toString', '#/library/x', '#/character', '#/character/', '#/character/../x', '#/character/A b', null])
      assert.equal(parseRoute(other), null, String(other));
    assert.equal(pageTitle({ view: 'voices' }), 'Voice Designer · NPC Forge'); assert.equal(pageTitle(open, 'Ada Vale'), 'Ada Vale · NPC Forge');
    """)


@needs_node
def test_the_queue_forgets_old_jobs_that_ended_well_but_not_failures():
    node(r"""
    const { inQueue, waitingLabel } = await load('queue-view.js');
    const now = Date.parse('2026-12-24T12:00:00');
    const job = (status, finished_at, id = 'a') => ({ id, status, finished_at, created: '2026-11-01T10:00:00', steps: [] });
    const shown = (row, dismissed = []) => inQueue(row, new Set(dismissed), now);
    assert.equal(shown(job('done', '2026-12-24T09:00:00')), true); assert.equal(shown(job('done', '2026-12-10T09:00:00')), false);
    assert.equal(shown(job('cancelled', null)), false);                               // (cancelled before it started: only `created`)
    assert.equal(shown(job('error', '2026-11-02T09:00:00')), true);                   // a failure waits for an answer...
    assert.equal(shown(job('error', '2026-11-02T09:00:00'), ['a']), false);           // ...until it is dismissed
    assert.equal(shown(job('running', null), ['a']), true); assert.equal(shown(job('queued', null), ['a']), true);   // tried again
    assert.equal(waitingLabel({ steps: [{ status: 'pending' }] }), 'Waiting');
    assert.equal(waitingLabel({ steps: [{ status: 'done' }, { status: 'pending', detail: 'waiting for ComfyUI: start it' }] }), 'Waiting for ComfyUI: start it');
    """)


@needs_node
def test_the_library_can_be_sorted():
    node(r"""
    const { SORTS } = await load('library-view.js');
    const rows = [{ id: 'a', name: 'Zed', age: 30, created: '2026-01-01', updated: '2026-03-01' }, { id: 'b', name: 'ada 10', age: 60, created: '2026-02-01', updated: '2026-02-01' },
      { id: 'c', name: 'Ada 9', age: null, created: '2026-01-15', updated: '2026-02-15' }, { id: 'd', name: '', age: 18, updated: '2026-02-20' }];
    const order = id => [...rows].sort(SORTS.find(s => s.id === id).compare).map(r => r.id).join('');
    assert.deepEqual(['changed', 'made', 'name', 'young', 'old'].map(order), ['adcb', 'bcad', 'dcba', 'dabc', 'badc']);
    """)


@needs_node
def test_a_save_says_what_it_started_from_and_asks_only_about_a_real_clash():
    node(r"""
    const { rememberSaved, saveSheet, saveLines } = await load('unsaved.js');
    const sent = []; let answers = [];
    globalThis.fetch = async (path, options) => { sent.push(JSON.parse(options.body)); const [status, data] = answers.shift(); return { ok: status < 400, status, json: async () => data }; };
    const npc = { id: 'ada-1', setting: 'modern', style: 'pixel', profile: { goal: 'old' }, appearance: {}, dialogue: { lines: { greeting: ['Hi'] } } };
    S.draft = npc; rememberSaved(); npc.profile.goal = 'mine'; npc.dialogue.lines.greeting[0] = 'Hello';
    const asked = [], ask = answer => question => { asked.push(question); return answer; };
    answers = [[200, { ok: 1 }]];
    assert.deepEqual(await saveSheet(npc, ask(true)), { ok: 1 }); assert.equal(asked.length, 0);
    assert.equal(sent[0].was.profile.goal, 'old'); assert.equal(sent[0].profile.goal, 'mine'); assert.equal(sent[0].keep_mine, undefined);
    answers = [[409, { error: 'Changed somewhere else: goal.' }]];
    await assert.rejects(saveSheet(npc, ask(false)), /goal\. Nothing was saved/); assert.match(asked[0], /goal\. Save yours over it\?/);
    answers = [[409, { error: 'Changed.' }], [200, { ok: 2 }]];
    assert.deepEqual(await saveLines(npc, ask(true)), { ok: 2 });
    assert.deepEqual([sent.at(-2).keep_mine, sent.at(-1).keep_mine, sent.at(-1).was.greeting[0]], [undefined, true, 'Hi']);
    answers = [[500, { error: 'Broken' }]];
    await assert.rejects(saveSheet(npc, () => assert.fail('asked')), /^Error: Broken$/);
    """)


SHEET = {"setting": "modern", "style": "pixel", "freeform": False, "morphology": "bipedal",
         "profile": {"goal": "a", "quirk": "a", "age": 30, "age_source": "rolled"}, "appearance": {"hair": "red"}}


def edited(base=SHEET, **changes):
    out = copy.deepcopy(base)
    for path, value in changes.items():
        part, _, key = path.partition("__")
        if not key:
            out[part] = value
        elif value is None:
            out[part].pop(key)
        else:
            out[part][key] = value
    return out


@pytest.mark.parametrize("theirs, mine, merged, clashes", [
    ({}, {"profile__goal": "mine"}, {"profile__goal": "mine"}, []),                                   # nobody else was here
    ({"profile__goal": "theirs"}, {}, {"profile__goal": "theirs"}, []),
    ({"profile__quirk": "theirs", "style": "cartoon"}, {"profile__goal": "mine", "appearance__hair": "blue"},
     {"profile__quirk": "theirs", "style": "cartoon", "profile__goal": "mine", "appearance__hair": "blue"}, []),
    ({"profile__goal": "same"}, {"profile__goal": "same"}, {"profile__goal": "same"}, []),
    ({"profile__goal": "theirs", "style": "cartoon"}, {"profile__goal": "mine", "style": "photoreal"}, {"profile__goal": "mine", "style": "photoreal"}, ["style", "goal"]),
    ({"profile__age": 40, "profile__age_source": None}, {"profile__goal": "mine"},                    # a field they took away stays away
     {"profile__age": 40, "profile__age_source": None, "profile__goal": "mine"}, []),
])
def test_two_edits_of_one_character_are_put_together(theirs, mine, merged, clashes):
    was = copy.deepcopy(SHEET)
    assert service.merge_edit(edited(**theirs), was, edited(**mine)) == (edited(**merged), clashes)
    assert was == SHEET


def test_a_record_from_before_a_field_existed_can_be_saved():
    """The editor fills in what an older record lacks, which is not a change someone else made. (It was taken for one, and every
    save of such a character answered 404.)"""
    old = {k: v for k, v in SHEET.items() if k != "morphology"}
    was = {**SHEET, "morphology": None}
    assert service.merge_edit(old, was, edited(profile__goal="mine")) == (edited(profile__goal="mine"), [])


PROBE = r"""<script>(async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const until = async (what, test, ms = 20000) => {
    const end = Date.now() + ms;
    for (;;) { const got = await test(); if (got) return got; if (Date.now() > end) throw new Error('timed out waiting for ' + what); await sleep(30); }
  };
  const r = JSON.parse(sessionStorage.getItem('probe') || '{"load":0}');
  r.load += 1;
  const asked = []; let answer = true;
  window.confirm = question => { asked.push(question); return answer; };
  const questions = () => asked.splice(0);
  const $ = q => document.querySelector(q), all = q => [...document.querySelectorAll(q)];
  const tab = name => all('button.tab').find(b => b.textContent.startsWith(name));
  const button = name => all('#view button').find(b => b.textContent.trim() === name);
  const title = () => $('#sheet-title')?.textContent;
  const badge = () => $('#sheet-meta')?.textContent || '';
  const field = key => $('#f-profile-' + key);
  const type = (key, value) => { field(key).value = value; field(key).dispatchEvent(new Event('input', { bubbles: true })); };
  const read = async id => (await fetch('/api/npcs/' + id)).json();
  const save = async () => { button('Save').click(); await until('the save', () => badge().includes('Saved')); };
  const elsewhere = async (id, key, value) => {            // another tab, or an agent, saves the same character
    const npc = await read(id); npc.profile[key] = value;
    await fetch('/api/npcs/' + id, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(npc) });
  };
  const names = () => all('.npc-card .name').map(a => a.textContent);
  const card = name => all('.npc-card').find(c => c.querySelector('.name').textContent === name);
  const reload = () => { sessionStorage.setItem('probe', JSON.stringify(r)); location.reload(); };
  try {
    await until('the page', () => $('#sidebar') || $('.library'), 60000);          // (a busy computer starts Chrome slowly)
    if (r.load === 1) {
      await until('the address', () => location.hash === '#/create');
      // A new character: what is typed after its first Save is saved by the next one
      button('Roll NPC').click(); await until('a character', title);
      button('Edit sheet').click(); await until('the sheet', () => field('goal'));
      type('first_name', 'Aaron'); type('goal', 'first'); await save();
      r.id = location.hash.replace('#/character/', ''); r.title = document.title;
      type('goal', 'second'); r.afterType = badge(); await save();
      r.second = (await read(r.id)).profile.goal;
      // Another tab changed another field: both changes are kept. The same field: it asks
      await elsewhere(r.id, 'quirk', 'theirs'); type('goal', 'third'); await save();
      r.both = [(await read(r.id)).profile, field('quirk').value].map(p => p.goal ? [p.goal, p.quirk] : p); r.askedForBoth = questions();
      await elsewhere(r.id, 'goal', 'theirs'); type('goal', 'fourth'); answer = false;
      button('Save').click(); await until('the question', () => asked.length); await sleep(300);
      r.clash = questions(); r.afterNo = [(await read(r.id)).profile.goal, field('goal').value, badge().includes('Unsaved')];
      answer = true; await save(); r.afterYes = (await read(r.id)).profile.goal; questions();

      // The Library: a tick changes only its card, and keeps the keyboard
      tab('Library').click(); await until('the cards', () => names().length === 4); await sleep(500);
      r.address = [location.hash, document.title];
      const first = card('Bea Test'), grid = $('.lib-grid'), box = first.querySelector('.pick');
      box.focus(); box.click(); await sleep(50);
      r.tick = [card('Bea Test') === first, $('.lib-grid') === grid, document.activeElement === box, first.classList.contains('sel'), !!button('Export 1 selected')];
      const search = $('.lib-bar input[type=text]'); search.value = 'map seller'; search.dispatchEvent(new Event('input', { bubbles: true }));
      await until('the search', () => names().length === 3);
      button('Select all 3').click(); r.selectAll = [all('.pick').filter(p => p.checked).length, !!button('Export 3 selected'), document.activeElement.id];
      button('Select none').click(); r.selectNone = [all('.pick').filter(p => p.checked).length, button('Export selected').disabled];
      const order = $('select[aria-label="Sort the library"]'); order.value = 'name'; order.dispatchEvent(new Event('change', { bubbles: true }));
      r.sorted = names();

      // Links, Back and Forward
      const link = card('Bea Test').querySelector('a'); r.link = link.getAttribute('href') === '#/character/' + card('Bea Test').dataset.id;
      scrollTo(0, 60); link.click(); await until('Bea', () => title() === 'Bea Test'); r.opened = [location.hash === link.getAttribute('href'), document.title, scrollY];
      history.back(); await until('the Library again', () => $('.library')); await sleep(400); r.back = [location.hash, names().length, scrollY];
      history.forward(); await until('Bea again', () => title() === 'Bea Test');
      if (!field('goal')) button('Edit sheet').click();
      await until('the sheet', () => field('goal')); type('goal', 'unsaved');
      history.back(); await until('the Library', () => $('.library')); r.backKeepsWork = questions();       // nothing is lost by looking elsewhere
      answer = false; history.go(-1); await until('a question', () => asked.length); await sleep(400);      // back to Aaron would lose it
      r.backAsks = [questions().length, location.hash]; answer = true;
      tab('Create').click(); r.stillThere = [field('goal').value, location.hash.includes('/character/bea')];

      // The queue: the old job that ended well is gone, the one that failed is there until it is dismissed
      $('#queueToggle').hidden || $('#queueToggle').click();
      r.queue = all('.job .name').map(b => b.textContent.trim());
      $('.job [title="Dismiss"]').click(); r.dismissed = $('#queue').hidden;
      await save();
      // With ComfyUI closed, a job waits, and says so
      button('Generate').click();
      r.waiting = await until('the job to wait', () => all('.job .cap').map(c => c.textContent).find(t => t.startsWith('Waiting for ComfyUI')));
      r.toast = $('#toasts').textContent;
      return reload();
    }
    await until('Bea after a reload', () => title() === 'Bea Test');
    await sleep(200);
    r.reloaded = [location.hash.includes('/character/bea'), all('.job.error').length, all('.job.queued').length];
    location.hash = '#/character/nobody-000000'; await until('a message', () => $('#toasts').textContent); await sleep(200);
    r.nobody = [title(), location.hash.includes('/character/bea')];
  } catch (error) { r.error = `load ${r.load}: ` + String(error && error.stack || error); }
  fetch('/__test_everyday/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


@pytest.mark.usefixtures("page_start")
def test_in_chrome_the_everyday_things_work(tmp_path, monkeypatch):
    from test_walk_page import _chrome
    chrome = _chrome()
    if not chrome:
        pytest.skip("Chrome is not installed")
    import server
    from npcgen.api import serving
    from npcgen.config import DEFAULTS

    monkeypatch.setenv("FELS_SUITE_DIR", str(tmp_path / "suite"))
    seen, done = {}, threading.Event()
    static_response = serving.static_response

    def with_probe(path):
        if path.startswith("/__test_everyday/"):
            seen.update(json.loads(urllib.parse.unquote(path[len("/__test_everyday/"):])))
            done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", PROBE.encode() + b"</body>", 1)
        return response

    monkeypatch.setattr(serving, "static_response", with_probe)
    library = tmp_path / "library"
    library.mkdir()
    old = {"npc_id": "gone-000000", "options": {}, "created": "2026-11-01T10:00:00", "finished": "2026-11-01T10:05:00"}
    step = {"kind": "portrait", "key": None, "label": "Portrait", "error": None}
    (library / ".npcforge-jobs.json").write_text(json.dumps([
        {**old, "id": "aaaaaaaaaa", "npc_name": "Old Done", "status": "done", "steps": [{**step, "status": "done"}]},
        {**old, "id": "bbbbbbbbbb", "npc_name": "Old Failed", "status": "error", "error": "x", "steps": [{**step, "status": "error", "error": "x"}]},
    ]), "utf-8")
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(library_path=library, comfy_url="http://127.0.0.1:9")
    app = server.App(cfg)
    for name, age in (("Cy", 40), ("Bea", 30), ("Dov", 20)):
        app.lib.create({"setting": "modern", "style": "semi_real", "seed": 5, "freeform": False,
                        "profile": {"first_name": name, "last_name": "Test", "age": age, "gender": "male", "occupation": "map seller"},
                        "appearance": {"outfit": "a green shirt", "hair": "grey short hair"}})
    httpd = server.create_server(("127.0.0.1", 0), app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1600,700", f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=errors)
            try:
                deadline = time.monotonic() + 150
                while browser.poll() is None and time.monotonic() < deadline and not done.wait(0.25):
                    pass
            finally:
                browser.kill()
                browser.wait(timeout=10)
        assert done.is_set(), "Chrome sent nothing back.\n" + log_path.read_text("utf-8", errors="replace")[-2000:]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        app.jobs.close()
    assert "error" not in seen, seen["error"] + " " + json.dumps(seen)

    # what is typed after a first Save was written to a character nobody looked at any more, and lost
    assert "Unsaved changes" in seen["afterType"] and seen["second"] == "second"
    assert seen["id"].startswith("aaron-") and seen["title"].startswith("Aaron ")
    assert seen["both"] == [["third", "theirs"], "theirs"] and seen["askedForBoth"] == []
    assert len(seen["clash"]) == 1 and "in the same place: goal" in seen["clash"][0]
    assert seen["afterNo"] == ["theirs", "fourth", True] and seen["afterYes"] == "fourth"
    # the Library
    assert seen["address"] == ["#/library", "Library · NPC Forge"]
    assert seen["tick"] == [True] * 5
    assert seen["selectAll"] == [3, True, "selectAll"] and seen["selectNone"] == [0, True]
    assert seen["sorted"] == ["Bea Test", "Cy Test", "Dov Test"]
    # links, Back and Forward
    assert seen["link"] is True and seen["opened"] == [True, "Bea Test · NPC Forge", 0] and seen["back"] == ["#/library", 3, 60]
    assert seen["backKeepsWork"] == [] and seen["backAsks"] == [1, "#/library"] and seen["stillThere"] == ["unsaved", True]
    # the queue
    assert seen["queue"] == ["Old Failed"] and seen["dismissed"] is True
    assert "start it and this goes on by itself" in seen["waiting"] and "ComfyUI is closed" in seen["toast"]
    assert seen["reloaded"] == [True, 0, 1]                      # the dismissed one stays away over a reload
    assert seen["nobody"] == ["Bea Test", True]                  # an address of nobody changes nothing
