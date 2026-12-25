"""Work on the page that is not in the library yet (web/unsaved.js): when the page asks before it replaces a character, that a
reload brings it back, and that an answer which comes late never moves you to another tab. The rules run under node; the
whole of it, buttons and reloads, in Chrome."""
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

WEB = Path(__file__).resolve().parent.parent / "web"

RULES = r"""
import assert from 'node:assert/strict';
globalThis.document = { createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const unsaved = await import(process.env.VIEW);
const { S } = await import(process.env.VIEW.replace('unsaved.js', 'core.js'));
S.cfg = { settings: { modern: {} }, styles: { pixel: {} } };
const storage = () => { const kept = {}; return { kept, getItem: k => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; }, removeItem: k => { delete kept[k]; } }; };
const npc = id => ({ ...(id ? { id } : {}), setting: 'modern', style: 'pixel', seed: 4, freeform: false, morphology: 'bipedal',
  profile: { first_name: 'Ada', last_name: 'Vale' }, appearance: { hair: 'red' } });
const open = (draft, more = {}) => Object.assign(S, { draft, dirty: false, dialogueDirty: false, locks: new Set(), edited: new Set(), panelTab: 'profile' }, more);
const never = () => { throw new Error('asked the library'); };

// Nothing open, or nothing changed on a saved character: no question
open(null);
assert.equal(unsaved.replaceQuestion(), null); assert.equal(unsaved.replaceQuestion({ rolling: true }), null);
open(npc('ada-1'));
assert.equal(unsaved.replaceQuestion(), null); assert.equal(unsaved.replaceQuestion({ rolling: true }), null);
// A saved character with changes, or with dialogue edits
unsaved.markEdited('profile.goal');
assert.equal(S.dirty, true); assert.equal(S.edited.size, 0);
assert.match(unsaved.replaceQuestion({ rolling: true }), /unsaved changes. Roll/); assert.match(unsaved.replaceQuestion(), /unsaved changes. Open/);
open(npc('ada-1'), { dialogueDirty: true });
assert.match(unsaved.replaceQuestion({ rolling: true }), /unsaved changes/);
// A rolled one nobody touched: rolling on is what Roll again is for, opening another would lose it
open(npc());
assert.equal(unsaved.replaceQuestion({ rolling: true }), null); assert.match(unsaved.replaceQuestion(), /Ada Vale is not saved/);
// ...and one edited by hand: rolling asks, unless a padlock keeps every edit
unsaved.markEdited('profile.goal'); unsaved.markEdited('profile.quirk');
assert.equal(S.dirty, false);
assert.match(unsaved.replaceQuestion({ rolling: true }), /You edited Ada Vale/);
S.locks.add('profile.goal'); assert.match(unsaved.replaceQuestion({ rolling: true }), /You edited Ada Vale/);
S.locks.add('profile.quirk'); assert.equal(unsaved.replaceQuestion({ rolling: true }), null);
S.locks.delete('profile.quirk'); unsaved.keepLockedEdits();
assert.deepEqual([...S.edited], ['profile.goal']);
S.locks.clear(); assert.match(unsaved.replaceQuestion({ rolling: true }), /You edited/);         // unlocked again: at risk again

// A reload: the unsaved character comes back with its locks, its edits and the open panel
let box = storage();
open(npc(), { locks: new Set(['profile.goal']), edited: new Set(['profile.goal']), panelTab: 'edit' });
unsaved.keepUnsaved(box); open(null);
assert.equal((await unsaved.restoreUnsaved(never, box)).profile.first_name, 'Ada');
assert.deepEqual([S.draft.id, [...S.locks], [...S.edited], S.panelTab, S.dirty], [undefined, ['profile.goal'], ['profile.goal'], 'edit', false]);
// A saved one: what was typed, over what the library has now (new pictures and voice included)
open({ ...npc('ada-1'), assets: { portrait: 'old' } }, { dirty: true }); S.draft.profile.first_name = 'Edited';
unsaved.keepUnsaved(box); open(null);
await unsaved.restoreUnsaved(async id => ({ ...npc(id), assets: { portrait: 'new' }, dialogue: { lines: 'saved' } }), box);
assert.deepEqual([S.draft.id, S.draft.profile.first_name, S.draft.assets.portrait, S.draft.dialogue.lines, S.dirty], ['ada-1', 'Edited', 'new', 'saved', true]);
open({ ...npc('ada-1'), dialogue: { lines: 'typed' } }, { dialogueDirty: true });
unsaved.keepUnsaved(box); open(null);
await unsaved.restoreUnsaved(async id => ({ ...npc(id), dialogue: { lines: 'saved' } }), box);
assert.deepEqual([S.draft.dialogue.lines, S.dirty, S.dialogueDirty], ['typed', false, true]);
// Everything saved clears it; a character deleted meanwhile, a setting switched off or a damaged note brings nothing back
open(npc('ada-1')); unsaved.keepUnsaved(box); assert.deepEqual(box.kept, {});
open(npc('ada-1'), { dirty: true }); unsaved.keepUnsaved(box); open(null);
assert.equal(await unsaved.restoreUnsaved(async () => { throw new Error('404'); }, box), null); assert.equal(S.draft, null);
open({ ...npc(), setting: 'gone' }); unsaved.keepUnsaved(box); open(null);
assert.equal(await unsaved.restoreUnsaved(never, box), null);
for (const text of ['{', 'null', '[]', '{"draft":{}}']) {
  box.kept['npcforge.unsaved.v1'] = text;
  assert.equal(await unsaved.restoreUnsaved(never, box), null); assert.equal(S.draft, null);
}
const broken = { getItem() { throw new Error('off'); }, setItem() { throw new Error('full'); }, removeItem() { throw new Error('off'); } };
open(npc()); unsaved.keepUnsaved(broken); assert.equal(await unsaved.restoreUnsaved(never, broken), null);
"""


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_when_the_page_asks_and_what_a_reload_brings_back():
    checked = subprocess.run(["node", "--input-type=module", "-e", RULES], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "VIEW": (WEB / "unsaved.js").as_uri()})
    assert checked.returncode == 0, checked.stderr[-2000:]


# In Chrome, over three loads of the page. The answers that made the page jump are held back a second, as they are when Voice
# Lab is closed. What it saw comes back to the test as the path of one last request.
PROBE = b"""<script>(async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const until = async (what, test, ms = 20000) => {
    const end = Date.now() + ms;
    for (;;) { const got = test(); if (got) return got; if (Date.now() > end) throw new Error('timed out waiting for ' + what); await sleep(30); }
  };
  const ask = window.fetch;
  window.fetch = async (path, options) => {
    if (['/api/voice/lab', '/api/creatures'].includes(path)) await sleep(1000);
    return ask(path, options);
  };
  const r = JSON.parse(sessionStorage.getItem('probe') || '{"load":0}');
  r.load += 1;
  const asked = []; let answer = false;
  window.confirm = question => { asked.push(question); return answer; };
  const questions = () => asked.splice(0);
  const tab = name => [...document.querySelectorAll('button.tab')].find(b => b.textContent.startsWith(name));
  const current = () => document.querySelector('button.tab[aria-current]').textContent;
  const button = name => [...document.querySelectorAll('#view button')].find(b => b.textContent.trim() === name);
  const title = () => document.querySelector('#sheet-title')?.textContent;
  const name = () => document.querySelector('#f-profile-first_name');
  const badge = () => document.querySelector('#sheet-meta')?.textContent;
  const type = value => { name().value = value; name().dispatchEvent(new Event('input', { bubbles: true })); };
  const roll = async () => { const was = title(); button('Roll again').click(); await until('another roll', () => title() !== was); };
  const reload = () => { sessionStorage.setItem('probe', JSON.stringify(r)); location.reload(); };
  const openCard = async () => { tab('Library').click(); (await until('the card', () => document.querySelector('.npc-card'))).click(); };
  try {
    await until('the Create view', () => document.querySelector('#sidebar'));
    if (r.load === 1) {
      r.checking = document.querySelector('#status').textContent;
      button('Roll NPC').click(); await until('a character', title);
      await roll(); r.untouched = questions();
      button('Edit sheet').click(); await until('the sheet', name);
      type('Zebedee'); const edited = title();
      button('Roll again').click(); await sleep(400);
      r.edited = questions(); r.keptAfterNo = title() === edited;
      name().closest('.field-row').querySelector('.lock:last-child').click();
      const seeds = title(); button('Roll again').click(); await until('the roll', () => title() !== seeds || document.querySelector('#f-profile-goal'));
      await sleep(400);
      r.locked = questions(); r.keptByLock = name().value;
      await openCard(); await sleep(400);
      r.opening = questions(); r.stayed = current();
      tab('Create').click(); r.before = title();
      return reload();
    }
    if (r.load === 2) {
      await until('the unsaved character', title);
      r.after = title(); r.afterBadge = badge(); r.panel = !!name();
      r.lock = name()?.closest('.field-row').querySelector('.lock:last-child').getAttribute('aria-pressed');
      r.toast = document.querySelector('#toasts').textContent;
      tab('Voice Designer').click(); await sleep(50); r.voiceAtOnce = current();
      tab('Library').click(); await sleep(1600);
      r.afterVoice = [current(), !!document.querySelector('.library'), !!document.querySelector('.voices-page')];
      tab('Creatures').click(); await sleep(50); tab('Library').click(); await sleep(1600);
      r.afterCreatures = [current(), !!document.querySelector('.library'), !!document.querySelector('.creatures')];
      answer = true; await openCard(); await until('the saved character', () => title() === 'Orin Test');
      r.openedAfterYes = questions().length;
      if (!name()) button('Edit sheet').click();
      await until('the sheet', name); type('Orinda');
      return reload();
    }
    if (r.load === 3) {
      await until('the edited character', title);
      r.savedEdit = [title(), badge()];
      button('Save').click(); await until('the save', () => badge().includes('Saved'));
      return reload();
    }
    await until('the character the address names', title);
    r.nothingLeft = [title(), badge().includes('Saved'), document.querySelector('#toasts').textContent];
  } catch (error) { r.error = `load ${r.load}: ` + String(error && error.stack || error); }
  ask('/__test_unsaved/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


@pytest.mark.usefixtures("page_start")
def test_in_chrome_nothing_unsaved_is_lost_and_no_tab_is_taken_over(tmp_path, monkeypatch):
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
        if path.startswith("/__test_unsaved/"):
            seen.update(json.loads(urllib.parse.unquote(path[len("/__test_unsaved/"):])))
            done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", PROBE + b"</body>", 1)
        return response

    monkeypatch.setattr(serving, "static_response", with_probe)
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9")
    app = server.App(cfg)
    orin = app.lib.create({"setting": "modern", "style": "semi_real", "seed": 5, "freeform": False,
                           "profile": {"first_name": "Orin", "last_name": "Test", "age": 60, "gender": "male", "occupation": "map seller"},
                           "appearance": {"outfit": "a green shirt", "hair": "grey short hair"}})["id"]
    httpd = server.create_server(("127.0.0.1", 0), app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1600,1200", f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=errors)
            try:
                deadline = time.monotonic() + 90
                while browser.poll() is None and time.monotonic() < deadline and not done.wait(0.25):
                    pass
            finally:
                browser.kill()
                browser.wait(timeout=10)
        assert done.is_set(), "Chrome sent nothing back.\n" + log_path.read_text("utf-8", errors="replace")[-2000:]
        saved = app.lib.get(orin)["profile"]["first_name"]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)
    assert "error" not in seen, seen

    assert seen["checking"].startswith(("Checking ComfyUI", "ComfyUI offline"))          # never blank while it is being asked
    # rolling on past a character nobody touched asks nothing; an edit asks once, and a padlock keeps it without asking
    assert seen["untouched"] == [] and seen["locked"] == [] and seen["keptByLock"] == "Zebedee"
    assert len(seen["edited"]) == 1 and "You edited Zebedee" in seen["edited"][0] and seen["keptAfterNo"] is True
    # opening another character asks too, and No stays where you were
    assert len(seen["opening"]) == 1 and "is not saved to the library yet" in seen["opening"][0] and seen["stayed"].startswith("Library")
    # a reload brings it back, padlock, open panel and all, still unsaved
    assert seen["after"] == seen["before"] and seen["after"].startswith("Zebedee") and "Unsaved draft" in seen["afterBadge"]
    assert seen["panel"] is True and seen["lock"] == "true" and "is back as you left it" in seen["toast"]
    # Voice Designer opens at once, and neither it nor Creatures comes back over the Library when its answer arrives
    assert seen["voiceAtOnce"].startswith("Voice Designer")
    for shown, library, other in (seen["afterVoice"], seen["afterCreatures"]):
        assert shown.startswith("Library") and library is True and other is False
    # a saved character's edits come back as unsaved changes; once saved, a reload just opens it (its address names it)
    assert seen["openedAfterYes"] == 1 and seen["savedEdit"][0] == "Orinda Test" and "Unsaved changes" in seen["savedEdit"][1]
    assert saved == "Orinda" and seen["nothingLeft"] == ["Orinda Test", True, ""]
