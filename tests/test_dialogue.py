import json
import re

import pytest

from npcgen import dialogue


def test_local_dialogue_pack_uses_profile_details_and_keeps_voice_provenance():
    npc = {"id": "mira-vale-123456", "profile": {
        "first_name": "Mira", "last_name": "Vale", "occupation": "clockmaker", "goal": "restore the old observatory",
        "hobbies": ["stargazing"], "quirk": "counts every gear twice", "peeve": "people touching the lenses",
        "speech": "careful and exact", "demeanor": "warm but guarded",
    }}
    pack = dialogue.generate(npc)
    all_lines = " ".join(line["text"] for rows in pack["lines"].values() for line in rows)
    assert len(pack["lines"]) == 5
    assert all(word in all_lines for word in ("Mira Vale", "clockmaker", "stargazing", "observatory", "gear", "lenses"))
    assert pack["voice"] == {"speech": "careful and exact", "demeanor": "warm but guarded"}
    assert pack["generator"] == "npcforge-profile-templates"


def test_dialogue_pack_validation_and_json_ink_yarn_exports():
    pack = dialogue.generate({"profile": {"first_name": "Ada", "last_name": "Vale", "occupation": "tinker"}})
    pack["lines"]["greeting"][0]["text"] = 'Hello "friend" <<command>>'
    clean = dialogue.validate(pack)
    assert json.loads(dialogue.render(clean, "json")[0])["lines"]["greeting"][0]["text"] == 'Hello "friend" <<command>>'
    ink = dialogue.render(clean, "ink")[0]
    assert '+ [Greetings] -> greeting' in ink and r'Hello \"friend\" ‹‹command››' in ink
    yarn = dialogue.render(clean, "yarn")[0]
    assert "title: npc_greeting_1" in yarn and "<<command>>" not in yarn
    with pytest.raises(ValueError, match="1 to 500"):
        dialogue.validate({"lines": {"greeting": [{"text": " "}]}})
    with pytest.raises(ValueError, match="Unknown dialogue format"):
        dialogue.render(clean, "godot")


def test_voiced_lines_are_referenced_in_the_json_and_tagged_in_yarn():
    pack = dialogue.validate(dialogue.generate({"profile": {"first_name": "Ada", "last_name": "Vale", "occupation": "tinker"}}))
    audio = {"greeting_1": "voice/lines/greeting_1.wav"}
    data = json.loads(dialogue.render(pack, "json", audio)[0])
    assert data["lines"]["greeting"][0]["audio"] == "voice/lines/greeting_1.wav" and "audio" not in data["lines"]["greeting"][1]
    yarn = dialogue.render(pack, "yarn", audio)[0]
    assert "#line:greeting_1" in yarn and "#line:greeting_2" not in yarn
    assert "#line:" not in dialogue.render(pack, "yarn")[0]                  # nothing voiced: the export is as before


def test_quest_lines_read_right_for_table_goals_and_typed_goals():
    table = dialogue.generate({"profile": {"first_name": "Hattie", "occupation": "saloon performer", "goal": "opening a saloon"}})
    typed = dialogue.generate({"profile": {"first_name": "Mira", "occupation": "clockmaker", "goal": "restore the old observatory"}})
    quest = lambda pack: " ".join(line["text"] for line in pack["lines"]["quest"])
    assert "My aim is opening a saloon." in quest(table) and "to opening" not in quest(table)
    assert "My aim is to restore the old observatory." in quest(typed)


def test_the_characters_own_pronouns_become_first_person_in_the_lines_they_speak():
    lorraine = dialogue.generate({"profile": {"first_name": "Lorraine", "gender": "female", "occupation": "Crook",
                                              "goal": "clearing her name before the file closes", "quirk": "counting exits the moment she walks in",
                                              "hobbies": ["tending her roses"], "peeve": "a tail she can't shake"}})
    text = " ".join(line["text"] for rows in lorraine["lines"].values() for line in rows)
    assert "My aim is clearing my name before the file closes." in text
    assert "Counting exits the moment I walk in" in text and "I like tending my roses" in text
    assert "nothing gets on my nerves like a tail I can't shake" in text
    assert "the crook" in text and "Crook" not in text                       # a typed occupation reads as a common noun
    assert dialogue.first_person("winning her heart", "male") == "winning her heart"        # someone else: left alone
    assert dialogue.first_person("never turning his back on the sea", "male") == "never turning my back on the sea"
    assert dialogue.first_person("naming every weapon they owns", "nonbinary") == "naming every weapon I own"
    assert dialogue.first_person("she's never lost a bet", "female") == "I've never lost a bet"
    ministry = dialogue.generate({"profile": {"first_name": "Ada", "occupation": "Ministry clerk"}})
    assert "the Ministry clerk" in ministry["lines"]["greeting"][0]["text"]  # a capital the tables meant is kept


@pytest.mark.parametrize("occupation, phrase", [
    ("innkeeper", "an innkeeper"), ("blacksmith", "a blacksmith"), ("AI systems wrangler", "an AI systems wrangler"),
    ("utility worker", "a utility worker"), ("university lecturer", "a university lecturer"), ("undertaker", "an undertaker"),
    ("underground printer", "an underground printer"), ("unidentified stranger", "an unidentified stranger"),
    ("one-eyed smith", "a one-eyed smith"), ("usher", "an usher"), ("Euro trader", "a Euro trader"),
    ("heir to the mill", "an heir to the mill"), ("herbalist", "a herbalist"), ("xenobiologist", "a xenobiologist"),
    ("FBI agent", "an FBI agent"), ("UN envoy", "a UN envoy"), ("DJ", "a DJ"), ("NASA engineer", "a NASA engineer")])
def test_an_occupation_takes_the_article_it_sounds_like(occupation, phrase):
    lines = dialogue.generate({"profile": {"first_name": "Ada", "occupation": occupation}})["lines"]
    assert f"I'll see what {phrase} can do." in lines["trade"][0]["text"]
    assert f"I'll be here if you need {phrase}." in lines["farewell"][0]["text"]


@pytest.mark.parametrize("peeve", ["unfair guild fees", "stale bread", "people who whistle indoors", "being late"])
def test_a_pet_peeve_reads_right_whether_it_is_one_thing_or_many(peeve):
    trade = dialogue.generate({"profile": {"first_name": "Ada", "peeve": peeve}})["lines"]["trade"]
    assert trade[-1]["text"] == f"One thing: nothing gets on my nerves like {peeve}, so let's keep this simple."


def test_every_occupation_in_the_tables_gets_the_right_article():
    from npcgen import roll
    labels = {o["label"] for setting in roll.load_data()["settings"].values() for o in setting["occupations"]}
    wrong = {label for label in labels if roll.article(label) != ("an" if label[0] in "aeiouA" else "a")}
    assert wrong == {"university lecturer", "university professor", "utility worker"}       # vowels that sound like "you"


def test_no_rolled_character_speaks_of_itself_in_the_third_person():
    from npcgen import roll
    data = roll.load_data()
    own = {"female": ("she", "her", "hers", "herself"), "male": ("he", "him", "his", "himself"),
           "nonbinary": ("they", "them", "their", "theirs", "themselves")}
    for setting in data["settings"]:
        for seed in range(40):
            npc = roll.roll_npc(data, setting, seed=seed)
            lines = dialogue.generate(npc)["lines"]
            spoken = " ".join(line["text"] for line in lines["quest"] + lines["idle"] + lines["trade"]).lower()
            words = set(re.findall(r"[a-z']+", spoken))
            assert not words & set(own[npc["profile"]["gender"]]), (setting, seed, spoken)
