"""Back up the library: everything in its folder, and the settings, as one ZIP in a folder the person chose (docs/files.md).

The trash brings back a character deleted by mistake; it does not help when a disk breaks. A backup is made in a thread of its own
while NPC Forge goes on working. It is written under a temporary name, read back in full, and only then gets its real name, so a
file called npc-forge-backup-... is always a whole one. Nothing is ever deleted: older backups are the person's to clear out.
"""
import datetime
import json
import os
import pathlib
import re
import shutil
import threading
import time
import traceback
import zipfile

from . import __version__, atomic, config

NAME_RE = re.compile(r"^npc-forge-backup-(\d{8})-(\d{6})\.zip$")
LEFT_OUT = {".npcforge-jobs.json"}          # the queue: in a restored library its old jobs would start again
TEMPORARY = (".tmp", ".part")               # half-written files, which get their real name when they are whole
PACKED = {".json", ".txt", ".csv", ".srt", ".md", ".html", ".gltf"}   # the rest (pictures, sound, models) hardly gets smaller
IN_MEMORY = 256 * 1048576                   # a character's files up to this are read together, so they belong to one moment
TRIES = 5                                   # ... again when something changed while they were read
CHUNK = 1048576
SPARE = 50 * 1048576                        # left free on the drive
ACTIVE = ("copying", "checking", "stopping")

README = """This is a backup of an NPC Forge library, made {made} by NPC Forge {version}.

library        everything in the library folder: characters, items, creatures, scenes, cast packs, voices and the trash
config.json    your settings, when you had changed any (without the network password)

To bring everything back:

1. Close NPC Forge.
2. Open the library folder. When this backup was made it was
   {root}
   If there is anything in it that you want to keep, move that somewhere else first.
3. Copy what is in this ZIP's library folder into it.
4. Start NPC Forge.

To bring back one character, copy only its folder (its name starts with the character's name).
"""


class BackupError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Stopped(Exception):
    pass


def size_words(size):
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6))} MB"


def _files(unit):
    """[(path, size, time of the last change)] of a file, or of every file in a folder."""
    if unit.is_file():
        found = [unit]
    else:
        found = [pathlib.Path(folder) / name for folder, _, names in os.walk(unit) for name in names]
    out = []
    for path in sorted(found):
        if path.suffix.lower() not in TEMPORARY:
            stat = path.stat()
            out.append((path, stat.st_size, stat.st_mtime_ns))
    return out


def _units(root):
    """What is copied as one: each character's folder, each file, and in the library's own folders (.trash, .npcforge-items...)
    each thing in them."""
    for entry in sorted(root.iterdir()):
        if entry.name in LEFT_OUT or entry.suffix.lower() in TEMPORARY:
            continue
        if entry.name.startswith(".") and entry.is_dir():
            yield from sorted(entry.iterdir())
        else:
            yield entry


def library_size(root):
    total = 0
    for unit in _units(pathlib.Path(root)):
        try:
            total += sum(size for _, size, _ in _files(unit))
        except FileNotFoundError:               # deleted at this moment
            continue
    return total


def check_folder(folder, root):
    """The folder as a path, or BackupError: it has to exist, and not be inside the library it is a copy of."""
    if not isinstance(folder, str) or not folder.strip():
        raise BackupError("Choose the folder the backup goes into first.")
    path = pathlib.Path(folder.strip().strip('"'))
    if not path.is_absolute():
        raise BackupError("Give the whole path of the folder, for example E:\\Backups.")
    if not path.is_dir():
        raise BackupError(f"There is no folder {path} now. If it is on another drive, connect that drive, or choose another folder.")
    path, root = path.resolve(), pathlib.Path(root).resolve()
    if path == root or path.is_relative_to(root):
        raise BackupError("That folder is inside the library itself. Choose one outside it, best on another drive.")
    return path


def latest(folder):
    """The newest backup in a folder: {"name", "size", "made"}, or None."""
    try:
        names = sorted((p for p in pathlib.Path(folder).iterdir() if NAME_RE.match(p.name)), key=lambda p: p.name)
        if not names:
            return None
        day, clock = NAME_RE.match(names[-1].name).groups()
        made = datetime.datetime.strptime(day + clock, "%Y%m%d%H%M%S").isoformat(timespec="seconds")
        return {"name": names[-1].name, "size": names[-1].stat().st_size, "made": made}
    except (OSError, ValueError):
        return None


def _settings():
    """config.json as it goes into the backup: without the password that protects NPC Forge on a network. None: there is none."""
    try:
        saved = json.loads(config.config_file().read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict):
        return None
    saved.pop("auth_token", None)
    return json.dumps(saved, indent=2, ensure_ascii=False).encode("utf-8")


class Backups:
    """One backup at a time, in a thread of its own."""

    def __init__(self, root):
        self.root = pathlib.Path(root)
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._job = {"state": "idle"}

    def snapshot(self):
        with self.lock:
            return dict(self._job)

    def _note(self, **changes):
        with self.lock:
            self._job.update(changes)

    def start(self, folder):
        folder = check_folder(folder, self.root)
        with self.lock:
            if self._job["state"] in ACTIVE:
                raise BackupError("A backup is being made already.", 409)
            self._stop.clear()
            self._job = {"state": "copying", "folder": str(folder), "bytes_done": 0, "bytes_total": 0, "characters": 0, "name": None,
                         "size": None, "message": None}
            self._thread = threading.Thread(target=self._work, args=(folder,), name="library-backup", daemon=True)
            self._thread.start()
            return dict(self._job)

    def stop(self):
        """Stop the backup that is being made; what was written of it is removed."""
        with self.lock:
            if self._job["state"] in ACTIVE:
                self._job["state"] = "stopping"
                self._stop.set()
            return dict(self._job)

    def close(self, timeout=10):
        self.stop()
        if self._thread is not None:
            self._thread.join(timeout)

    # ---- the thread ------------------------------------------------------------------------------------------------------
    def _work(self, folder):
        made = datetime.datetime.now()
        final = folder / f"npc-forge-backup-{made:%Y%m%d-%H%M%S}.zip"
        part = final.with_name(final.name + ".part")
        try:
            total = library_size(self.root)
            self._note(bytes_total=total)
            free = _free(folder)
            if free < total + SPARE:
                raise BackupError(f"The backup needs up to {size_words(total + SPARE)}, and {folder} has {size_words(free)} free. "
                                  "Make room there, or choose another folder.")
            try:
                out = open(part, "xb")
            except OSError as error:
                raise BackupError(f"NPC Forge cannot write in {folder} ({error.strerror or error}). Choose another folder.") from None
            with out:
                with zipfile.ZipFile(out, "w") as z:
                    self._fill(z, made)
                out.flush()
                os.fsync(out.fileno())
            self._carry_on("checking")
            self._check(part)
            os.replace(part, final)
            self._note(state="done", name=final.name, size=final.stat().st_size)
        except Stopped:
            self._remove(part)
            self._note(state="stopped", message="Stopped. Nothing was kept of this backup.")
        except BackupError as error:
            self._remove(part)
            self._note(state="failed", message=str(error))
        except Exception as error:              # a drive that was pulled out, a file that cannot be read: say so, and be ready for another try
            if not isinstance(error, (OSError, zipfile.BadZipFile)):
                traceback.print_exc()
            self._remove(part)
            self._note(state="failed", message=f"The backup could not be finished: {getattr(error, 'strerror', None) or error}. "
                                               "Nothing in your library was changed.")

    def _carry_on(self, state=None):
        """Raise Stopped when Stop was pressed; else go on to the next state."""
        with self.lock:
            if self._stop.is_set():
                raise Stopped
            if state:
                self._job.update(state=state, bytes_done=0)

    @staticmethod
    def _remove(part):
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass

    def _fill(self, z, made):
        z.writestr(_entry("Read me first.txt", made.timestamp(), True), README.format(
            made=f"{made:%d %B %Y at %H:%M}", version=__version__, root=self.root).replace("\n", "\r\n"))
        settings = _settings()
        if settings is not None:
            z.writestr(_entry("config.json", made.timestamp(), True), settings)
        copied = set()
        for _ in range(2):                      # the second time for what appeared or moved (into the trash) while the first went on
            for unit in _units(self.root):
                if unit not in copied:
                    self._carry_on()
                    copied.add(unit)
                    self._copy(z, unit)

    def _copy(self, z, unit):
        files, held = self._read(unit)
        for index, (path, size, changed) in enumerate(files):
            entry = _entry("library/" + path.relative_to(self.root).as_posix(), changed / 1e9, path.suffix.lower() in PACKED)
            if held is not None:
                z.writestr(entry, held[index])
            else:
                with open(path, "rb") as source, z.open(entry, "w", force_zip64=True) as target:
                    while block := source.read(CHUNK):
                        self._carry_on()
                        target.write(block)
            with self.lock:
                self._job["bytes_done"] = min(self._job["bytes_done"] + size, self._job["bytes_total"])
        if unit.parent == self.root and any(path == unit / "npc.json" for path, _, _ in files):
            with self.lock:
                self._job["characters"] += 1

    def _read(self, unit):
        """(files, what is in them), read again when one was saved meanwhile. What is in them is None for more than is held in memory."""
        files, held = [], None
        for again in range(TRIES):
            if again:
                time.sleep(0.2)
            try:
                before = _files(unit)
                if sum(size for _, size, _ in before) > IN_MEMORY:
                    return before, None
                read = [atomic.read_bytes(path) for path, _, _ in before]
                if _files(unit) == before:
                    return before, read
                files, held = before, read
            except FileNotFoundError:
                if not unit.exists():           # deleted, or moved to the trash, which is looked through once more at the end
                    return [], []
        if held is None:
            raise BackupError(f"{unit.name} kept changing while it was copied. Wait for the work on it to finish, then try again.")
        return files, held                      # it is being worked on: each file is whole, as it was last

    def _check(self, part):
        """Read the whole ZIP back: each file in it carries a checksum, which has to be right."""
        with zipfile.ZipFile(part) as z:
            entries = z.infolist()
            self._note(bytes_total=sum(entry.file_size for entry in entries))
            for entry in entries:
                with z.open(entry) as packed:
                    while block := packed.read(CHUNK):
                        self._carry_on()
                        with self.lock:
                            self._job["bytes_done"] += len(block)


def _entry(name, seconds, packed):
    moment = time.localtime(max(seconds, 315619200))          # a ZIP knows no time before 1980
    entry = zipfile.ZipInfo(name, moment[:6])
    entry.compress_type = zipfile.ZIP_DEFLATED if packed else zipfile.ZIP_STORED
    return entry


def _free(folder):                          # tests replace this
    return shutil.disk_usage(folder).free


def same_drive(folder, root):
    try:
        return os.stat(folder).st_dev == os.stat(root).st_dev
    except OSError:
        return None
