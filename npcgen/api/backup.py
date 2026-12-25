"""Back up the library (npcgen/backup.py): the folder it goes into, making one, and how far it is."""
from .. import backup as backupmod, comfy_setup, config as cfgmod
from .core import ApiError, current_app, route


def _state(app):
    folder = app.cfg.get("backup_folder")
    there = bool(folder) and backupmod.pathlib.Path(folder).is_dir()
    return {"folder": folder, "there": there, "same_drive": backupmod.same_drive(folder, app.lib.root) if there else None,
            "last": backupmod.latest(folder) if there else None, "size": backupmod.library_size(app.lib.root), "library": str(app.lib.root),
            "run": app.backups.snapshot()}


@route("GET", "/api/backup")
def backup_status(q, body):
    """The folder backups go into, the newest one there, the library's size, and the backup being made. `?progress=1`: just the
    last, for polling while it runs."""
    app = current_app()
    return {"run": app.backups.snapshot()} if q.get("progress") == ["1"] else _state(app)


@route("POST", "/api/backup")
def backup_start(q, body):
    """Make a backup now, in the folder chosen before: one ZIP with the whole library and the settings. It goes on in the background."""
    app = current_app()
    try:
        return {"run": app.backups.start(app.cfg.get("backup_folder"))}
    except backupmod.BackupError as error:
        raise ApiError(error.status, str(error)) from None


@route("POST", "/api/backup/stop")
def backup_stop(q, body):
    """Stop the backup that is being made and remove what was written of it."""
    return {"run": current_app().backups.stop()}


@route("POST", "/api/backup/folder")
def backup_folder(q, body):
    """Where backups go: {"folder": "E:/Backups"}, {"pick": true} to choose it with this computer's own folder picker (refused when
    NPC Forge needs a password, as the picker would open on the server's screen), or {"folder": null} to forget it. Saved in
    config.json as "backup_folder"."""
    app = current_app()
    folder = body.get("folder")
    if body.get("pick") is True:
        if getattr(app, "password_needed", False):
            raise ApiError(403, "The folder picker opens on the computer NPC Forge runs on, so it is not offered over the network. "
                                "Type the folder instead.")
        try:
            folder = comfy_setup.pick_folder("Choose the folder the backup goes into, best on another drive", new_folder=True)
        except comfy_setup.SetupError as error:
            raise ApiError(error.status, str(error)) from None
        if folder is None:
            return _state(app)
    try:
        value = None if folder is None else str(backupmod.check_folder(folder, app.lib.root))
    except backupmod.BackupError as error:
        raise ApiError(error.status, str(error)) from None
    try:
        cfgmod.save_setting("backup_folder", value)
    except (OSError, ValueError) as error:
        raise ApiError(500, f"NPC Forge could not save the folder in config.json ({error}). Check that the NPC Forge folder can be "
                            "written to, then try again.") from None
    if value is None:
        app.cfg.pop("backup_folder", None)
    else:
        app.cfg["backup_folder"] = value
    return _state(app)
