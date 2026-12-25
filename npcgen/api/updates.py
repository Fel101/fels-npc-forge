"""Updates: About > Check for updates and Update now.

The check asks GitHub (npcgen/updates.py). The update itself is scripts/update.py's, the same as update.bat's: the page
shows its plan (--dry-run --json), and Update now starts it in a window of its own (--from-app), then this server stops;
the updater waits for it to end (local/running.json names it), updates, and starts NPC Forge again with start.bat."""
import json
import os
import subprocess
import sys
import threading

import npcgen
from .. import config as cfgmod, updates as updatesmod
from .core import ApiError, current_app, route

UPDATE_DIR = cfgmod.ROOT / "local" / "update"
RUNNING_FILE = cfgmod.ROOT / "local" / "running.json"
UPDATER = cfgmod.ROOT / "scripts" / "update.py"
UPDATE_PLAN_SECONDS = 300
STATE = {"checks": None, "server": None, "started": False, "runner": subprocess.run, "starter": subprocess.Popen}
_LOCK = threading.Lock()


def _update_checks():
    if STATE["checks"] is None:
        STATE["checks"] = updatesmod.UpdateChecks(UPDATE_DIR)
    return STATE["checks"]


def _update_notice():
    try:
        notice = json.loads((UPDATE_DIR / "notice.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return notice if isinstance(notice, dict) and notice.get("schema") == 1 and notice.get("state") else None


@route("GET", "/api/update")
def update_state(q, body):
    """This version, the last answer from GitHub (kept across restarts) and what the last update left to say."""
    return {"version": npcgen.__version__, "releases": f"https://github.com/{updatesmod.REPOSITORY}/releases",
            "last": _update_checks().last(), "notice": _update_notice(), "update_now": os.name == "nt"}


@route("POST", "/api/update/check")
def update_check(q, body):
    """Ask GitHub now whether there is a newer release: {"current", "latest", "newer", "message", "release", "checked_at"}."""
    try:
        return _update_checks().check_now()
    except updatesmod.UpdateError as exc:
        raise ApiError(503, str(exc)) from None


@route("POST", "/api/update/plan")
def update_plan(q, body):
    """What Update now would do, as update.bat shows it: {"ok", "newer", "message", "from", "to", "release", "steps", "notes",
    "method"} or {"ok": false, "problem"}."""
    try:
        done = STATE["runner"]([sys.executable, str(UPDATER), "--dry-run", "--json"], cwd=str(cfgmod.ROOT), capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=UPDATE_PLAN_SECONDS,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise ApiError(504, f"Reading the update took longer than {UPDATE_PLAN_SECONDS // 60} minutes. Try again later.") from None
    except OSError as exc:
        raise ApiError(500, f"The updater could not start ({exc}). Run update.bat in NPC Forge's folder instead.") from None
    lines = [line for line in (done.stdout or "").splitlines() if line.strip()]
    try:
        report = json.loads(lines[-1])
    except (IndexError, ValueError):
        tail = " ".join((done.stderr or "").strip().splitlines()[-3:])
        raise ApiError(500, f"The updater did not say what it would do (exit code {done.returncode}). {tail} "
                            "Run update.bat in NPC Forge's folder to see the whole message.") from None
    if not isinstance(report, dict) or "ok" not in report:
        raise ApiError(500, "The updater's answer could not be read. Run update.bat in NPC Forge's folder instead.")
    return report


@route("POST", "/api/update/start")
def update_start(q, body):
    """Update now: start the updater in a window of its own and stop this server a moment later (after this answer)."""
    if os.name != "nt":
        raise ApiError(400, "Update now works on Windows. Stop NPC Forge and run ./update.sh in its folder.")
    jobs = current_app().jobs
    if jobs.busy() and body.get("stop_jobs") is not True:
        raise ApiError(409, "Jobs are waiting or running. Let them finish, or stop them, before you update.")
    with _LOCK:
        if STATE["started"]:
            raise ApiError(409, "The update has already started. NPC Forge is closing.")
        if jobs.busy():
            jobs.cancel()                                               # the person chose to stop them for the update
        try:
            STATE["starter"]([sys.executable, str(UPDATER), "--from-app", "--reopen"], cwd=str(cfgmod.ROOT), close_fds=True,
                               creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        except OSError as exc:
            raise ApiError(500, f"The updater could not start ({exc}). Close NPC Forge and run update.bat in its folder.") from None
        STATE["started"] = True
    server = STATE["server"]
    if server is not None:
        timer = threading.Timer(0.8, server.shutdown)
        timer.daemon = True
        timer.start()
    return {"started": True}


@route("DELETE", "/api/update/notice")
def update_notice_seen(q, body):
    try:
        (UPDATE_DIR / "notice.json").unlink()
    except FileNotFoundError:
        pass
    return {"ok": True}


def mark_running(port):
    """local/running.json names this server while it runs, so update.bat can tell NPC Forge is open."""
    try:
        RUNNING_FILE.parent.mkdir(parents=True, exist_ok=True)
        RUNNING_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")
    except OSError:
        pass


def unmark_running():
    try:
        if json.loads(RUNNING_FILE.read_text(encoding="utf-8")).get("pid") == os.getpid():
            RUNNING_FILE.unlink()
    except (OSError, ValueError, AttributeError):
        pass
