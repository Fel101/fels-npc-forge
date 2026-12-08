"""What your PC can make (npcgen/hardware.py): the tiers from the measured table, and the engines each tier starts with."""
import copy

import pytest

from npcgen import hardware, service

GB = 1024


def run(vram_gb, status="done", shared_gb=0.0, seconds=30):
    return {"status": status, "vram_mb": int(vram_gb * GB), "shared_mb": int(shared_gb * GB), "seconds": seconds}


TABLE = {"pipelines": [
    {"id": "portrait-zimage", "what": "Portraits with Z-Image Turbo", "engine": "image:zimage", "default": True,
     "runs": {"32": run(28.5), "24": run(22.0), "16": run(14.8)}},
    {"id": "portrait-qwen2512", "what": "Portraits with Qwen-Image 2512", "engine": "image:qwen2512", "default": True,
     "runs": {"32": run(30.8), "24": run(22.5, shared_gb=4.7, seconds=42), "16": run(15.0, shared_gb=6.0, seconds=200)}},
    {"id": "expressions-qwen2511", "what": "Expressions with Qwen-Image-Edit 2511", "engine": "edit:qwen2511", "default": True,
     "runs": {"32": run(30.0), "24": run(23.0), "16": run(0, status="error")}},
    {"id": "sheet-qwen2511", "what": "Model sheets", "engine": "edit:qwen2511",
     "runs": {"32": run(30.0, seconds=100), "24": run(23.0, seconds=400)}},
    {"id": "3d-hunyuan21", "what": "3D models with Hunyuan3D 2.1", "engine": "3d:hunyuan21", "runs": {"32": run(12.0)}},
]}


@pytest.fixture(autouse=True)
def measured(monkeypatch):
    table = copy.deepcopy(TABLE)                              # a test that changes a run changes only its own copy
    monkeypatch.setattr(hardware, "load", lambda: table)
    monkeypatch.setattr(hardware, "_cache", {})
    return table


@pytest.mark.parametrize("total_mb, tier", [(32624, "32"), (31500, "32"), (30000, "24"), (24564, "24"), (16368, "16"), (15000, "16"),
                                            (12288, "12"), (11264, "12"), (10240, "8"), (8123, "8"), (6656, "8"), (6144, "none"),
                                            (0, None), (None, None)])
def test_a_card_is_in_the_tier_of_its_size(total_mb, tier):
    assert hardware.tier_for(total_mb) == tier


def test_a_pipeline_fits_where_it_ran_or_where_its_full_card_peak_fits_and_is_slow_where_it_crawled():
    zimage, qwen, edit, sheet, hunyuan = TABLE["pipelines"]
    assert hardware.fit(zimage, "16") == "yes" and hardware.fit(qwen, "24") == "yes"     # 42 s against 30 s is fine
    assert hardware.fit(sheet, "24") == "slow" and hardware.slower(sheet, "24") == 4.0   # it finished, four times slower
    assert hardware.fit(qwen, "16") == "slow"                 # 200 s against 30 s
    assert hardware.fit(edit, "16") is None                   # it failed there
    assert hardware.fit(hunyuan, "16") == "yes"               # never run at 16 GB: its 12 GB peak fits
    assert hardware.fit(zimage, "none") is None
    assert hardware.fits(zimage, "16") and not hardware.fits(qwen, "16") and not hardware.fits(edit, "16")


def test_each_tier_starts_with_the_best_engines_that_fit_it():
    assert hardware.tier_summary("32")["defaults"] == {"image_model": "qwen2512", "edit_model": "qwen2511"}
    assert hardware.tier_summary("24")["defaults"] == {"image_model": "qwen2512", "edit_model": "qwen2511"}
    small = hardware.tier_summary("16")
    assert small["defaults"] == {"image_model": "zimage"}
    assert "Portraits with Z-Image Turbo" in small["makes"] and "Expressions with Qwen-Image-Edit 2511" not in small["makes"]
    assert small["slow"] == [{"what": "Portraits with Qwen-Image 2512", "times": 6.7, "ram_gb": 0}]
    assert hardware.tier_summary("24")["slow"] == [{"what": "Model sheets", "times": 4.0, "ram_gb": 0}]
    assert small["makes"][:len(hardware.NO_CARD)] == hardware.NO_CARD
    assert hardware.tier_summary("32")["slow"] == []
    nothing = hardware.tier_summary("none")
    assert nothing["makes"] == hardware.NO_CARD and nothing["defaults"] == {} and nothing["needs_switch"] is None


def test_a_3d_model_runs_no_better_than_the_pictures_it_is_made_from(monkeypatch):
    zimage, qwen, edit, sheet, hunyuan = TABLE["pipelines"]
    trellis = {"id": "3d-trellis2", "what": "3D models with Trellis2", "engine": "3d:trellis2", "needs": ["sheet-qwen2511"],
               "runs": {"32": run(16.6)}}                                    # its own peak fits a 24 GB card
    rows = [zimage, qwen, edit, {**sheet, "id": "sheet-qwen2511"}, hunyuan, trellis]
    monkeypatch.setattr(hardware, "load", lambda: {"pipelines": rows})
    assert hardware.fit(trellis, "32") == "yes"
    assert hardware.fit(trellis, "24") == "slow"                              # the sheet it starts from crawls there
    assert hardware.fit(trellis, "16") is None                                # and is not made at all
    assert {"what": "3D models with Trellis2", "times": 4.0, "ram_gb": 0} in hardware.tier_summary("24")["slow"]


def test_where_nothing_runs_at_its_usual_speed_the_best_slow_engine_is_the_default(monkeypatch):
    zimage, qwen, *rest = TABLE["pipelines"]
    failed = {**zimage, "runs": {**zimage["runs"], "16": run(0, status="error")}}
    monkeypatch.setattr(hardware, "load", lambda: {"pipelines": [failed, qwen, *rest]})
    assert hardware.tier_summary("16")["defaults"] == {"image_model": "qwen2512"}         # slow, but it finishes


def test_the_box_says_when_the_switch_is_likely_needed():
    full = hardware.tier_summary("32")                   # Qwen ran on a 24 GB card: 23 GB + a voice and a chat model fill 32
    assert full["needs_switch"] is True and full["need_mb"] == 24 * GB - hardware.HEADROOM_MB
    small = hardware.tier_summary("16")                  # Z-Image on a 16 GB card: no room for anything beside it
    assert small["needs_switch"] is True and small["need_mb"] == 16 * GB - hardware.HEADROOM_MB
    assert small["need_engine"] == "image:zimage" and small["whole_card"] and full["whole_card"] is False


def test_the_switch_line_names_the_engine_that_needs_the_most_room(monkeypatch):
    zimage, qwen, edit, *rest = TABLE["pipelines"]
    slow_edit = {**edit, "runs": {**edit["runs"], "24": run(23.0, seconds=200)}}          # it crawls on a 24 GB card
    monkeypatch.setattr(hardware, "load", lambda: {"pipelines": [zimage, qwen, slow_edit, *rest]})
    full = hardware.tier_summary("32")
    assert full["need_engine"] == "edit:qwen2511" and full["need_mb"] == 32 * GB - hardware.HEADROOM_MB


def test_a_big_engine_starts_with_what_the_smallest_card_it_ran_on_leaves_free(monkeypatch, measured):
    from npcgen import engines

    measured["pipelines"][0]["runs"]["16"]["ram_private_mb"] = 11000
    assert hardware.start_needs("image:zimage") == (11000 + hardware.RAM_MARGIN_MB, 16 * GB - hardware.HEADROOM_MB - hardware.VRAM_MARGIN_MB)
    assert hardware.start_needs("image:qwen2512")[1] == 16 * GB - hardware.HEADROOM_MB - hardware.VRAM_MARGIN_MB   # slow there
    assert hardware.start_needs("edit:qwen2511")[1] == 24 * GB - hardware.HEADROOM_MB - hardware.VRAM_MARGIN_MB
    assert hardware.start_needs("image:qwen21") is None
    assert engines.start_needs(engines.IMAGE_ENGINES["zimage"])[1] == 16 * GB - hardware.HEADROOM_MB - hardware.VRAM_MARGIN_MB
    qwen21 = engines.IMAGE_ENGINES["qwen21"]
    assert engines.start_needs(qwen21) == (qwen21["min_free_ram_mb"], qwen21["min_free_vram_mb"])   # not measured: its own
    monkeypatch.setenv("NPCGEN_MEASURE", "1")
    assert engines.start_needs(qwen21) == (0, 0)


def test_a_request_that_names_no_engine_gets_the_tier_of_the_card_comfyui_reported():
    assert service.default_options({})["image_model"] == "qwen2512"          # no card read yet: the built-in defaults
    hardware.remember(16368, "AMD Radeon RX 9060 XT")
    assert hardware.your_pc()["tier"] == "16"
    options = service.default_options({})
    assert options["image_model"] == "zimage" and options["edit_model"] == "qwen2511"
    assert service.default_options({"options": {"image_model": "mage"}})["image_model"] == "mage"   # config.json still wins


def test_a_card_below_the_measured_tiers_is_told_apart_from_no_card():
    """The 8 GB RTX 5070 (2026-12-04) was shown as "too small for pictures", and its failed portrait asked for 31.8 GB of Qwen
    files: Your PC now says no model is measured for a card that small, and so does the failed picture. (8 GB has its own
    tier since 1.3.2; a 6 GB card is below it.)"""
    hardware.remember(6144, "cuda:0 NVIDIA GeForce RTX 3050 6GB Laptop GPU : cudaMallocAsync")
    pc = hardware.your_pc()
    assert pc["tier"] == "none" and pc["small_card"] is True and pc["defaults"] == {}
    assert "measured on 6 GB cards" in hardware.small_card_note() and "the smallest measured is 8 GB" in hardware.small_card_note()
    assert "Your PC" in hardware.small_card_note()
    hardware.remember(8000, "cpu")                                           # ComfyUI on the CPU: no card at all
    assert hardware.your_pc()["small_card"] is False and hardware.small_card_note() == ""
    hardware.remember(32624, "AMD Radeon AI PRO R9700")
    assert hardware.your_pc()["small_card"] is False and hardware.small_card_note() == ""
    assert hardware.small_card(4096, "cuda:0 NVIDIA GeForce GTX 1650") and not hardware.small_card(None)
    assert not hardware.small_card(12288, "cuda:0 NVIDIA GeForce RTX 4070") and not hardware.small_card(8123, "cuda:0 RTX 5070")


MOSS = [{"id": "portrait-moss", "what": "Portraits with MOSS-Image", "engine": "image:moss", "default": True,
         "runs": {"32": run(13.0, seconds=36), "8": run(6.1, shared_gb=1.2, seconds=40)}},
        {"id": "expressions-moss", "what": "Expressions with MOSS-Image Edit", "engine": "edit:moss", "default": True,
         "runs": {"32": run(17.2, seconds=136), "8": run(6.3, shared_gb=5.8, seconds=281)}}]


def test_an_8_gb_card_starts_with_moss_image_and_bigger_cards_keep_theirs(monkeypatch):
    """MOSS-Image is the engine measured on an 8 GB card (the RTX 5070 laptop, 2026-12-05). A tier starts its portraits with it
    only where nothing else runs at all; its expressions start every tier below the full card (FAST_EDIT, the owner's choice
    2a, 2026-12-07). Its expressions were not run on 16 GB and peaked at 17.2 GB on the full card, but they ran on 8 GB: a
    bigger card does them too."""
    monkeypatch.setattr(hardware, "load", lambda: {"pipelines": [*TABLE["pipelines"], *MOSS]})
    assert hardware.fit(MOSS[1], "16") == "yes" and hardware.fit(MOSS[1], "8") == "yes"          # 281 s against 136 s
    assert hardware.fit(TABLE["pipelines"][2], "8") is None                         # failed on 16 GB: says nothing for 8
    eight = hardware.tier_summary("8")
    assert eight["defaults"] == {"image_model": "moss", "edit_model": "moss"}
    assert "Portraits with MOSS-Image" in eight["makes"] and "Expressions with MOSS-Image Edit" in eight["makes"]
    assert eight["needs_switch"] is True and eight["need_mb"] == 8 * GB - hardware.HEADROOM_MB      # One model at a time
    assert hardware.tier_summary("16")["defaults"] == {"image_model": "zimage", "edit_model": "moss"}
    assert hardware.tier_summary("24")["defaults"] == {"image_model": "qwen2512", "edit_model": "moss"}
    assert hardware.tier_summary("32")["defaults"] == {"image_model": "qwen2512", "edit_model": "qwen2511"}
    hardware.remember(8123, "cuda:0 NVIDIA GeForce RTX 5070 Laptop GPU : cudaMallocAsync")
    options = service.default_options({})
    assert options["image_model"] == options["edit_model"] == "moss" and hardware.small_card_note() == ""
    assert service.default_options({"options": {"image_model": "zimage"}})["image_model"] == "zimage"  # a saved choice stays


def test_a_slow_engine_is_kept_over_moss_image_for_portraits():
    """Where Z-Image Turbo fails and Qwen-Image 2512 is slow, Qwen's portraits stay the tier's, slow, rather than MOSS-Image's
    (the owner's choice, 2026-12-05). Expressions are the other way round below the full card (the next test)."""
    zimage, qwen, edit, *rest = TABLE["pipelines"]
    failed = {**zimage, "runs": {**zimage["runs"], "16": run(0, status="error")}}
    rows = [failed, qwen, edit, *rest, *MOSS]
    assert hardware.tier_summary("16", {"pipelines": rows})["defaults"] == {"image_model": "qwen2512", "edit_model": "moss"}


def test_expressions_start_with_moss_image_edit_below_the_full_card():
    """On 24 and 16 GB MOSS-Image Edit took about 33 and 40 s an edit against Qwen-Image-Edit's 60 and 65 s, with half the RAM
    (2026-12-07): it starts expressions below the full card (the owner's choice 2a), and the full card keeps Qwen-Image-Edit.
    A table without MOSS-Image Edit keeps Qwen-Image-Edit everywhere it runs."""
    rows = [*TABLE["pipelines"], *MOSS]
    assert hardware.tier_summary("24", {"pipelines": rows})["defaults"]["edit_model"] == "moss"
    assert hardware.tier_summary("32", {"pipelines": rows})["defaults"]["edit_model"] == "qwen2511"
    assert hardware.tier_summary("24")["defaults"]["edit_model"] == "qwen2511"


def test_a_default_leaves_the_pc_two_thirds_of_its_ram(measured):
    """A tier starts with an engine only when the RAM ComfyUI used beside a card of that size is at most a third of the PC's
    (unknown RAM counts as 32 GB). Z-Image Turbo on 16 GB used 11 GB beside the card: a default with 64 GB of RAM, a choice
    with 32 GB, listed with what it needs. MOSS-Image, the last resort, is picked whatever the RAM."""
    measured["pipelines"][0]["runs"]["16"]["ram_private_mb"] = 11 * GB
    assert hardware.ram_room(64 * GB) == 64 * GB // 3 and hardware.ram_room(None) == 32 * GB // 3
    assert hardware.tier_summary("16", pc_ram_mb=64 * GB)["defaults"]["image_model"] == "zimage"
    small = hardware.tier_summary("16", pc_ram_mb=32 * GB)
    assert small["defaults"]["image_model"] == "qwen2512"                     # slow, and within the RAM
    assert {"what": "Portraits with Z-Image Turbo", "ram_gb": 11} in small["more_ram"]
    assert "Portraits with Z-Image Turbo" in small["makes"]                    # still made, when picked
    assert small["start_ram_gb"] is None
    moss = [{**row, "runs": {size: {**r, "ram_private_mb": 20 * GB} for size, r in row["runs"].items()}} for row in MOSS]
    eight = hardware.tier_summary("8", {"pipelines": moss}, pc_ram_mb=16 * GB)
    assert eight["defaults"] == {"image_model": "moss", "edit_model": "moss"}
    assert eight["start_ram_gb"] == 20 and eight["more_ram"] == []          # said once, as what the models it starts with use


def test_a_run_with_the_rest_of_the_card_free_does_not_make_a_default(measured):
    """The 8 GB SenseNova and Z-Image runs had ComfyUI's own limit alone (helper False), with the rest of the R9700 to spill
    into: they show the engine can run there, not that a tier should start with it."""
    measured["pipelines"][0]["runs"]["16"]["helper"] = False
    small = hardware.tier_summary("16")
    assert small["defaults"]["image_model"] == "qwen2512" and "Portraits with Z-Image Turbo" in small["makes"]


def test_a_big_engine_may_start_beside_any_card_it_finished_on_with_the_ram_it_used_there(measured):
    """SenseNova used 15 GB of RAM beside an 8 GB card and 6 GB beside a 16 GB one (2026-12-07): either a big card or more RAM
    will do, so each card size it finished on is a way to start it, smallest card first. A card size it was measured on is
    one where a full card is ComfyUI streaming from RAM, and a picture may take twice the longest measured there."""
    sense = {"id": "expressions-sensenova", "what": "Expressions with SenseNova U1.6", "engine": "edit:sensenova",
             "runs": {"32": {**run(25.0, seconds=40), "ram_private_mb": 6000},
                      "16": {**run(15.0, seconds=70), "ram_private_mb": 6200, "step_seconds": [90, 60, 60]},
                      "8": {**run(7.5, shared_gb=6, seconds=75), "ram_private_mb": 15 * GB}}}
    measured["pipelines"].append(sense)
    room = lambda gb: gb * GB - hardware.HEADROOM_MB - hardware.VRAM_MARGIN_MB             # noqa: E731
    assert hardware.start_options("edit:sensenova") == [(15 * GB + hardware.RAM_MARGIN_MB, room(8)),
                                                        (6200 + hardware.RAM_MARGIN_MB, room(16)),
                                                        (6000 + hardware.RAM_MARGIN_MB, room(32))]
    assert hardware.start_needs("edit:sensenova") == hardware.start_options("edit:sensenova")[0]
    assert hardware.measured_on("edit:sensenova", 16368) and hardware.measured_on("edit:sensenova", 8123)
    assert not hardware.measured_on("edit:sensenova", 24564)                   # never run on 24 GB
    assert not hardware.measured_on("edit:sensenova", None)
    assert hardware.picture_limit("edit:sensenova", 16368, 420) == 420         # 90 s at most there: the usual limit stands
    assert hardware.picture_limit("edit:sensenova", 16368, 100) == 180
    assert hardware.picture_limit("edit:sensenova", 24564, 100) == 100
    assert hardware.start_options("edit:nothing") == []


def test_the_shipped_table_starts_each_card_with_what_ran_there_at_its_usual_speed():
    """The 2026-12-07 measurements (docs/hardware.md), on a PC with 32 GB of RAM and with 64."""
    import json
    shipped = json.loads(hardware.DATA.read_text("utf-8"))
    defaults = lambda tier, ram=None: hardware.tier_summary(tier, shipped, pc_ram_mb=ram)["defaults"]   # noqa: E731
    assert defaults("8") == defaults("12") == {"image_model": "moss", "edit_model": "moss"}
    assert defaults("16") == {"image_model": "zimage", "edit_model": "moss"}
    assert defaults("24") == {"image_model": "qwen2512", "edit_model": "moss"}
    assert defaults("32") == {"image_model": "qwen2512", "edit_model": "qwen2511"}
    assert defaults("12", 64 * GB) == defaults("16", 64 * GB) == {"image_model": "qwen2512", "edit_model": "moss"}
    assert defaults("16", 16 * GB) == defaults("24", 16 * GB) == {"image_model": "moss", "edit_model": "moss"}
    assert defaults("32", 16 * GB) == defaults("32")                       # the full card streams nothing from RAM
    assert "Portraits with Z-Image Turbo" in hardware.tier_summary("16", shipped)["makes"]
    assert {"Portraits with MOSS-Image", "Expressions with MOSS-Image Edit"} <= set(hardware.tier_summary("8", shipped)["makes"])
    twelve, eight = hardware.tier_summary("12", shipped)["makes"], hardware.tier_summary("8", shipped)["makes"]
    moss_3d = "3D models with Hunyuan3D 2.1, from MOSS-Image Edit's sprite"
    assert {"Full-body sprites with MOSS-Image Edit", moss_3d} <= set(twelve) and moss_3d not in eight   # why 12 is a tier
    rows = {row["id"]: row for row in shipped["pipelines"]}
    assert rows["portrait-moss"]["runs"]["8"]["card"] == "NVIDIA GeForce RTX 5070 Laptop GPU"
    assert rows["portrait-moss"]["runs"]["32"]["card"] == "AMD Radeon AI PRO R9700"
