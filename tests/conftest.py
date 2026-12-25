"""Shared test set-up."""
import json
import sys
import threading
import time
import traceback
import warnings

import pytest


@pytest.fixture(autouse=True, scope="session")
def _never_the_owners_settings(tmp_path_factory):
    """The tests start from the built-in settings, never from the config.json of the copy they run in: a switch its owner turned off
    failed two of them. A test that needs a config.json names its own in config.CONFIG_FILE."""
    from npcgen import config
    config.CONFIG_FILE = tmp_path_factory.mktemp("settings") / "config.json"
    yield
    config.CONFIG_FILE = None


@pytest.fixture(autouse=True)
def _only_the_example_briefs(monkeypatch, tmp_path_factory):
    """The tests read the example games' briefs in data/briefs/ only, never the briefs of the owner's own games in local/briefs/."""
    from npcgen import creatures
    monkeypatch.setattr(creatures, "LOCAL_BRIEFS_DIR", tmp_path_factory.mktemp("no-local-briefs"))


TELL = b"""<script>(() => {
  const tell = why => fetch('/__page_start/' + encodeURIComponent(JSON.stringify(why)));
  if (pageStart.before) tell(pageStart.before);
  const look = setInterval(() => { if (pageStart.trouble) { clearInterval(look); tell(pageStart.trouble); } }, 100);
})();</script>"""


@pytest.fixture()
def page_start(monkeypatch):
    """For a test that opens the page in Chrome. The page now and then did not start on GitHub's Windows machines (2026-12-06 and
    2026-12-25, never in 400 loads elsewhere), and the test knew only that it was blank. The page tries once more by itself, so such
    a test passes now; what the first try was missing is given as a warning, in the test run's own summary, with the requests that
    had no answer yet and where the server was in them. Gives the list of what was found."""
    from npcgen.api import serving
    found, unanswered, loads = {}, {}, []
    static_response, dispatch = serving.static_response, serving.Handler._dispatch

    def watched(handler, method):
        path, me = handler.path, threading.get_ident()
        if path == "/" and handler.headers.get("Sec-Fetch-Dest") == "document":
            loads.append([])
        if loads and not path.startswith("/__"):
            loads[-1].append(path)
        unanswered[me] = (time.monotonic(), f"{method} {path}")
        try:
            return dispatch(handler, method)
        finally:
            unanswered.pop(me, None)

    def told(path):
        if path.startswith("/__page_start/"):
            why = json.loads(path[len("/__page_start/"):])
            if why not in found:
                frames, me = sys._current_frames(), threading.get_ident()
                found[why] = [f"{what} had no answer after {time.monotonic() - since:.0f} s:\n"
                              + "".join(traceback.format_stack(frames[thread])[-4:])
                              for thread, (since, what) in list(unanswered.items()) if thread != me and thread in frames]
            return serving.Raw(b"", "text/plain", status=204)
        response = static_response(path)
        if path == "/":
            response.body = response.body.replace(b"</body>", TELL + b"</body>", 1)
        return response

    monkeypatch.setattr(serving.Handler, "_dispatch", watched)
    monkeypatch.setattr(serving, "static_response", told)
    yield found
    if found:
        never = sorted(set(loads[1]) - set(loads[0])) if len(loads) > 1 else []
        warnings.warn("NPC Forge's page did not start at the first try. " + " Then: ".join(found)
                      + (f"\nAsked for in the second try only: {', '.join(never)}" if never else "")
                      + "".join("\n" + line for lines in found.values() for line in lines), stacklevel=1)
