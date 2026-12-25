"""The Library's search looks through what is written about a character: the bio, manner, looks and dialogue (npcgen/textsearch.py)."""
import threading
import types

import pytest

from npcgen import roll, textsearch
from npcgen.library import Library

BIO = ("Grew up on the river and has run the last ferry before the salt marsh for thirty years, in every weather, for anyone who "
       "pays in copper and does not ask about the lantern she keeps burning at the far bank. Her brother went out one night to put it out and was never seen again.")


def sheet(first="Mara", **more):
    return {"setting": "fantasy", "style": "semi_real", "seed": 1, "freeform": False,
            "profile": {"first_name": first, "last_name": "Test", "age": 50, "gender": "female", "occupation": "ferrywoman", "bio": BIO,
                        "goal": "win back the ferry", "hobbies": ["carving", "salt fish"]},
            "appearance": {"outfit": "an oilskin coat", "hair": "grey braid"}, **more}


def lines(*texts):
    return {"lines": {"greeting": [{"id": str(n), "text": text} for n, text in enumerate(texts)]}}


def look(query, npc):
    return textsearch.look(textsearch.texts(npc), textsearch.words(query))


def test_each_word_is_found_wherever_it_is_and_the_text_around_it_is_shown():
    hit = look("LANTERN boots", sheet(dialogue=lines("Mind the step.", "The marsh takes boots.")))
    assert hit["words"] == ["lantern", "boots"]
    assert [(p["label"], p["words"]) for p in hit["parts"]] == [("Bio", ["lantern"]), ("Dialogue", ["boots"])]
    around = hit["parts"][0]["text"]
    assert "lantern" in around and around.startswith("…") and around.endswith("…") and len(around) < 150
    assert all(word in BIO.split() for word in around.strip("…").split())                     # (cut between words, never inside one)
    assert hit["parts"][1]["text"] == "The marsh takes boots."


def test_one_text_with_all_the_words_is_enough():
    hit = look("salt carving", sheet())
    assert hit["parts"] == [{"label": "Hobbies", "text": "carving, salt fish", "words": ["salt", "carving"]}]


def test_a_word_is_found_where_it_begins_one():
    npc = sheet(dialogue=lines("My greatest fear? A heart-shaped trap. Élan, and salt-stained boots."))
    assert look("test art", npc) is None and look("ear", npc) is None
    assert look("great trap stain élan", npc)["words"] == ["great", "trap", "stain", "élan"]


@pytest.mark.parametrize("query", ["", "   ", "unicorn", "ferry("])
def test_nothing_is_found_for_nothing(query):
    assert look(query, sheet()) is None


def test_a_described_character_is_found_by_its_description():
    npc = sheet(freeform=True)
    npc["appearance"]["extra"] = "A one-eyed heron keeper"
    assert look("heron", npc)["parts"][0]["label"] == "Description"


@pytest.mark.parametrize("odd", [{"dialogue": None}, {"dialogue": []}, {"dialogue": {"lines": []}}, {"dialogue": {"lines": {"a": None, "b": ["ferry"], "c": [{"id": 1}]}}}])
def test_a_record_written_by_hand_does_not_break_the_search(odd):
    assert look("ferry", sheet(**odd))["words"] == ["ferry"]


def test_the_library_knows_what_was_written_last(tmp_path):
    lib = Library(tmp_path)
    npc_id = lib.create(sheet())["id"]
    found = lambda query: list(lib.search(query)["found"])      # noqa: E731
    assert found("lantern") == [npc_id] and found("boots") == []
    lib.update(npc_id, lambda n: n.update(dialogue=lines("The marsh takes boots.")))
    assert found("boots") == [npc_id] and list(Library(tmp_path).search("boots")["found"]) == [npc_id]        # (and after a restart)
    lib.delete(npc_id)
    assert found("boots") == []
    lib.restore(npc_id)
    assert found("boots") == [npc_id]
    assert lib.search("boots", hidden={"fantasy"})["found"] == {} and lib.search("")["found"] == {}


def test_the_route_leaves_out_the_characters_of_a_section_that_is_switched_off(tmp_path, monkeypatch):
    from npcgen.api import characters
    lib = Library(tmp_path)
    npc_id = lib.create(sheet())["id"]
    monkeypatch.setattr(characters, "current_app", lambda: types.SimpleNamespace(lib=lib))
    assert list(characters.search_library({"q": ["lantern bank"]}, None)["found"]) == [npc_id]
    assert characters.search_library({}, None) == {"words": [], "found": {}}
    monkeypatch.setattr(roll, "hidden_setting_ids", lambda: {"fantasy"})
    assert characters.search_library({"q": ["lantern"]}, None)["found"] == {}


def test_searching_while_characters_are_saved(tmp_path):
    lib, problems = Library(tmp_path), []
    ids = [lib.create(sheet(f"M{n}"))["id"] for n in range(8)]

    def save():
        try:
            for n in range(15):
                for npc_id in ids:
                    lib.update(npc_id, lambda npc: npc.update(dialogue=lines(f"line {n}")))
        except Exception as error:
            problems.append(error)
    thread = threading.Thread(target=save)
    thread.start()
    while thread.is_alive():
        assert len(lib.search("lantern")["found"]) == len(ids)
    thread.join()
    assert problems == [] and len(lib.search("line")["found"]) == len(ids)
