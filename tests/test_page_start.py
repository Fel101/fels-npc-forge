"""A page that does not start (web/index.html, pageStart): it is loaded once more by itself, and after that it says what is wrong.
Each test breaks the start on purpose, in a real Chrome."""
import copy
import json
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

# Every state the page gets into: drawn (the Create view), or its note. In a page of its own, so a second try tells again.
PROBE = b"""<script>(() => {
  let last = '';
  setInterval(() => {
    const now = JSON.stringify({ drawn: !!document.querySelector('#sidebar'), note: document.querySelector('#startNote')?.textContent || '',
      before: pageStart.before, button: !!document.querySelector('#startNote button') });
    if (now !== last && (now.includes('true') || JSON.parse(now).note)) { last = now; fetch('/__state/' + encodeURIComponent(now)); }
  }, 50);
})();</script>"""


def _chrome():
    chrome = shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        installed = Path("C:/Program Files/Google/Chrome/Application/chrome.exe")
        chrome = str(installed) if installed.is_file() else None
    return chrome


@pytest.fixture()
def opened(tmp_path, monkeypatch):
    """opened(broken, until): open the page with `broken(handler, path, nth)` asked before each answer (nth: how often this path was
    asked for); it returns True when it has dealt with the request itself. The page waits 2 seconds instead of 15. Returns
    (the states the page told, how often the page itself was asked for) once until(states) is true."""
    if not _chrome():
        pytest.skip("Chrome is not installed")
    import server
    from npcgen.api import serving
    from npcgen.config import DEFAULTS

    def run(broken, until, wait=60):
        states, asked, changed, lock = [], {}, threading.Event(), threading.Lock()
        static_response, dispatch = serving.static_response, serving.Handler._dispatch

        def with_probe(path):
            if path.startswith("/__state/"):
                states.append(json.loads(path[len("/__state/"):]))
                changed.set()
                return serving.Raw(b"", "text/plain", status=204)
            response = static_response(path)
            if path == "/":
                assert response.body.count(b"WAIT = 15000") == 1
                response.body = response.body.replace(b"WAIT = 15000", b"WAIT = 2000").replace(b"</body>", PROBE + b"</body>", 1)
            return response

        def breaking(handler, method):
            path = urllib.parse.urlsplit(handler.path).path
            what = "the page" if path == "/" and handler.headers.get("Sec-Fetch-Dest") == "document" else path
            with lock:
                nth = asked[what] = asked.get(what, 0) + 1
            if not broken(handler, path, nth):
                dispatch(handler, method)

        monkeypatch.setattr(serving, "static_response", with_probe)
        monkeypatch.setattr(serving.Handler, "_dispatch", breaking)
        cfg = copy.deepcopy(DEFAULTS)
        cfg.update(library_path=tmp_path / "library", comfy_url="http://127.0.0.1:9")
        httpd = server.create_server(("127.0.0.1", 0), server.App(cfg))
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            browser = subprocess.Popen(
                [_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-background-networking",
                 f"--user-data-dir={tmp_path / 'chrome-profile'}", f"http://127.0.0.1:{httpd.server_address[1]}/"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                deadline = time.monotonic() + wait
                while time.monotonic() < deadline and not until(states):
                    changed.wait(0.25)
                    changed.clear()
                time.sleep(0.5)                                             # (a page that kept loading itself would by now)
            finally:
                browser.kill()
                browser.wait(timeout=10)
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5)
        assert until(states), (states, asked)
        return states, asked["the page"]
    return run


def refuse(handler):
    """The connection is closed without an answer, as when Windows refuses it."""
    handler.close_connection = True
    handler.connection.shutdown(socket.SHUT_RDWR)
    return True


def drawn(states):
    return bool(states) and states[-1]["drawn"]


def noted(states):
    return bool(states) and bool(states[-1]["note"])


def test_in_chrome_a_start_without_trouble_says_nothing(opened):
    states, pages = opened(lambda handler, path, nth: False, drawn)
    assert pages == 1 and states[-1] == {"drawn": True, "note": "", "before": None, "button": False}


def test_in_chrome_a_script_that_does_not_arrive_is_asked_for_again(opened):
    states, pages = opened(lambda handler, path, nth: path == "/core.js" and nth == 1 and refuse(handler), drawn)
    assert pages == 2 and states[-1]["note"] == ""
    assert states[-1]["before"] == "/core.js did not arrive."


def test_in_chrome_a_script_that_never_arrives_is_named_and_the_page_stops_trying(opened):
    states, pages = opened(lambda handler, path, nth: path == "/core.js" and refuse(handler), noted)
    assert pages == 2                                                       # once more, and not for ever
    assert "could not start: /core.js did not arrive. If it keeps happening" in states[-1]["note"] and states[-1]["button"]


def test_in_chrome_an_answer_that_never_comes_is_asked_for_again(opened):
    held = threading.Event()
    try:
        states, pages = opened(lambda handler, path, nth: path == "/api/config" and nth == 1 and held.wait(30), drawn)
    finally:
        held.set()
    assert pages == 2 and states[-1]["before"] == "no answer after 2 seconds, while loading the settings."


def test_in_chrome_a_slow_start_is_still_waited_for_after_the_note(opened):
    states, pages = opened(lambda handler, path, nth: path == "/api/config" and time.sleep(5), drawn)
    assert pages == 2
    assert [s for s in states if "while loading the settings" in s["note"]], states      # it said so...
    assert states[-1]["drawn"] and states[-1]["note"] == ""                              # ...and took it back once it was there


def test_in_chrome_a_fault_in_the_app_is_told_in_its_own_words(opened):
    def fault(handler, path, nth):
        if path != "/api/config":
            return False
        handler._body_read = True
        handler._send_json({"error": "Server error: KeyError: 'styles'"}, 500)
        return True
    states, pages = opened(fault, noted)
    assert pages == 2 and "could not start: Server error: KeyError: 'styles'. If it keeps happening" in states[-1]["note"]


def test_in_chrome_the_note_stays_when_npc_forge_itself_has_stopped_answering(opened):
    """A reload would put the browser's own error page in its place."""
    states, pages = opened(lambda handler, path, nth: (path == "/core.js" or (path == "/" and handler.headers.get("Sec-Fetch-Dest") != "document"))
                           and refuse(handler), noted)
    assert pages == 1 and "/core.js did not arrive." in states[-1]["note"]


def test_in_chrome_what_the_first_try_was_missing_is_recorded_for_the_test_run(opened, page_start, monkeypatch):
    from npcgen import hardware
    held, your_pc, first = threading.Event(), hardware.your_pc, threading.Lock()

    def stuck(*args, **kw):                                                 # inside the server's own answer to /api/config
        if first.acquire(blocking=False):
            held.wait(30)
        return your_pc(*args, **kw)
    monkeypatch.setattr(hardware, "your_pc", stuck)
    try:
        opened(lambda handler, path, nth: False, drawn)
    finally:
        held.set()
    (why, where), = page_start.items()
    assert why == "no answer after 2 seconds, while loading the settings."
    assert any("GET /api/config had no answer" in line and "held.wait(30)" in line for line in where), where
    page_start.clear()                                                      # (this one was meant to happen: no warning)
