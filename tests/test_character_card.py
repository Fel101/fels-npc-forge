"""Round-trip PNG with Altera's released reader and resolve CHARX by Suite Contract 1."""

import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import zipfile

from PIL import Image, PngImagePlugin
import pytest

from npcgen import __version__, character_card, engines, media, roll
from npcgen.library import Library


# Verbatim MIT-licensed Altera 447fa11 core/charcard.py. See the root LICENSE (same copyright holder).
_spec = importlib.util.spec_from_file_location("altera_charcard", Path(__file__).parent / "fixtures" / "altera_charcard.py")
altera_reader = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(altera_reader)


def png(colour):
    output = io.BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("private", "original PNG text")
    Image.new("RGB", (12, 16), colour).save(output, "PNG", pnginfo=metadata)
    return output.getvalue()


@pytest.fixture
def character(tmp_path):
    lib = Library(tmp_path / "library")
    draft = roll.roll_npc(roll.load_data(), "modern", seed=42)
    draft.update(custom={"secret": "private extension data"}, project="private project")
    draft["profile"].update(first_name="Léa", last_name="Kaur", occupation="mechanic", bio="She fixes old clocks.",
                            speech="Clipped and precise", demeanor="Wry but patient")
    npc = lib.create(draft)
    assets = npc["assets"]
    assets["portrait"] = {"file": "portrait.png", "engine": engines.IMAGE_ENGINES["zimage"]["label"], "created": "portrait-version"}
    assets["sprite"] = {"file": "sprite.png", "engine": "Unlisted model"}
    assets["expressions"] = {key: {"file": f"expressions/{key}.png", "created": key,
                                  "engine": engines.EDIT_ENGINES["qwen2511"]["label"]} for key in ("happy", "sad", "blink", "talking")}
    assets["expressions"]["sad"]["stale"] = True
    assets["photo"] = {"file": "personal-photo.png"}
    assets["living"] = {"file": "living/living.json", "frames": ["blink", "talking"]}
    npc["dialogue"] = {"lines": {"greeting": [{"text": "[laugh] Come in, mind the gears."}], "idle": [{"text": "One clock at a time."}]}}
    red = png("red")
    lib.write_asset(npc["id"], "portrait.png", red)
    lib.write_asset(npc["id"], "sprite.png", png("pink"))
    lib.write_asset(npc["id"], "expressions/happy.png", png("blue"))
    lib.write_asset(npc["id"], "personal-photo.png", png("black"))
    frames = {key: {"file": f"living/{key}.png", "source_created": key} for key in ("blink", "talking")}
    for frame in frames.values():
        lib.write_asset(npc["id"], frame["file"], png("blue"))
    manifest = {"version": 1, "size": [12, 16], "portrait": {"sha256": hashlib.sha256(red).hexdigest()}, "frames": frames}
    lib.write_asset(npc["id"], "living/living.json", json.dumps(manifest).encode())
    return lib, npc


def _read_charx(data):
    assert len(data) <= 100 * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        rows = archive.infolist()
        assert len(rows) <= 500 and all(row.file_size <= 20 * 1024 * 1024 for row in rows)
        assert len({row.filename for row in rows}) == len(rows)
        assert all(row.filename.isascii() and ".." not in row.filename.split("/") and not row.flag_bits & 1 for row in rows)
        card = json.loads(archive.read("card.json"))
        assert card["spec"] == "chara_card_v3" and card["spec_version"] == "3.0"
        assets = card["data"]["assets"]
        assert all(asset["uri"].startswith("embeded://assets/") for asset in assets)
        members = {asset["uri"][10:]: archive.read(asset["uri"][10:]) for asset in assets}
        assert set(members) == set(archive.namelist()) - {"card.json"}
        assert all(asset["uri"].endswith("." + asset["ext"]) for asset in assets)
    return card["data"], members


def test_png_is_v3_with_v2_fallback_in_alteras_reader(character):
    lib, npc = character
    npc["voice"] = {"engine": "kokoro", "mode": "stock", "stock_voice": "af_heart"}
    data = character_card.build(lib, npc, "png")
    normalized, clean = altera_reader.parse_png(data)
    assert normalized["name"] == "Léa Kaur" and normalized["spec"] == "v3"
    assert normalized["first_mes"] == "Come in, mind the gears."
    assert "Clipped and precise" in normalized["personality"] and "Wry but patient" in normalized["personality"]
    assert "{{char}}: One clock at a time." in normalized["mes_example"]
    assert Image.open(io.BytesIO(clean)).getpixel((0, 0)) == (255, 0, 0)
    chunks = list(altera_reader._chunks(data))
    texts = {body.split(b"\0", 1)[0]: body.split(b"\0", 1)[1] for kind, body, _ in chunks if kind == b"tEXt"}
    assert set(texts) == {b"ccv3", b"chara"}
    assert media.read_label(data) == {"ai-generated": True, "made-by": media.MADE_BY, "models": ["Z-Image Turbo"]}
    v3 = json.loads(base64.b64decode(texts[b"ccv3"]))["data"]
    fels = v3["extensions"]["fels"]
    assert fels["sheet"] is None and fels["living_portrait"] is None
    assert fels["voice"] == {"model": "kokoro", "name": "af_heart", "preset": "af_heart", "file": None, "cloned_from_person": False}
    assert fels["licence"]["rating"] == "commercial_ok"
    fallback = b"\x89PNG\r\n\x1a\n" + b"".join(whole for kind, body, whole in chunks
                                            if not (kind == b"tEXt" and body.startswith(b"ccv3\0")))
    old, _ = altera_reader.parse_png(fallback)
    assert old["spec"] == "v2" and "V2 copy" in old["creator_notes"] and old["name"] == normalized["name"]


def test_description_words_the_look_as_forges_prompts_do(character):
    lib, npc = character
    npc["appearance"] = {"build": "slim", "skin_tone": "brown", "hair": "copper coily shoulder-length hair", "eyes": "hazel",
                         "facial_hair": "", "glasses": "", "distinguishing": "a notched ear",
                         "outfit": "a green hooded robe", "accessory": "a sprig of rosemary", "expression": "a calm smile"}
    description = altera_reader.parse_png(character_card.build(lib, npc, "png"))[0]["description"]
    assert description.endswith("\n\nSlim build, brown skin, copper coily shoulder-length hair, hazel eyes, a notched ear, "
                                "wearing a green hooded robe, with a sprig of rosemary.")
    npc.update(freeform=True, appearance={"extra": "  a tall woman in a long grey coat  ", "eyes": "grey"})
    description = altera_reader.parse_png(character_card.build(lib, npc, "png"))[0]["description"]
    assert description.endswith("\n\na tall woman in a long grey coat") and "grey eyes" not in description


def test_charx_lists_every_asset_and_links_living_frames_to_exact_portrait(character):
    lib, npc = character
    card, files = _read_charx(character_card.build(lib, npc, "charx"))
    assert [(a["type"], a["name"]) for a in card["assets"] if a["type"] != "other"] == [("icon", "main"), ("emotion", "joy")]
    fels = card["extensions"]["fels"]
    assert fels["ai_generated"] and fels["contract"] == 1
    assert fels["made_by"] == {"app": "npc-forge", "id": npc["id"], "version": __version__}
    assert fels["licence"]["rating"] == "not_cleared" and "Unlisted model" in fels["licence"]["unknown"][0]
    assert any("living portrait" in model["used_for"] for model in fels["licence"]["models"])
    assert "Made with Fel's NPC Forge" in card["creator_notes"]
    assert files["assets/other/images/sprite.png"] == media.label(lib.read_asset(npc["id"], "sprite.png"), ["Unlisted model"])
    assert all(media.read_label(data)["ai-generated"] for path, data in files.items() if path.endswith(".png"))
    sheet = json.loads(files[fels["sheet"][10:]])
    assert sheet["profile"]["occupation"] == "mechanic" and set(sheet) <= {"id", "setting", "style", "freeform", "morphology", "profile", "appearance"}
    assert all("personal-photo" not in path for path in files)
    manifest = json.loads(files[fels["living_portrait"]["manifest"][10:]])
    assert manifest["portrait"]["sha256"] == fels["living_portrait"]["portrait_sha256"] == hashlib.sha256(files["assets/icon/images/main.png"]).hexdigest()
    assert json.loads(lib.read_asset(npc["id"], "living/living.json"))["portrait"]["sha256"] == hashlib.sha256(
        lib.read_asset(npc["id"], "portrait.png")).hexdigest()
    assert all(frame["file"] in files for frame in manifest["frames"].values())
    lib.write_asset(npc["id"], "portrait.png", png("green"))
    card, files = _read_charx(character_card.build(lib, npc, "charx"))
    assert card["extensions"]["fels"]["living_portrait"] is None and not any("/living/" in path for path in files)


def test_a_character_without_a_portrait_has_a_charx_card_and_no_png_card(character):
    lib, npc = character
    npc["assets"] = {}
    card, members = _read_charx(character_card.build(lib, npc, "charx"))
    assert set(members) == {character_card.SHEET} and card["name"] == "Léa Kaur"          # no picture, and none promised
    fels = card["extensions"]["fels"]
    assert fels["living_portrait"] is None and fels["voice"] is None
    assert fels["ai_generated"] is False                                                   # the sheet is Forge's own word lists
    assert fels["licence"] == {"rating": "commercial_ok", "models": [], "line": "Commercial use allowed."}
    with pytest.raises(ValueError, match="Make a portrait, or use a CHARX card"):
        character_card.build(lib, npc, "png")

    npc["dialogue"]["models"] = ["qwen/qwen3.5-9b"]                                        # ...but a text model's words are a model's
    assert _read_charx(character_card.build(lib, npc, "charx"))[0]["extensions"]["fels"]["ai_generated"] is True
    npc["dialogue"].pop("models")
    npc["voice"] = {"engine": "kokoro", "mode": "stock", "stock_voice": "af_heart"}
    fels = _read_charx(character_card.build(lib, npc, "charx"))[0]["extensions"]["fels"]
    assert fels["ai_generated"] is True and fels["voice"]["preset"] == "af_heart" and [m["used_for"] for m in fels["licence"]["models"]] == ["voice"]


def test_legacy_and_registered_adult_settings_cannot_export(character, tmp_path, monkeypatch):
    lib, npc = character
    (tmp_path / "adult-extra.json").write_text("{}")
    monkeypatch.setattr(roll, "EXTRA_SETTINGS", [(tmp_path, lambda: False, True)])
    for setting in ("models", "adult-extra"):
        with pytest.raises(ValueError, match="core settings"):
            character_card.build(lib, {**npc, "setting": setting}, "png")


@pytest.mark.parametrize("source", ["designed", "recording"])
def test_persona_is_the_lab_file_and_real_recordings_need_explicit_permission(character, monkeypatch, source):
    lib, npc = character
    identity = "a" * 32
    selected = {"name": "Léa", "kind": "cast", "model": "turbo", "identity_id": identity, "lab_id": "lab",
                "cloned_from_person": source == "recording"}
    npc["voice"] = {"lab_voice": selected}
    lab_calls = []
    output = io.BytesIO()
    voice = {"kind": "reference", "id": identity, "sample": {"source_type": source}, "audition": {"asset": "audition.wav"}}
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"schema": "fels-voice-portable-v1", "kind": "persona", "contents": {"voice": voice}}))
    persona = output.getvalue()

    class Lab:
        health = {"lab_id": "lab"}

        def voice(self, identity_id):
            assert identity_id == identity
            return {"name": "Léa on Voice Lab", "licence": {"rating": "conditions", "reason": "Lab's real terms"}}

        def voice_file(self, identity_id, text, *, permission):
            lab_calls.append((identity_id, text, permission))
            return persona

    monkeypatch.setattr(character_card.LabClient, "discover", Lab)
    character_card.build(lib, npc, "png")
    assert not lab_calls
    if source == "recording":
        card, files = _read_charx(character_card.build(lib, npc, "charx"))
        assert card["extensions"]["fels"]["voice"] is None and character_card.PERSONA not in files and not lab_calls
        # Even if the sheet believed this was a design, the archive's provenance takes precedence.
        selected["cloned_from_person"] = False
        with pytest.raises(character_card.LabError, match="permission|Confirm"):
            character_card.build(lib, npc, "charx")
        lab_calls.clear()
    card, files = _read_charx(character_card.build(lib, npc, "charx", permission=source == "recording"))
    assert lab_calls == [(identity, "Come in, mind the gears.", source == "recording")]
    fels = card["extensions"]["fels"]
    assert fels["voice"]["name"] == "Léa on Voice Lab" and fels["voice"]["cloned_from_person"] == (source == "recording")
    assert files[fels["voice"]["file"][10:]] == persona
    assert any(row.get("reason") == "Lab's real terms" for row in fels["licence"]["models"])


@pytest.mark.parametrize("made_from, recording", [("words", False), ("model", False), ("recording", True), (None, None)])
def test_a_voice_picked_from_the_lab_keeps_what_it_is_made_from(made_from, recording):
    """The RTX 5070 laptop (2026-12-05): a designed Cast voice picked from Voice Lab's list saved no origin, so its card
    asked for permission as for a person's recording and Altera never offered it. A Lab too old to say still asks."""
    from npcgen.voice import lab_voice
    voice = {"name": "Breeze", "kind": "cast", "model": "turbo", "identity_id": "b" * 32, "ready": True,
             **({"made_from": made_from} if made_from else {})}

    class Lab:
        health = {"lab_id": "lab"}

        def voices(self):
            return [voice]

    selected = lab_voice.assign(Lab(), "Breeze")
    assert selected["cloned_from_person"] is recording
    assert character_card.needs_permission(selected) is (recording is not False)


@pytest.mark.parametrize("lab", ["words", "recording", "silent", "other library", "closed"])
def test_a_voice_picked_in_1_3_1_is_filled_in_from_its_lab(character, monkeypatch, lab):
    """A choice saved by 1.3.1 has no origin. The card asks the Lab that made the voice; only a designed voice there
    goes on a PNG card, the one Altera imports. A recording, a Lab that cannot say, another library or a closed Lab
    leave the voice off, as before."""
    lib, npc = character
    identity = "c" * 32
    npc["voice"] = {"lab_voice": {"name": "Breeze", "kind": "cast", "model": "turbo", "identity_id": identity,
                                  "lab_id": "lab", "cloned_from_person": None}}

    class Lab:
        health = {"lab_id": "another" if lab == "other library" else "lab"}

        def __init__(self):
            if lab == "closed":
                raise character_card.LabError("Start Voice Lab.", code="lab_offline")

        def voices(self):
            made = {"words": {"made_from": "words"}, "recording": {"made_from": "recording"}}.get(lab, {})
            return [{"identity_id": "d" * 32, "made_from": "words"}, {"identity_id": identity, **made}]

    monkeypatch.setattr(character_card.LabClient, "discover", Lab)
    chunks = altera_reader._chunks(character_card.build(lib, npc, "png"))
    texts = {body.split(b"\0", 1)[0]: body.split(b"\0", 1)[1] for kind, body, _ in chunks if kind == b"tEXt"}
    voice = json.loads(base64.b64decode(texts[b"ccv3"]))["data"]["extensions"]["fels"]["voice"]
    if lab == "words":
        assert voice == {"name": "Breeze", "model": "turbo", "preset": None, "file": None, "cloned_from_person": False}
    else:
        assert voice is None
    assert npc["voice"]["lab_voice"]["cloned_from_person"] is None          # the saved choice itself is left alone
