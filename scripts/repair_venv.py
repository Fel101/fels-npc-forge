r"""Point .venv at the Python beside it when NPC Forge's folder has been moved.

Setup.exe puts its own Python in python\ and makes .venv from it, and .venv\pyvenv.cfg names that Python by its full path. A
copy moved to another folder or drive (the RTX 5070 laptop, 2026-12-04: from C: to D:) then no longer starts: .venv's
python.exe looks for the old folder. start.bat runs this with python\python.exe before it starts NPC Forge. It changes
pyvenv.cfg only when the Python it names is gone, this folder has its own python\, and the two are the same Python version
(a .venv made from another Python is left alone). Standard library only.

The Start menu and desktop shortcuts still point at the old folder: start NPC Forge with start.bat in the new one, or run
Setup again to make new shortcuts.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _values(lines):
    out = {}
    for line in lines:
        key, sep, value = line.partition("=")
        if sep:
            out[key.strip().lower()] = value.strip()
    return out


def repair(root=ROOT, version=None):
    """A sentence when .venv\\pyvenv.cfg was pointed at root\\python, else None. `version` is (major, minor) of that Python
    (this one's, when it runs as start.bat runs it)."""
    root = Path(root)
    cfg = root / ".venv" / "pyvenv.cfg"
    bundled = root / "python"
    if not cfg.is_file() or not (bundled / "python.exe").is_file():
        return None
    lines = cfg.read_text(encoding="utf-8").splitlines()
    values = _values(lines)
    home = values.get("home")
    if not home or Path(home).is_dir() or Path(home) == bundled:
        return None
    made_with = (values.get("version_info") or values.get("version") or "").split(".")[:2]
    version = version or sys.version_info[:2]
    if made_with != [str(part) for part in version]:
        return None
    changed = []
    for line in lines:
        key, sep, _value = line.partition("=")
        name = key.strip().lower()
        if sep and name == "home":
            line = f"home = {bundled}"
        elif sep and name == "executable":
            line = f"executable = {bundled / 'python.exe'}"
        elif sep and name == "command":
            line = f"command = {bundled / 'python.exe'} -m venv {root / '.venv'}"
        changed.append(line)
    cfg.write_text("\n".join(changed) + "\n", encoding="utf-8")
    return f"NPC Forge's folder was moved: .venv now uses the Python in {bundled} (it named {home}, which is gone)."


if __name__ == "__main__":
    note = repair()
    if note:
        print(note)
