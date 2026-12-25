"""The cut-out walk on the page (web/walk-view.js): the request the sidebar and the card send, the preview that walks the figure
along a ground line, and, in Chrome, making the clip, changing its gait and seeing the figure move one frame's share a frame."""
import copy
import json
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

HELPERS = r"""
import assert from 'node:assert/strict';
globalThis.document = { createElement: () => ({}) };
globalThis.localStorage = { getItem: () => null, setItem: () => {} };
const walk = await import(process.env.VIEW);
const defs = [{ id: 'walk', kind: 'generated', frames: [4, 8] },
  { id: 'walk_cutout', kind: 'rigged', frames: [12, 16, 24, 32], gaits: ['normal', 'old', 'brisk'], default_gait: 'normal', default_frames: 24 }];
const anim = { dirs: ['down', 'left', 'right', 'up'], frames: 4, candidates: 2, mirror_left: true, gait: 'old', cutout_frames: 16 };

// on its own, the cut-out walk is asked for its side views, with its own gait and frame count
assert.deepEqual(walk.animationRequest(anim, ['walk_cutout'], defs), { clips: ['walk_cutout'], dirs: ['left', 'right'], frames: 4, candidates: 2,
  mirror_left: true, gait: 'old', clip_frames: { walk_cutout: 16 } });
assert.deepEqual(walk.animationRequest({ ...anim, dirs: ['down'] }, ['walk_cutout'], defs).dirs, ['left', 'right']);
assert.deepEqual(walk.animationRequest({ ...anim, dirs: ['up', 'right'] }, ['walk_cutout'], defs).dirs, ['right']);
// with the AI walk, the AI walk keeps its four views and its 4 frames; the cut-out walk its own count
assert.deepEqual(walk.animationRequest(anim, ['walk', 'walk_cutout'], defs), { clips: ['walk', 'walk_cutout'], dirs: anim.dirs, frames: 4, candidates: 2,
  mirror_left: true, gait: 'old', clip_frames: { walk_cutout: 16 } });
// the AI walk alone is asked for as before
assert.deepEqual(walk.animationRequest(anim, ['walk'], defs), { clips: ['walk'], dirs: anim.dirs, frames: 4, candidates: 2, mirror_left: true });
// the small body: ticked, and asked only for clips it makes (the server's small_body.clips); otherwise the normal body
const smallClips = ['walk', 'run', 'idle'], small = { ...anim, body: 'small' };
assert.equal(walk.animationRequest(small, ['walk', 'idle'], defs, smallClips).body, 'small');
assert.equal(walk.animationRequest(small, ['walk', 'walk_cutout'], defs, smallClips).body, undefined);
assert.equal(walk.animationRequest(small, ['walk'], defs).body, undefined);                 // an older server lists none
assert.equal(walk.animationRequest(anim, ['walk'], defs, smallClips).body, undefined);
// a gait or count this server does not offer (a recipe saved by another version) falls back to the clip's defaults
assert.deepEqual(walk.walkChoice({ gait: 'run', cutout_frames: 20 }, defs[1]), { gait: 'normal', frames: 24 });
assert.deepEqual(walk.walkChoice({ gait: 'brisk', cutout_frames: '32' }, defs[1]), { gait: 'brisk', frames: 32 });
assert.equal(walk.gaitName('old'), 'Old (slow, bent knees)');
// a stored clip finds its definition by the clip it is: the small body's small_walk is the walk (a new-seed redraw)
assert.equal(walk.clipDefinition(defs, 'small_walk', { clip: 'walk', body: 'small' }).kind, 'generated');
assert.equal(walk.clipDefinition(defs, 'walk_cutout', { kind: 'rigged' }).id, 'walk_cutout');
assert.equal(walk.clipDefinition(defs, 'walk_cutout', undefined).id, 'walk_cutout');
assert.equal(walk.gaitName('sneak'), 'Sneak');

// the figure starts in the middle and moves one frame's share of the loop's distance a frame: rightwards facing right, leftwards
// facing left, and comes back in at the other side
const motion = { distance_per_loop: 512 }, scale = 150 / 512;           // 512 px a loop at 512 px: 150 px a loop on a 150 px figure
const at = (step, dir) => walk.stripX(motion, 16, step, scale, 440, 150, dir);
assert.equal(at(0, 'right'), (440 - 150) / 2);
assert.equal(at(0, 'left'), (440 - 150) / 2);
assert.ok(Math.abs(at(1, 'right') - at(0, 'right') - 150 / 16) < 1e-9);
assert.ok(Math.abs(at(1, 'left') - at(0, 'left') + 150 / 16) < 1e-9);
assert.ok(Math.abs(at(16, 'right') - at(0, 'right') - 150) < 1e-9);         // one loop: the loop's distance
const far = Array.from({ length: 200 }, (_, i) => at(i, 'right'));
assert.ok(Math.min(...far) >= -150 && Math.max(...far) < 440);             // never further off the strip than its own width
assert.equal(walk.stripX({}, 16, 7, scale, 440, 150, 'right'), (440 - 150) / 2);  // no motion block: it walks on the spot
"""


def test_the_request_and_the_ground_the_preview_walks_on():
    checked = subprocess.run(["node", "--input-type=module", "-e", HELPERS], capture_output=True, text=True, timeout=60,
                             env={**__import__("os").environ, "VIEW": (WEB / "walk-view.js").as_uri()})
    assert checked.returncode == 0, checked.stderr[-2000:]


# In Chrome: open Orin, who has a cut-out walk, and watch the right view walk; change the gait; then open Bare, who has none, and
# make one from the card. What it saw comes back to the test as the path of one last request.
PROBE = b"""<script>(async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const until = async (what, test, ms = 30000) => {
    const end = Date.now() + ms;
    for (;;) { const got = test(); if (got) return got; if (Date.now() > end) throw new Error('timed out waiting for ' + what); await sleep(50); }
  };
  const open = async name => {
    (await until('the Library tab', () => [...document.querySelectorAll('button.tab')].find(b => b.textContent.trim().startsWith('Library')))).click();
    (await until(name + "'s card", () => [...document.querySelectorAll('.npc-card')].find(c => c.textContent.includes(name)))).click();
  };
  const strip = dir => document.querySelector(`.clip[data-clip="walk_cutout"] .walkstrip[data-dir="${dir}"]`);
  const r = {};
  try {
    await until('the Create view', () => document.querySelector('#sidebar'));
    await open('Orin');
    const right = await until('the walking previews', () => strip('left') && strip('right'));
    r.dirs = [...document.querySelectorAll('.clip[data-clip="walk_cutout"] .walkstrip')].map(s => s.dataset.dir);
    Object.assign(r, { gait: right.dataset.gait, frames: +right.dataset.frames, perFrame: +right.dataset.perFrame, ground: +right.dataset.ground,
      size: +right.dataset.size, lineTop: right.querySelector('.groundline').style.top, width: right.querySelector('.walkstage').clientWidth });
    const ticks = { left: [], right: [] }, shown = {};                 // (a card drawn again starts a new count)
    const watch = new MutationObserver(records => records.forEach(({ target: s }) => {
      const dir = s.dataset.dir;
      if (shown[dir] !== s) { shown[dir] = s; ticks[dir] = []; }
      ticks[dir].push([+s.dataset.step, +s.dataset.x, s.querySelector('img').getAttribute('src')]);
    }));
    watch.observe(document.getElementById('view'), { attributes: true, attributeFilter: ['data-x'], subtree: true });
    await until('six frames each way', () => ticks.left.length >= 6 && ticks.right.length >= 6, 10000);
    watch.disconnect();
    r.ticks = { left: ticks.left.slice(0, 6), right: ticks.right.slice(0, 6) };
    const pick = name => document.querySelector(`.clip[data-clip="walk_cutout"] .walk-controls select[data-walk="${name}"]`);
    r.gaits = [...pick('gait').options].map(o => o.value);
    r.frameChoices = [...pick('frames').options].map(o => +o.value);
    r.shown = [pick('gait').value, pick('frames').value];
    pick('gait').value = 'old';
    pick('gait').dispatchEvent(new Event('change'));
    const again = await until('the walk drawn again', () => strip('right')?.dataset.gait === 'old' && strip('right'), 60000);
    r.after = { gait: again.dataset.gait, frames: +again.dataset.frames, perFrame: +again.dataset.perFrame, shown: pick('gait').value };
    await open('Bare');
    const card = await until('the Animations card', () => [...document.querySelectorAll('section.card')].find(c => c.querySelector('h3')?.textContent === 'Animations'));
    const make = await until('the make button', () => [...card.querySelectorAll('button.chip')].find(b => b.textContent.includes('Walk, cut-out')));
    make.click();
    await until('the queued message', () => [...document.querySelectorAll('#toasts > *')].find(t => t.textContent.includes('Queued')));
    r.made = true;
  } catch (error) { r.error = String(error && error.stack || error); }
  fetch('/__test_walk/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


def _chrome():
    chrome = shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        installed = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
        chrome = str(installed) if installed.is_file() else None
    return chrome


@pytest.mark.usefixtures("page_start")
def test_in_chrome_the_walk_is_made_walks_along_the_ground_and_changes_its_gait(tmp_path, monkeypatch):
    chrome = _chrome()
    if not chrome:
        pytest.skip("Chrome is not installed")
    import server
    from npcgen.api import serving
    from npcgen import roll, service
    from npcgen.config import DEFAULTS
    from test_cutout_walk_clip import make_walk, ready_for_a_walk

    seen, asked = {}, []
    done = threading.Event()
    static_response = serving.static_response

    def with_probe(path):
        if path.startswith("/__test_walk/"):
            seen.update(json.loads(urllib.parse.unquote(path[len("/__test_walk/"):])))
            done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", PROBE + b"</body>", 1)
        return response

    clean = service.clean_animations

    def recorded(raw, data):
        asked.append(copy.deepcopy(raw))
        return clean(raw, data)

    monkeypatch.setattr(serving, "static_response", with_probe)
    cfg = copy.deepcopy(DEFAULTS)
    cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9")
    app = server.App(cfg)
    data = roll.load_data()

    def character(first):
        return app.lib.create({"setting": "modern", "style": "semi_real", "seed": 5, "freeform": False,
                               "profile": {"first_name": first, "last_name": "Test", "age": 60, "gender": "male", "occupation": "map seller"},
                               "appearance": {"outfit": "a green shirt and dark trousers", "hair": "grey short hair"}})["id"]
    orin, bare = character("Orin"), character("Bare")
    walk = make_walk(app.lib, orin, data, monkeypatch)                 # as its job would make it, with stand-ins for ComfyUI
    ready_for_a_walk(app.lib, bare, monkeypatch)                       # a sprite and a side view, no walk yet
    monkeypatch.setattr(service, "clean_animations", recorded)

    httpd = server.create_server(("127.0.0.1", 0), app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/"
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1600,1200", f"--user-data-dir={tmp_path / 'chrome-profile'}", url],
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
    assert "error" not in seen, seen.get("error")

    # the preview: both side views, the ground line level with the feet, one frame's share of the loop's distance a frame
    scale = seen["size"] / walk["motion"]["canvas"]
    assert seen["dirs"] == ["left", "right"] and seen["gait"] == "normal" and seen["frames"] == walk["frames"] == 24
    assert seen["ground"] == round(480 * scale, 1) and seen["lineTop"] == f"{seen['ground']}px"
    assert abs(seen["perFrame"] - walk["motion"]["distance_per_loop"] / 24 * scale) < 1e-3
    span = seen["width"] + seen["size"]
    for way, sign in (("right", 1), ("left", -1)):
        ticks = seen["ticks"][way]
        for (step, x, _), (step2, x2, src2) in zip(ticks, ticks[1:], strict=False):
            assert step2 == step + 1 and f"{way}_{step2 % 24}.png" in src2
            moved = (x2 - x) * sign                                   # forwards, or back in at the other side
            assert min(abs(moved - seen["perFrame"]), abs(moved - seen["perFrame"] + span)) < 0.02, (way, ticks)

    # the gait and frames: what it was made with is shown; changing the gait draws it again (shorter steps for the old gait)
    assert seen["gaits"] == ["normal", "old", "brisk"] and seen["frameChoices"] == [12, 16, 24, 32] and seen["shown"] == ["normal", "24"]
    assert seen["after"]["gait"] == seen["after"]["shown"] == "old" and seen["after"]["frames"] == 24
    assert seen["after"]["perFrame"] < seen["perFrame"]
    assert app.lib.get(orin)["assets"]["animations"]["walk_cutout"]["gait"] == "old"

    # making it from the card for a character that has none: its side views, its own gait and frame count
    assert seen["made"] is True
    assert asked[-1] == {"clips": ["walk_cutout"], "dirs": ["left", "right"], "frames": 4, "candidates": 1, "mirror_left": True,
                         "gait": "normal", "clip_frames": {"walk_cutout": 24}}
