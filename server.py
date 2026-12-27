"""NPC generator: a local web app in front of ComfyUI + MOSS-Image. Standard library only (plus Pillow/numpy).

Run:  python server.py [--open]        then browse to http://127.0.0.1:8766
This file only starts it: the routes and the web server are in npcgen/api/. ROUTES, make_host and reset_extensions are not used
here: an add-on's own tests start NPC Forge from this file and expect them.
"""
import signal
import sys
import threading
import uuid
import webbrowser

import npcgen
from npcgen import config as cfgmod, fels_suite
from npcgen.api import updates
from npcgen.api.core import API_VERSION, ROUTES  # noqa: F401
from npcgen.api.extension_host import BUILTIN_EXT_DIR, load_extensions, make_host, reset_extensions  # noqa: F401
from npcgen.api.serving import create_server
from npcgen.app import App
from npcgen.forge_endpoint import local_url


USAGE = f"""NPC Forge {npcgen.__version__}: starts the app and prints the address of its page. Ctrl+C stops it.

  python server.py [--open] [--port NUMBER] [--host ADDRESS]

  --open            open the page in your browser
  --port NUMBER     use this port instead of the one in config.json ({cfgmod.DEFAULTS["port"]} unless you changed it)
  --host ADDRESS    listen on this address; other computers on your network need a password first (docs/security.md)
  --setup-comfyui   with --open: open the page at Set up ComfyUI
  --version         print the version and stop
  --help, -h        print this and stop

Characters and pictures from the command line: python -m npcgen --help"""


def _option(name, default):
    """Value of a `--name value` command line option, or the default."""
    if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv):
        return sys.argv[sys.argv.index(name) + 1]
    return default


def main():
    if {"--help", "-h", "/?"} & set(sys.argv[1:]):
        print(USAGE)
        return
    if "--version" in sys.argv[1:]:
        print(f"NPC Forge {npcgen.__version__}")
        return
    port_override = _option("--port", None)
    cfg = cfgmod.load(migrate_port=port_override is None)
    try:
        app = App(cfg)
    except RuntimeError as exc:
        if str(exc).startswith("Another NPC Forge"):
            sys.exit(f"{exc}\nClose the existing NPC Forge process, then run start.bat again.")
        raise
    host = _option("--host", cfg["host"])
    port = int(cfg["port"] if port_override is None else port_override)
    try:
        server = create_server((host, port), app)
    except (OSError, ValueError) as e:
        app.close()
        if isinstance(e, ValueError):
            sys.exit(str(e))
        second = (f"For a second copy, use a separate NPCGEN_LIBRARY and run python server.py --port {cfgmod.SECOND_PORT}."
                  if port != cfgmod.SECOND_PORT else "Choose a free port with --port and start NPC Forge again.")
        sys.exit(f"Could not start NPC Forge on {host}:{port} ({e.strerror or e}).\n"
                 f"Close the app using that port and try again. {second}")
    announced = False
    browser = None
    try:
        shipped = load_extensions(BUILTIN_EXT_DIR, app=app)
        extensions = shipped + load_extensions(app=app, skip=[p.name for p in BUILTIN_EXT_DIR.glob("*") if p.is_dir()])
        if extensions:
            print("Extensions loaded: " + ", ".join(extensions))
        url = local_url(host, server.server_port)
        problem = fels_suite.suite_dir_problem()
        if problem:
            print(problem)
        try:
            announced = fels_suite.write_address(cfgmod.APP_ID, url, npcgen.__version__, API_VERSION, uuid.uuid4().hex)
        except OSError as error:
            print(f"Could not announce NPC Forge to the other apps ({error}). You can connect using {url}.")
        auth = " · HTTP Basic authentication enabled (user: npcforge)" if server.require_auth else ""
        print(f"NPC Forge running at {url}  (ComfyUI: {cfg['comfy_url']}, library: {cfg['library_path']}){auth}", flush=True)
        if "--open" in sys.argv:
            # --setup-comfyui (Setup.exe's last page, through start.bat) opens the page at Set up ComfyUI.
            page = url + ("#setup-comfyui" if "--setup-comfyui" in sys.argv else "")
            browser = threading.Timer(0.8, lambda: webbrowser.open(page))
            browser.daemon = True
            browser.start()
        updates.STATE["server"] = server
        updates.mark_running(server.server_port)
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        if browser is not None:
            browser.cancel()
        try:
            if announced:
                fels_suite.remove_address(cfgmod.APP_ID)
        finally:
            try:
                server.server_close()
            finally:
                updates.STATE["server"] = None
                updates.unmark_running()
        if updates.STATE["started"]:
            print("NPC Forge closed for Update now. The update runs in a window of its own and starts NPC Forge again.")


def _stop(signum, frame):
    raise SystemExit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    main()
