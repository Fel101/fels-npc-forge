"""Shared test set-up."""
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
