"""Local extensions: what one may add (pages, routes, settings, guards, portrait engines) and loading them."""
import copy
import importlib.util
import pathlib
import re
import sys
import traceback
import types

from .. import bodymaker, config as cfgmod, jobs as jobsmod, roll
from .core import ApiError, ROUTES, Raw, current_app, route

# A folder extensions/<name>/ (shipped) or local/extensions/<name>/ (git-ignored, so it stays on this machine) whose __init__.py
# defines register(host) can add API routes, pages, a script for the main page, extra settings and a safety check. Nothing is
# loaded at import time (so tests never pick up an extension): main() calls load_extensions() for both folders, the shipped one
# first. A local folder with the name of a shipped one is skipped.
BUILTIN_EXT_DIR = cfgmod.ROOT / "extensions"
EXT_DIR = cfgmod.ROOT / "local" / "extensions"
EXT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
EXT_FILE = re.compile(r"^[A-Za-z0-9_.-]+\.(js|css)$")
EXTENSIONS = []                     # [{"id", "label", "url"}] links in the tab bar
MOUNTS = {}                         # "/ext/<id>/" -> directory served as static files
GATES = {}                          # ext id -> function that says whether the page may be shown right now
UI = []                             # [{"id", "script", "style"?}] loaded into the main page once it has started
GUARDS = []                         # functions(npc) -> None, or the reason this character must not be made


def _ext_id(ext_id):
    if not EXT_ID.match(ext_id or ""):
        raise ValueError(f"Bad extension id: {ext_id!r}")
    return f"/ext/{ext_id}/"


def shown(ext_id):
    gate = GATES.get(ext_id)
    if gate is None:
        return True
    try:
        return bool(gate())
    except Exception:                                    # a broken switch must never show what it guards
        return False


def add_page(ext_id, label, directory, visible=None):
    """Serve `directory` at /ext/<ext_id>/ and add a link to it in the tab bar.

    `visible`, if given, is called on every request: while it returns false the link is not listed and the page answers 404.
    """
    prefix = _ext_id(ext_id)
    MOUNTS[prefix] = pathlib.Path(directory).resolve()
    EXTENSIONS[:] = [e for e in EXTENSIONS if e["id"] != ext_id] + [{"id": ext_id, "label": label, "url": prefix}]
    if visible is None:
        GATES.pop(ext_id, None)
    else:
        GATES[ext_id] = visible


def add_ui(ext_id, directory, script="ui.js", style=None):
    """Serve `directory` at /ext/<ext_id>/ and load its script (and stylesheet) into the main page once it has started.

    The script finds window.NPCForge (see web/app.js). Use an id that no add_page call uses: both mount a folder at /ext/<id>/.
    """
    prefix = _ext_id(ext_id)
    root = pathlib.Path(directory).resolve()
    for name in (script, style):
        if name and not (EXT_FILE.match(name) and (root / name).is_file()):
            raise ValueError(f"{name!r} is not a .js or .css file in {root}")
    MOUNTS[prefix] = root
    UI[:] = [u for u in UI if u["id"] != ext_id] + [{"id": ext_id, "script": prefix + script, **({"style": prefix + style} if style else {})}]


def add_guard(fn):
    """Register fn(npc) -> None or a reason. It runs before any character is saved, rolled or drawn; a reason refuses it."""
    GUARDS.append(fn)


def reset_extensions():
    """Forget everything an extension registered (for tests). Routes are not removed."""
    for registry in (EXTENSIONS, UI, GUARDS, roll.EXTRA_SETTINGS, jobsmod.PORTRAIT_ENGINES, bodymaker.EXTRA_CLOTHES):
        registry.clear()
    MOUNTS.clear()
    GATES.clear()
    for steps in bodymaker.BUILD_STEPS.values():
        steps.clear()


def check_npc(npc, *, require_adult=False):
    """Refuse a character that belongs to a switched-off section or that an extension's guard rules out. Returns it."""
    if npc.get("setting") in roll.hidden_setting_ids():
        raise ApiError(403, "That character belongs to a section that is switched off.")
    if require_adult or npc.get("adult") is True or npc.get("setting") in roll.extension_adult_settings():
        problem = roll.adult_problem(npc)
        if problem:
            raise ApiError(400, problem)
    for guard in GUARDS:
        try:
            problem = guard(copy.deepcopy(npc))
        except Exception:                                # fail closed: a check that cannot run must not wave anything through
            traceback.print_exc()
            problem = "A safety check could not run, so nothing was made."
        if problem:
            raise ApiError(400, str(problem))
    return npc


def _extension_route(method, pattern):
    if not pattern.startswith("/api/ext/"):
        raise ValueError("Extension routes must be under /api/ext/. Core routes cannot be replaced.")
    return route(method, f"(?=/api/ext/)(?:{pattern})")


def _extension_portrait(fn, *, setting=None):
    if setting not in roll.extension_adult_settings():
        raise ValueError("An extension portrait engine needs a registered extension setting with the core age check.")

    def checked(**context):
        npc = context["npc"]
        if context["setting"] != setting:
            return None
        try:
            check_npc(npc, require_adult=True)
            result = fn(**{**context, "npc": copy.deepcopy(npc), "prompt": copy.deepcopy(context["prompt"])})
            check_npc(npc, require_adult=True)
        except ApiError as error:
            raise ValueError(error.message) from None
        return result

    jobsmod.add_portrait_engine(checked)


def make_host(root=None, app=None):
    """What register(host) receives. `root` is where an extension keeps its own files (tests pass a temp folder)."""
    app = app or current_app()
    return types.SimpleNamespace(route=_extension_route, ApiError=ApiError, Raw=Raw, add_page=add_page, add_ui=add_ui, add_guard=add_guard,
                                 add_settings=lambda directory, visible=None: roll.add_settings_dir(directory, visible, adult_only=True),
                                 add_portrait_engine=_extension_portrait, add_clothes_choice=bodymaker.add_clothes_choice, check_npc=check_npc,
                                 add_body_build_step=bodymaker.add_build_step,
                                 PortraitFallback=jobsmod.PortraitFallback, app=app, cfg=app.cfg, comfy=app.comfy, lib=app.lib,
                                 jobs=app.jobs,
                                 root=pathlib.Path(root) if root else cfgmod.ROOT)


def load_extensions(directory=None, app=None, skip=()):
    """Load every <directory>/<name>/__init__.py that defines register(host), except the names in `skip`. Returns the names
    that loaded.

    A broken extension is reported on the console and skipped: it must never stop NPC Forge from starting.
    """
    directory = pathlib.Path(directory) if directory else EXT_DIR
    loaded = []
    if not directory.is_dir():
        return loaded
    host = make_host(app=app)
    for folder in sorted(p for p in directory.iterdir() if (p / "__init__.py").is_file() and not p.name.startswith("_")):
        if folder.name in skip:
            print(f"Extension {folder.name!r} in {directory} was skipped: NPC Forge ships one of that name.", file=sys.stderr)
            continue
        name = f"npcgen_ext_{re.sub(r'[^a-z0-9_]', '_', folder.name.lower())}"
        # Registration is a transaction across every host registry. A broken extension must not leave a route, page, guard,
        # setting, portrait hook or choice of clothes behind while being reported as skipped.
        before = (list(ROUTES), list(EXTENSIONS), dict(MOUNTS), dict(GATES), list(UI), list(GUARDS),
                  list(roll.EXTRA_SETTINGS), list(jobsmod.PORTRAIT_ENGINES), dict(bodymaker.EXTRA_CLOTHES),
                  {stage: dict(steps) for stage, steps in bodymaker.BUILD_STEPS.items()})
        try:
            spec = importlib.util.spec_from_file_location(name, folder / "__init__.py", submodule_search_locations=[str(folder)])
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            module.register(host)
            loaded.append(folder.name)
        except Exception:
            routes, extensions, mounts, gates, ui, guards, settings, portraits, choices, build_steps = before
            ROUTES[:] = routes
            EXTENSIONS[:] = extensions
            MOUNTS.clear()
            MOUNTS.update(mounts)
            GATES.clear()
            GATES.update(gates)
            UI[:] = ui
            GUARDS[:] = guards
            roll.EXTRA_SETTINGS[:] = settings
            jobsmod.PORTRAIT_ENGINES[:] = portraits
            bodymaker.EXTRA_CLOTHES.clear()
            bodymaker.EXTRA_CLOTHES.update(choices)
            for stage, steps in bodymaker.BUILD_STEPS.items():
                steps.clear()
                steps.update(build_steps[stage])
            sys.modules.pop(name, None)
            traceback.print_exc()
            print(f"Extension {folder.name!r} failed to load and was skipped.", file=sys.stderr)
    return loaded
