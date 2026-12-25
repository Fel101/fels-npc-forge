"""Set up ComfyUI (npcgen/comfy_setup.py, docs/comfyui-setup.md), and the model files in its folders."""
from .. import comfy_setup, config as cfgmod, hardware, import3d, three_d
from .core import ApiError, current_app, route


@route("GET", "/api/import-3d/sources")
def import_sources(q, body):
    """The GLB files ComfyUI can see (its output and input folders), newest first, for the Import a 3D model list."""
    comfy = current_app().comfy
    if not comfy.health().get("online"):
        raise ApiError(502, "ComfyUI is not running, so its folders cannot be listed")
    return {"sources": import3d.list_sources(comfy), "missing": three_d.import_availability(comfy)["missing"]}


@route("GET", "/api/import-3d/inspect")
def import_inspect(q, body):
    """What is inside one of those files, read from its first bytes: faces, whether it has colour, whether it stands up,
    and whether it would be closed and simplified by default."""
    try:
        model_file, info = import3d.resolve(current_app().comfy, q.get("model_file", [""])[0])
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {**info, "model_file": model_file, "clean": import3d.default_clean(info)}


def _setup_place(app):
    return comfy_setup.locate(app.comfy, app.cfg.get("comfy_folder"))


def _setup_error(error):
    return ApiError(error.status, str(error))


@route("GET", "/api/comfy-setup")
def comfy_setup_status(q, body):
    """Where ComfyUI is, what each tier needs, what is there already and the install in progress. `?progress=1`: just the
    install, for polling while it runs."""
    app = current_app()
    if q.get("progress") == ["1"]:
        return {"install": app.comfy_setup.snapshot()}
    pc = hardware.your_pc()
    return comfy_setup.status(app.comfy, _setup_place(app), app.comfy.models, pc["tier"], app.comfy_setup, pc["ram_mb"])


@route("POST", "/api/comfy-setup/folder")
def comfy_setup_folder(q, body):
    """The ComfyUI folder Set up ComfyUI uses when ComfyUI is not running: {"folder": "D:/ComfyUI"}, {"pick": true} to choose it
    with this computer's own folder picker (refused when NPC Forge needs a password, as the picker would open on the server's
    screen), or {"folder": null} to forget it. Saved in config.json as "comfy_folder"."""
    app = current_app()
    folder = body.get("folder")
    if body.get("pick") is True:
        if getattr(app, "password_needed", False):
            raise ApiError(403, "The folder picker opens on the computer NPC Forge runs on, so it is not offered over the network. "
                                "Type the folder under Details instead.")
        try:
            folder = comfy_setup.pick_folder()
        except comfy_setup.SetupError as error:
            raise _setup_error(error) from None
        if folder is None:
            return {"folder": app.cfg.get("comfy_folder"), "changed": False}
    elif folder is not None and not isinstance(folder, str):
        raise ApiError(400, "folder must be the ComfyUI folder, or null to forget it.")
    try:
        value = None if folder is None else str(comfy_setup.comfy_folder(folder))
        cfgmod.save_setting("comfy_folder", value)
    except comfy_setup.SetupError as error:
        raise _setup_error(error) from None
    except (OSError, ValueError) as error:
        raise ApiError(500, f"NPC Forge could not save the folder in config.json ({error}). Check that the NPC Forge folder can be "
                            "written to, then try again.") from None
    if value is None:
        app.cfg.pop("comfy_folder", None)
    else:
        app.cfg["comfy_folder"] = value
    return {"folder": value, "changed": True}


@route("POST", "/api/comfy-setup/install")
def comfy_setup_install(q, body):
    """Install the parts in {"parts": ["image:zimage", ...], "yes": true}: check the files already there against their pinned
    SHA-256, download what is missing from its pinned Hugging Face commit, and copy NPC Forge's own nodes into custom_nodes.
    Nothing happens without "yes": true. Answers the install as it starts; GET /api/comfy-setup?progress=1 follows it."""
    parts = body.get("parts")
    if not isinstance(parts, list) or not all(isinstance(p, str) for p in parts):
        raise ApiError(400, "parts must be a list of part ids, as GET /api/comfy-setup lists them.")
    app = current_app()
    try:
        return {"install": app.comfy_setup.start(_setup_place(app), parts, app.comfy.models, app.comfy, yes=body.get("yes"))}
    except comfy_setup.SetupError as error:
        raise _setup_error(error) from None


@route("POST", "/api/comfy-setup/stop")
def comfy_setup_stop(q, body):
    """Stop the install. What arrived of a download is kept, and the next install carries on from there."""
    return {"install": current_app().comfy_setup.stop()}
