"""The library as one ZIP on another drive (npcgen/backup.py): whole, checked, and good to go back to."""
import copy
import datetime
import json
import shutil
import threading
import time
import types
import zipfile

import pytest

from npcgen import backup, comfy_setup, config
from npcgen.api import core
from npcgen.api import backup as routes
from npcgen.backup import BackupError, Backups
from npcgen.library import Library

SHEET = {"setting": "modern", "style": "semi_real", "seed": 1, "freeform": False, "appearance": {}}


def wait(backups, *states, seconds=20):
    end = time.monotonic() + seconds
    while backups.snapshot()["state"] not in states:
        assert time.monotonic() < end, backups.snapshot()
        time.sleep(0.01)
    return backups.snapshot()


@pytest.fixture
def world(tmp_path):
    lib = Library(tmp_path / "library")
    for name in ("Ada", "Bo", "Cy"):
        npc = lib.create({**copy.deepcopy(SHEET), "profile": {"first_name": name, "last_name": "Test"}})
        lib.write_asset(npc["id"], "portrait.png", b"PNG " + name.encode() * 5000)
        lib.write_asset(npc["id"], "expressions/happy.png", b"PNG happy")
    ids = {n["name"].split()[0]: n["id"] for n in lib.list()}
    lib.delete(ids["Cy"])
    (lib.root / ".npcforge-items" / "sword-000001").mkdir(parents=True)
    (lib.root / ".npcforge-items" / "sword-000001" / "item.json").write_text('{"id": "sword-000001"}', "utf-8")
    (lib.root / ".npcforge-projects.json").write_text("[]", "utf-8")
    (lib.root / ".npcforge-jobs.json").write_text('[{"id": "old"}]', "utf-8")
    (lib.root / ids["Ada"] / "npc.tmp").write_text("half", "utf-8")
    target = tmp_path / "usb"
    target.mkdir()
    return types.SimpleNamespace(lib=lib, ids=ids, target=target, backups=Backups(lib.root), tmp=tmp_path)


def contents(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_a_backup_has_everything_and_brings_it_back(world, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", world.tmp / "config.json")
    (world.tmp / "config.json").write_text(json.dumps({"auth_token": "a-secret-password", "gpu": {"unload_external_models": False}}), "utf-8")
    world.backups.start(str(world.target))
    done = wait(world.backups, "done", "failed")
    assert done["state"] == "done" and done["characters"] == 2 and done["bytes_done"] == done["bytes_total"]
    (made,) = world.target.iterdir()
    assert made.name == done["name"] and backup.NAME_RE.match(made.name) and made.stat().st_size == done["size"]
    with zipfile.ZipFile(made) as z:
        names = z.namelist()
        assert len(names) == len(set(names))
        assert "secret" not in z.read("config.json").decode() and json.loads(z.read("config.json"))["gpu"] == {"unload_external_models": False}
        assert str(world.lib.root) in z.read("Read me first.txt").decode() and "Close NPC Forge" in z.read("Read me first.txt").decode()
        z.extractall(world.tmp / "unpacked")
    # what the steps in it say: copy its library folder into an empty one
    shutil.copytree(world.tmp / "unpacked" / "library", world.tmp / "new library")
    expected = {name: data for name, data in contents(world.lib.root).items() if name != ".npcforge-jobs.json" and not name.endswith(".tmp")}
    assert contents(world.tmp / "new library") == expected
    again = Library(world.tmp / "new library")
    assert {n["name"] for n in again.list()} == {"Ada Test", "Bo Test"} and [t["name"] for t in again.trashed()] == ["Cy Test"]
    assert again.restore(world.ids["Cy"])["name"] == "Cy Test"
    assert backup.latest(world.target)["name"] == made.name


def test_a_backup_is_not_called_one_until_it_was_read_back(world, monkeypatch):
    seen = []
    real = Backups._check
    monkeypatch.setattr(Backups, "_check", lambda self, part: (seen.extend(p.name for p in world.target.iterdir()), real(self, part)))
    world.backups.start(str(world.target))
    assert wait(world.backups, "done", "failed")["state"] == "done"
    assert len(seen) == 1 and seen[0].endswith(".zip.part")


def test_a_backup_that_was_written_wrong_is_thrown_away(world, monkeypatch):
    real = Backups._check

    def spoiled(self, part):
        data = bytearray(part.read_bytes())
        at = data.index(b"PNG AdaAda") + 40
        data[at] ^= 0xFF
        part.write_bytes(data)
        real(self, part)
    monkeypatch.setattr(Backups, "_check", spoiled)
    world.backups.start(str(world.target))
    failed = wait(world.backups, "done", "failed")
    assert failed["state"] == "failed" and "could not be finished" in failed["message"] and list(world.target.iterdir()) == []


def test_stop_leaves_nothing_behind_and_another_can_be_made(world, monkeypatch):
    here, on = threading.Event(), threading.Event()
    real = Backups._copy

    def slow(self, z, unit):
        real(self, z, unit)
        here.set()
        on.wait(10)
    monkeypatch.setattr(Backups, "_copy", slow)
    world.backups.start(str(world.target))
    assert here.wait(10)
    with pytest.raises(BackupError, match="already"):
        world.backups.start(str(world.target))
    assert world.backups.stop()["state"] == "stopping"
    on.set()
    assert wait(world.backups, "stopped")["message"].startswith("Stopped") and list(world.target.iterdir()) == []
    world.backups.start(str(world.target))
    assert wait(world.backups, "done", "failed")["state"] == "done"


def test_what_is_saved_or_moved_while_it_is_copied_is_whole(world, monkeypatch):
    """A character saved in the middle of its own copying is read again, and one deleted or made meanwhile is still in the backup."""
    ada, bo = world.ids["Ada"], world.ids["Bo"]
    real, did = backup.atomic.read_bytes, []

    def read(path):
        data = real(path)
        if path.parent.name == ada and path.name == "npc.json" and not did:
            did.append(1)
            world.lib.write_asset(ada, "portrait.png", b"PNG the new one")
            world.lib.update(ada, lambda n: n["profile"].update(last_name="Changed"))
            world.lib.delete(bo)
            world.lib.create({**copy.deepcopy(SHEET), "profile": {"first_name": "Zed", "last_name": "New"}})
        return data
    monkeypatch.setattr(backup.atomic, "read_bytes", read)
    world.backups.start(str(world.target))
    assert wait(world.backups, "done", "failed")["state"] == "done"
    with zipfile.ZipFile(next(world.target.iterdir())) as z:
        assert json.loads(z.read(f"library/{ada}/npc.json"))["profile"]["last_name"] == "Changed"
        assert z.read(f"library/{ada}/portrait.png") == b"PNG the new one"
        names = z.namelist()
    assert any(name.startswith(f"library/.trash/{bo}--") for name in names) and any(name.startswith("library/zed-new-") for name in names)
    assert len(names) == len(set(names))


def test_a_character_too_big_for_memory_is_copied_a_piece_at_a_time(world, monkeypatch):
    monkeypatch.setattr(backup, "IN_MEMORY", 10)
    monkeypatch.setattr(backup, "CHUNK", 1000)
    world.backups.start(str(world.target))
    assert wait(world.backups, "done", "failed")["state"] == "done"
    with zipfile.ZipFile(next(world.target.iterdir())) as z:
        assert z.read(f"library/{world.ids['Ada']}/portrait.png") == b"PNG " + b"Ada" * 5000


def test_no_room_is_said_before_anything_is_written(world, monkeypatch):
    monkeypatch.setattr(backup, "_free", lambda folder: 1000)
    world.backups.start(str(world.target))
    failed = wait(world.backups, "done", "failed")
    assert failed["state"] == "failed" and "free" in failed["message"] and list(world.target.iterdir()) == []


@pytest.mark.parametrize(("folder", "says"), [(None, "Choose the folder"), ("  ", "Choose the folder"), ("backups", "whole path"),
                                              ("{tmp}/gone", "connect that drive"), ("{tmp}/library", "inside the library"),
                                              ("{tmp}/library/.trash", "inside the library")])
def test_a_folder_that_will_not_do_is_refused(world, folder, says):
    with pytest.raises(BackupError, match=says):
        world.backups.start(folder and folder.replace("{tmp}", str(world.tmp)))
    assert world.backups.snapshot() == {"state": "idle"}


def test_the_newest_backup_is_found_among_other_files(tmp_path):
    assert backup.latest(tmp_path) is None and backup.latest(tmp_path / "gone") is None
    for name in ("npc-forge-backup-20260102-030405.zip", "npc-forge-backup-20261224-195500.zip", "npc-forge-backup-20270101-000000.zip.part", "holiday.zip"):
        (tmp_path / name).write_bytes(b"12345")
    assert backup.latest(tmp_path) == {"name": "npc-forge-backup-20261224-195500.zip", "size": 5, "made": datetime.datetime(2026, 12, 24, 19, 55).isoformat()}


@pytest.fixture
def api(world, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_FILE", world.tmp / "config.json")
    app = types.SimpleNamespace(lib=world.lib, backups=world.backups, cfg={}, password_needed=False)
    monkeypatch.setattr(routes, "current_app", lambda: app)
    return app


def test_the_routes_remember_the_folder_and_make_a_backup(api, world, monkeypatch):
    state = routes.backup_status({}, None)
    assert state["folder"] is None and state["there"] is False and state["size"] > 30000 and state["run"] == {"state": "idle"}
    with pytest.raises(core.ApiError) as refused:
        routes.backup_start({}, {})
    assert refused.value.status == 400
    with pytest.raises(core.ApiError):
        routes.backup_folder({}, {"folder": str(world.lib.root)})
    state = routes.backup_folder({}, {"folder": str(world.target)})
    assert state["there"] and state["same_drive"] is True and state["last"] is None
    assert json.loads(config.config_file().read_text("utf-8")) == {"backup_folder": str(world.target.resolve())}
    assert routes.backup_start({}, {})["run"]["state"] in ("copying", "checking", "done")
    name = wait(world.backups, "done", "failed")["name"]
    assert routes.backup_status({}, None)["last"]["name"] == name and set(routes.backup_status({"progress": ["1"]}, None)) == {"run"}
    shutil.rmtree(world.target)                                     # the stick was pulled out
    state = routes.backup_status({}, None)
    assert state["folder"] and state["there"] is False and state["last"] is None
    assert routes.backup_folder({}, {"folder": None})["folder"] is None and json.loads(config.config_file().read_text("utf-8")) == {}


def test_the_folder_picker_asks_for_a_backup_folder_and_only_on_this_computer(api, world, monkeypatch):
    asked = []

    def run(command, **kwargs):
        asked.append(" ".join(command))
        return types.SimpleNamespace(returncode=0, stdout=str(world.target))
    monkeypatch.setattr(comfy_setup, "_run", run)
    assert routes.backup_folder({}, {"pick": True})["folder"] == str(world.target.resolve())
    assert "the backup goes into" in asked[0] and "ComfyUI" not in asked[0] and "{" + "title}" not in asked[0]
    monkeypatch.setattr(comfy_setup, "_run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=""))
    assert routes.backup_folder({}, {"pick": True})["folder"] == str(world.target.resolve())          # closed without a choice: as it was
    api.password_needed = True
    monkeypatch.setattr(comfy_setup, "_run", lambda *a, **k: pytest.fail("the picker must not open"))
    with pytest.raises(core.ApiError) as refused:
        routes.backup_folder({}, {"pick": True})
    assert refused.value.status == 403


def test_closing_the_app_stops_a_backup(world, monkeypatch):
    here = threading.Event()

    def forever(self, z, unit):
        here.set()
        while True:
            self._carry_on()
            time.sleep(0.01)
    monkeypatch.setattr(Backups, "_copy", forever)
    world.backups.start(str(world.target))
    assert here.wait(10)
    world.backups.close()
    assert world.backups.snapshot()["state"] == "stopped" and list(world.target.iterdir()) == []
