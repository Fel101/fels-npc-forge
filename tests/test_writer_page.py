"""Writing with a local model, seen from the page (web/writer.js): what of an answer goes on the sheet and what never does, under
node; and in Chrome, Describe filling itself in, the dialogue buttons, and that nothing typed meanwhile is lost."""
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
from test_writer import GEMMA, QWEN, good_answer, good_line, studio  # noqa: F401  (studio is a fixture)

WEB = Path(__file__).resolve().parent.parent / "web"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

STUBS = r"""
import assert from 'node:assert/strict';
globalThis.document = { createElement: () => ({}) };
globalThis.window = {};
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const { fillBlanks, writtenText } = await import(process.env.WEB + '/writer.js');
const npc = profile => ({ freeform: true, appearance: { extra: 'a keeper' }, profile: { first_name: 'Patrick', last_name: 'Walsh', age: 33, age_source: 'rolled',
  occupation: '', personality: [], hobbies: [], quirk: '', goal: '', peeve: '', speech: '', demeanor: '', bio: '', race: '', heritage: '', ...profile } });
const was = { first_name: 'Patrick', last_name: 'Walsh', age: 33 };
const answer = { occupation: 'lighthouse keeper', personality: ['stubborn', 'kind'], goal: 'seeing the sea freeze', age: 64, text_models: ['qwen4-35b-a3b'] };
"""


def node(script):
    result = subprocess.run(["node", "--input-type=module", "-e", STUBS + script], capture_output=True, text=True, timeout=30,
                            encoding="utf-8", env={**os.environ, "WEB": WEB.as_uri()})
    assert result.returncode == 0, result.stderr


@needs_node
def test_only_blank_fields_are_filled_and_never_a_locked_or_edited_one():
    node(r"""
    const one = npc({ goal: 'mine' });
    assert.deepEqual(fillBlanks(one, answer, was), ['profile.occupation', 'profile.personality', 'profile.age']);
    assert.deepEqual([one.profile.goal, one.profile.occupation, one.profile.age, one.profile.age_source, one.profile.first_name], ['mine', 'lighthouse keeper', 64, undefined, 'Patrick']);
    assert.deepEqual(one.profile.text_models, ['qwen4-35b-a3b']); assert.deepEqual(one.appearance, { extra: 'a keeper' });
    const kept = npc({});                                   // emptied by hand, or behind a padlock: it stays empty
    assert.deepEqual(fillBlanks(kept, answer, was, path => path !== 'profile.goal'), ['profile.goal']);
    assert.deepEqual([kept.profile.occupation, kept.profile.age], ['', 33]);
    const nothing = npc({}); assert.deepEqual(fillBlanks(nothing, {}, was), []); assert.ok(!('text_models' in nothing.profile));
    """)


@needs_node
def test_a_name_and_an_age_give_way_only_while_they_are_the_rolled_ones():
    node(r"""
    const named = { ...answer, first_name: 'Grum', last_name: '' };
    const rolled = npc({}); fillBlanks(rolled, named, was);
    assert.deepEqual([rolled.profile.first_name, rolled.profile.last_name], ['Grum', '']);
    const typed = npc({ first_name: 'Otto', age: 50 }); fillBlanks(typed, named, was);
    assert.deepEqual([typed.profile.first_name, typed.profile.last_name, typed.profile.age], ['Otto', 'Walsh', 50]);
    const chosen = npc({ age_source: 'chosen' }); fillBlanks(chosen, named, was); assert.equal(chosen.profile.age, 33);
    assert.equal(writtenText({ npc_name: 'Grum', steps: [{ kind: 'write_dialogue' }] }), "Grum's dialogue is written");
    assert.equal(writtenText({ npc_name: 'Grum', steps: [{ kind: 'portrait' }] }), null);
    """)


PROBE = r"""<script>
(async () => {
  const r = JSON.parse(sessionStorage.getItem('probe') || '{}'); r.load = (r.load || 0) + 1;
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const $ = s => document.querySelector(s), all = s => [...document.querySelectorAll(s)];
  const until = async (what, test, ms = 25000) => { const end = Date.now() + ms;
    for (;;) { const got = test(); if (got) return got; if (Date.now() > end) throw new Error('timed out: ' + what); await sleep(20); } };
  const press = (label, root = document) => { const b = [...root.querySelectorAll('button')].find(b => b.textContent.trim() === label && !b.disabled);
    if (!b) throw new Error('no button ' + label); b.click(); };
  const field = key => $('#f-profile-' + key);
  const type = (box, value) => { box.focus(); box.value = value; box.dispatchEvent(new Event('input', { bubbles: true })); };
  const hold = on => fetch('/__test_writer/' + (on ? 'hold' : 'release'));
  const read = id => fetch('/api/npcs/' + id).then(x => x.json());
  const title = () => $('#sheet-title')?.textContent;
  const lines = () => all('#dialogueCard textarea').map(t => t.value);
  const status = () => $('#dialogueCard .hint')?.textContent || '';
  const create = async text => { const before = title(); type($('textarea[aria-label="Describe the character"]'), text); press('Create', $('.sticky-actions')); await until('a character', () => title() && title() !== before); };
  const asking = async () => { while (!(await fetch('/__test_writer/asked').then(x => x.json())).busy) await sleep(30); };
  const asked = []; window.confirm = text => { asked.push(text); return true; };
  try {
    await until('the page', () => $('#sidebar'), 60000);
    if (r.load === 1) {
      press('Describe');
      await until('the models', () => $('#sidebar').textContent.includes('a local model fills in the rest'));
      // Create answers at once; the blanks follow, except for what was typed or emptied meanwhile
      await hold(true); await create('a weathered lighthouse keeper in his sixties'); r.name = title();
      r.busy = $('#sheet-writing').textContent;
      press('Edit sheet'); await until('the sheet', () => field('goal')); r.blank = field('occupation').value;
      type(field('goal'), 'mine'); await asking(); await hold(false);
      await until('the job on the sheet', () => field('occupation').value);
      r.filled = [field('goal').value, document.activeElement === field('goal'), field('age').value, title() === r.name, $('#sheet-writing').textContent];
      press('Save', $('#sheet')); await until('the address', () => location.hash.includes('/character/')); r.id = location.hash.split('/').pop();

      // The dialogue: all of it, then one line of it beside an edit of another
      press('Dialogue', $('#profile-panel')); press('Write with local model');
      r.count = (await until('the lines', () => lines().length && lines())).length; r.by = status();
      type(all('#dialogueCard textarea')[0], 'My own greeting.');
      [...all('.dialogue-line')[1].querySelectorAll('button')].find(b => b.textContent === 'Rewrite').click();
      await until('another line', () => lines()[1] === 'Here is what I say for line.'); r.two = lines().slice(0, 3);
      const saved = await read(r.id); r.saved = saved.dialogue.lines.greeting.map(l => l.text); r.sheet = [saved.profile.goal, saved.profile.text_models, saved.appearance.extra];

      // What is typed while the model writes is not lost: the new lines wait until they are asked for
      await hold(true); press('Write with local model'); await asking(); r.while = status();
      type(all('#dialogueCard textarea')[2], 'typed meanwhile'); await hold(false);
      await until('the notice', () => $('#dialogueCard').textContent.includes('The new lines are ready')); r.notice = lines()[2];
      press('Show them'); r.shown = [lines()[0] !== 'My own greeting.', lines()[2] !== 'typed meanwhile', $('#dialogueCard').textContent.includes('The new lines are ready')];

      // Another model from the menu
      $('#settingsBtn').click(); const menu = await until('the menu', () => $('select[aria-label="Writing model"]'));
      r.menu = [...menu.querySelectorAll('optgroup')].map(g => [g.label, g.children.length]); r.auto = menu.options[0].textContent; r.licence = $('#settings').textContent.includes('Apache-2.0');
      menu.value = 'gemma-4-12b-it'; menu.dispatchEvent(new Event('change', { bubbles: true })); $('#settings').close();
      press('Write with local model'); await until('Gemma', () => status().includes('gemma-4-12b'));

      // When it fails the old lines stay, and the card is ready for another try
      const kept = lines(); await fetch('/__test_writer/bad'); press('Write with local model');
      await until('the failure', () => $('#toasts').textContent.includes('wrote no usable lines')); await sleep(100);
      r.failedDialogue = [status().includes('gemma-4-12b'), JSON.stringify(lines()) === JSON.stringify(kept), [...all('#dialogueCard button')].filter(b => ['Write with local model', 'Rewrite'].includes(b.textContent) && !b.disabled).length];
      await fetch('/__test_writer/good');

      // The character was saved and left before its sheet was ready: the library gets the rest
      await hold(true); await create('a baker with flour on her nose'); press('Save', $('#sheet')); await until('the second one', () => !location.hash.includes(r.id) && location.hash.includes('/character/'));
      r.second = location.hash.split('/').pop(); await asking(); location.hash = '#/character/' + r.id; await until('the first again', () => title() === r.name); await hold(false);
      for (let i = 0; i < 300 && !(r.left = (await read(r.second)).profile.occupation); i++) await sleep(50);

      // A reload in the middle: the unsaved character comes back and is filled in all the same
      await hold(true); await create('a ferryman who never learned to swim'); r.third = title(); await asking();
      sessionStorage.setItem('probe', JSON.stringify(r)); location.reload(); return;
    }
    await until('the unsaved one', () => title() === r.third); await hold(false);
    r.afterReload = press('Profile', $('#profile-panel')) || await until('its sheet', () => $('.profile-who')?.textContent.includes('Here is') && $('.profile-who').textContent);

    // It fails, and is tried again from the queue: the character is filled in after all
    await fetch('/__test_writer/bad'); await create('a clockmaker with one glass eye');
    await until('the failure', () => $('#toasts').textContent.includes('did not fill in the sheet')); await sleep(100); r.failed = $('#sheet-writing').textContent;
    await fetch('/__test_writer/good'); $('#queueToggle').hidden || $('#queueToggle').click(); press('Retry', $('#queue'));
    r.retried = await until('the second try', () => $('.profile-who')?.textContent.includes('Here is'));
    r.asked = asked;
  } catch (error) { r.error = `load ${r.load}: ` + String(error && error.stack || error); }
  fetch('/__test_writer/result/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


@pytest.mark.usefixtures("page_start")
def test_in_chrome_describe_fills_itself_in_and_the_dialogue_is_written(studio, tmp_path, monkeypatch):  # noqa: F811
    from test_walk_page import _chrome
    chrome = _chrome()
    if not chrome:
        pytest.skip("Chrome is not installed")
    import server
    from npcgen.api import serving
    from npcgen.config import DEFAULTS

    monkeypatch.setenv("FELS_SUITE_DIR", str(tmp_path / "suite"))
    seen, done, static_response = {}, threading.Event(), serving.static_response
    held_at = [0]

    def with_probe(path):
        if path.startswith("/__test_writer/"):
            what = path[len("/__test_writer/"):]
            if what == "hold":
                studio.hold, held_at[0] = threading.Event(), len(studio.asked)
            elif what == "release":
                studio.hold.set()
            elif what in ("bad", "good"):
                studio.answers = [good_answer if what == "good" else lambda body: "no"]
            elif what == "asked":
                return serving.Raw(json.dumps({"busy": len(studio.asked) > held_at[0]}).encode(), "application/json")
            else:
                seen.update(json.loads(urllib.parse.unquote(what[len("result/"):])))
                done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", PROBE.encode() + b"</body>", 1)
        return response

    monkeypatch.setattr(serving, "static_response", with_probe)
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9", **studio.cfg)
    app = server.App(cfg)
    httpd = server.create_server(("127.0.0.1", 0), app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1600,900", f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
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
        if studio.hold:
            studio.hold.set()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
        app.jobs.close()
    assert "error" not in seen, seen["error"] + " " + json.dumps(seen)

    assert "filling in the rest of the sheet" in seen["busy"].lower() and seen["blank"] == ""
    assert seen["filled"] == ["mine", True, "63", True, ""]                   # what was typed stays, and the cursor with it
    assert seen["count"] == 15 and seen["by"] == f"Written by {QWEN}"
    assert seen["two"] == ["My own greeting.", "Here is what I say for line.", good_line("greeting_3")] == seen["saved"]
    assert seen["sheet"] == ["mine", [QWEN], "a weathered lighthouse keeper in his sixties"]
    assert "is writing" in seen["while"] or "waits for its turn" in seen["while"]
    assert seen["notice"] == "typed meanwhile" and seen["shown"] == [True, True, False]
    assert seen["menu"] == [["Tried with NPC Forge", 2], ["Your other models", 2]] and seen["auto"].startswith("Automatic (QWEN4") and seen["licence"]
    assert studio.calls.count("load") == 2 and any(body["model"].startswith(GEMMA) for body in studio.asked)
    assert seen["left"] == good_line("occupation").rstrip(".")
    assert good_line("occupation").rstrip(".") in seen["afterReload"]
    assert seen["failedDialogue"] == [True, True, 16]
    assert seen["failed"] == "Fill in the blanks" and seen["retried"] is True
    assert seen["asked"] == []
