"""scripts/repair_venv.py: a moved copy's .venv is pointed at the Python beside it, and nothing else is touched."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("repair_venv", ROOT / "scripts" / "repair_venv.py")
repair_venv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(repair_venv)

OLD = r"C:\Users\someone\FelsNPCForge"


def _copy(tmp_path, version="3.12.10", home=OLD + r"\python", bundled=True):
    root = tmp_path / "FelsNPCForge"
    (root / ".venv").mkdir(parents=True)
    if bundled:
        (root / "python").mkdir()
        (root / "python" / "python.exe").write_bytes(b"MZ")
    (root / ".venv" / "pyvenv.cfg").write_text(
        f"home = {home}\ninclude-system-site-packages = false\nversion = {version}\n"
        f"executable = {home}\\python.exe\ncommand = {home}\\python.exe -m venv {OLD}\\.venv\n", "utf-8")
    return root


def _cfg(root):
    return repair_venv._values((root / ".venv" / "pyvenv.cfg").read_text("utf-8").splitlines())


def test_a_moved_copy_is_pointed_at_its_own_python(tmp_path):
    root = _copy(tmp_path)
    note = repair_venv.repair(root, version=(3, 12))
    assert note and "was moved" in note and OLD in note
    values = _cfg(root)
    assert values["home"] == str(root / "python") and values["executable"] == str(root / "python" / "python.exe")
    assert values["command"] == f"{root / 'python' / 'python.exe'} -m venv {root / '.venv'}"
    assert values["version"] == "3.12.10" and values["include-system-site-packages"] == "false"
    assert repair_venv.repair(root, version=(3, 12)) is None                  # done once: the next start changes nothing


def test_a_copy_whose_python_is_still_there_is_left_alone(tmp_path):
    home = tmp_path / "elsewhere"
    home.mkdir()
    root = _copy(tmp_path, home=str(home))
    before = (root / ".venv" / "pyvenv.cfg").read_text("utf-8")
    assert repair_venv.repair(root, version=(3, 12)) is None
    assert (root / ".venv" / "pyvenv.cfg").read_text("utf-8") == before


def test_a_venv_made_from_another_python_version_is_left_alone(tmp_path):
    root = _copy(tmp_path, version="3.11.9")
    assert repair_venv.repair(root, version=(3, 12)) is None
    assert _cfg(root)["home"] == OLD + r"\python"


def test_a_copy_without_its_own_python_is_left_alone(tmp_path):
    root = _copy(tmp_path, bundled=False)
    assert repair_venv.repair(root, version=(3, 12)) is None


def test_start_bat_runs_it_with_the_folders_own_python_before_starting():
    lines = (ROOT / "start.bat").read_text("utf-8").splitlines()
    repair = next(i for i, line in enumerate(lines) if "repair_venv.py" in line)
    start = next(i for i, line in enumerate(lines) if r"scripts\start.py" in line)
    assert repair < start and r'"python\python.exe" scripts\repair_venv.py' in lines[repair]
