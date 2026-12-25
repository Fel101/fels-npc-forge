"""The Library page in Chrome: finding a character by its bio or dialogue without losing what is typed, and the backup window."""
import copy
import json
import subprocess
import threading
import time
import urllib.parse
import zipfile

import pytest

PROBE = r"""<script>(async () => {
  const sleep = ms => new Promise(done => setTimeout(done, ms));
  const until = async (what, test, ms = 20000) => {
    const end = Date.now() + ms;
    for (;;) { const got = await test(); if (got) return got; if (Date.now() > end) throw new Error('timed out waiting for ' + what); await sleep(30); }
  };
  const r = {}, $ = q => document.querySelector(q), all = q => [...document.querySelectorAll(q)];
  const names = () => all('.npc-card .name').map(a => a.textContent).sort().join();
  const box = () => $('.lib-bar input[type=text]');
  const type = text => { box().value = text; box().dispatchEvent(new Event('input', { bubbles: true })); };
  const inBackup = name => all('#backup button').find(b => b.textContent.trim() === name);
  try {
    await until('the page', () => $('#sidebar'), 60000);
    all('button.tab').find(b => b.textContent.startsWith('Library')).click();
    await until('the cards', () => names() === 'Ada Test,Bo Test,Cy Test');
    const first = box(); first.focus();
    type('lantern'); await until('the bio', () => names() === 'Ada Test');
    r.bio = [$('.found-text').textContent, all('.found-text mark').map(m => m.textContent)];
    type('BOOTS'); await until('the dialogue', () => names() === 'Bo Test'); r.dialogue = $('.found-text').textContent; r.marked = all('.found-text mark').map(m => m.textContent);
    type('ada lantern'); await until('both kinds', () => names() === 'Ada Test');
    type('ada'); await until('the name', () => names() === 'Ada Test' && !$('.found-text')); r.plain = true;      // the card shows it already
    type('a+b (c'); await until('nothing', () => $('.lib-results .empty')); r.odd = $('.lib-results .empty h2').textContent;
    // What is typed while the answer is on its way stays: the box is not drawn again
    const real = window.fetch;
    window.fetch = async (...a) => { if (String(a[0]).includes('/api/search')) await sleep(400); return real(...a); };
    type('lantern'); await sleep(350); box().value = 'lantern far'; await sleep(700);
    r.typing = [box() === first, document.activeElement === first, box().value]; window.fetch = real;
    // ...also when the whole list is read and drawn again, or a character is ticked
    first.setSelectionRange(3, 5); type('test'); first.setSelectionRange(2, 3); all('button.tab').find(b => b.textContent.startsWith('Library')).click();
    await until('everyone', () => names() === 'Ada Test,Bo Test,Cy Test'); await sleep(400);
    r.redrawn = [box() === first, document.activeElement === first, first.selectionStart, first.selectionEnd, box().value];
    type('lantern'); await until('Ada again', () => names() === 'Ada Test');
    all('.lib-results button').find(b => b.textContent.trim() === 'Clear filters').click(); r.cleared = [names(), box().value, !!$('.found-text')];

    all('.lib-bar button').find(b => b.textContent.trim() === 'Back up…').click();
    await until('the window', () => inBackup('Back up now')); r.before = [inBackup('Back up now').disabled, $('#backup').textContent.includes('No folder chosen yet')];
    $('#backup input').value = FOLDER; inBackup('Use this folder').click();
    await until('the folder', () => inBackup('Back up now') && !inBackup('Back up now').disabled); r.none = $('#backupLast').textContent;
    inBackup('Back up now').click();
    r.done = (await until('the backup', () => $('#backupRun .ok-text'))).textContent; await until('the last one', () => $('#backupLast').textContent.startsWith('Last backup here: today'));
    r.fits = $('#backup').scrollWidth <= $('#backup').clientWidth;
    inBackup('Close').click(); r.closed = !$('#backup').open;
  } catch (error) { r.error = String(error && error.stack || error); }
  fetch('/__test_library/' + encodeURIComponent(JSON.stringify(r)));
})();</script>"""


@pytest.mark.usefixtures("page_start")
def test_in_chrome_the_library_is_searched_and_backed_up(tmp_path, monkeypatch):
    from test_walk_page import _chrome
    chrome = _chrome()
    if not chrome:
        pytest.skip("Chrome is not installed")
    import server
    from npcgen import config
    from npcgen.api import serving

    monkeypatch.setenv("FELS_SUITE_DIR", str(tmp_path / "suite"))
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    target = tmp_path / "another-drive-with-quite-a-long-name-that-has-to-wrap-in-the-window"
    target.mkdir()
    probe = PROBE.replace("FOLDER", json.dumps(str(target)))
    seen, done = {}, threading.Event()
    static_response = serving.static_response

    def with_probe(path):
        if path.startswith("/__test_library/"):
            seen.update(json.loads(urllib.parse.unquote(path[len("/__test_library/"):])))
            done.set()
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", probe.encode() + b"</body>", 1)
        return response

    monkeypatch.setattr(serving, "static_response", with_probe)
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9")
    app = server.App(cfg)
    for name, bio, line in (("Ada", "Keeps a lantern burning at the far bank.", "Good day."), ("Bo", "Sells maps.", "Reboots? The marsh takes boots."), ("Cy", "", "")):
        app.lib.create({"setting": "modern", "style": "semi_real", "seed": 5, "freeform": False,
                        "profile": {"first_name": name, "last_name": "Test", "age": 30, "gender": "male", "occupation": "clerk", "bio": bio},
                        "appearance": {}, "dialogue": {"lines": {"greeting": [{"id": "a", "text": line}]}}})
    httpd = server.create_server(("127.0.0.1", 0), app)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        log_path = tmp_path / "chrome-stderr.log"
        with log_path.open("wb") as errors:
            browser = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 "--window-size=1200,800", f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=errors)
            try:
                deadline = time.monotonic() + 120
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
    assert "error" not in seen, seen["error"] + " " + json.dumps(seen)
    assert seen["bio"] == ["Bio: Keeps a lantern burning at the far bank.", ["lantern"]]
    assert seen["dialogue"] == "Dialogue: Reboots? The marsh takes boots." and seen["marked"] == ["boots"] and seen["plain"] is True and seen["odd"] == "Nothing matches"
    assert seen["typing"] == [True, True, "lantern far"]
    assert seen["redrawn"] == [True, True, 2, 3, "test"]
    assert seen["cleared"] == ["Ada Test,Bo Test,Cy Test", "", False]
    assert seen["before"] == [True, True] and "no backup in this folder yet" in seen["none"]
    (made,) = target.glob("*.zip")
    assert made.name in seen["done"] and "3 characters" in seen["done"] and seen["fits"] is True and seen["closed"] is True
    with zipfile.ZipFile(made) as z:
        assert sum(name.endswith("/npc.json") for name in z.namelist()) == 3
