"""What is installed and what can be chosen: health, the page's configuration and the other Fel's apps."""
import npcgen
from .. import anim, best3d, bodymaker, character_card, check3d, cleanup3d, config as cfgmod, engines, export, eyes, fels_suite
from .. import gpu, hairmask, hands3d, hardware, head3d, headdetail, headgraft, items, licences, morphology, posekeys, prompts
from .. import rig3d, roll, service, sheet, three_d
from ..voice.lab_client import LabClient, LabError
from .core import API_VERSION, current_app, route
from .extension_host import EXTENSIONS, UI, shown

DEFAULT_ASSETS = {"portrait": True, "sprite": True, "model_3d": False, "expressions": ["happy", "sad", "angry", "surprised"]}

# The health answer must not wait long for ComfyUI: Voice Lab and the other apps ask it with their own two-second limit.
HEALTH_PROBE_SECONDS = 1.0


@route("GET", "/api/health")
def health(q, body):
    identity = fels_suite.health_block(cfgmod.APP_ID, npcgen.__version__, API_VERSION)
    if q.get("identity") == ["1"]:
        return {"fels": identity}
    app = current_app()
    comfy = app.comfy
    status = comfy.health(timeout=HEALTH_PROBE_SECONDS)
    if status.get("online"):
        hardware.remember(status.get("vram_total_mb"), status.get("gpu"), status.get("ram_total_mb"))
    status["your_pc"] = hardware.your_pc()                          # the tier of ComfyUI's card, for the Models card's Your PC box
    if status.get("online"):
        status["engines_missing"] = engines.availability(comfy)       # {engine id: [missing files]}, for the Models card
        status["three_d_missing"] = three_d.availability(comfy)       # {generator id: [missing files/nodes]}
    status["voice"] = {"provider": "voice-lab"}
    status["gpu_rule"] = gpu.status()           # "gpu" is already the card's name
    status["rig_3d"] = rig3d.availability(app.cfg)                   # Blender, for skeletons and animation clips
    status["rig_library"] = rig3d.library_availability(app.cfg)      # the animation library's clips (Quaternius, CC0)
    status["rig_pose"] = (posekeys.availability(comfy) if status.get("online")   # SDPose in ComfyUI, to find the joints
                          else {"model": None, "licence": None, "missing": ["ComfyUI"]})
    status["sharp_face"] = (headdetail.availability(comfy, app.cfg.get("face_upscaler")) if status.get("online")
                            else {"upscaler": None, "licence": None, "missing": ["ComfyUI"]})
    status["smooth_eyes"] = eyes.availability(app.cfg)             # LM Studio with a vision model, to find the eyes
    status["match_hair"] = (hairmask.availability(comfy) if status.get("online")   # SAM 3.1 in ComfyUI, to find the hair
                            else {"model": None, "licence": None, "missing": ["ComfyUI"]})
    status["clean_hands"] = hands3d.availability(app.cfg, comfy if status.get("online") else None)   # Blender and SDPose
    status["attach_head"] = headgraft.availability(app.cfg, comfy if status.get("online") else None)   # Blender and SDPose
    status["check_3d"] = check3d.availability(app.cfg)             # ...and one to compare a model before and after its clean-up
    status["head_3d"] = (head3d.availability(comfy) if status.get("online")   # Pixal3D and BiRefNet, for the detailed head
                         else {"missing": ["ComfyUI"]})
    status["best_3d"] = best3d.availability(status)                  # all of the above, for the best-quality button
    status["items"] = items.availability(status)                     # Trellis2 and Blender, for the Items tab
    status["import_3d"] = (three_d.import_availability(comfy) if status.get("online")   # ComfyUI's mesh nodes, to import a model
                           else {"missing": ["ComfyUI"]})
    status["body_3d"] = bodymaker.availability(app.cfg)              # the Body Designer, Blender and the animation library, for a designed body
    status["fels"] = identity
    return status


@route("GET", "/api/config")
def config(q, body):
    app = current_app()
    cfg = app.cfg
    if hardware.your_pc()["total_mb"] is None:         # the first page load: read the card once, for the tier's engines
        reading = app.comfy.health()
        if reading.get("online"):
            hardware.remember(reading.get("vram_total_mb"), reading.get("gpu"), reading.get("ram_total_mb"))
    data = roll.load_data()
    settings = {}
    for sid, s in data["settings"].items():
        if "races" in s:
            origins = [{"id": k, "label": v["label"],
                        "morphology": morphology.clean(v.get("morphology", "bipedal")) or "unspecified"}
                       for k, v in s["races"].items()]
        else:
            origins = [{"id": k, "label": v["label"]} for k, v in roll.setting_common(data, sid)["heritages"].items()]
        common = roll.setting_common(data, sid)
        settings[sid] = {
            "label": s["label"], "short": s.get("short", s["label"].split(" ")[0]), "blurb": s.get("blurb", ""),
            "origin_label": s.get("origin_label", "Heritage"), "has_races": "races" in s,
            "hair_colors": roll.hair_color_choices(data, sid),
            "occupations": [{"id": o["id"], "label": o["label"]} for o in s["occupations"]], "origins": origins,
            # what this setting allows: its own genders and age groups, and the youngest age it accepts
            "genders": [{"id": k, "label": v["label"]} for k, v in common["genders"].items() if not s.get("genders") or k in s["genders"]],
            "age_groups": [{"id": k, "label": v["label"]} for k, v in common["age_groups"].items() if v["max"] >= int(s.get("min_age") or 1)],
            "min_age": int(s.get("min_age") or 1),
            **({"default_style": s["default_style"]} if s.get("default_style") in data["styles"] else {}),
        }
    return {
        "api_version": API_VERSION,
        "version": npcgen.__version__,
        "settings": settings,
        "morphologies": morphology.MORPHOLOGIES,
        "styles": {k: {"label": v["label"], "blurb": v.get("blurb", "")} for k, v in data["styles"].items()},
        "genders": [{"id": k, "label": v["label"]} for k, v in data["common"]["genders"].items()],
        "age_groups": [{"id": k, "label": v["label"]} for k, v in data["common"]["age_groups"].items()],
        "expressions": [{"id": e["id"], "label": e["label"], "default": e.get("default", False), "living": e.get("living", False)}
                        for e in data["expressions"]],
        "quality": {k: {"label": v["label"], "steps": v["steps"], "portrait": v["portrait"], "sprite": v["sprite"]}
                    for k, v in cfg["quality"].items()},
        "views": list(prompts.VIEWS),
        "engines": {**engines.choices(), "three_d": three_d.choices()},
        "three_d_qualities": three_d.quality_choices(),
        "three_d_face_sources": three_d.face_source_choices(),
        "three_d_hunyuan_sources": three_d.hunyuan_source_choices(),
        "three_d_hunyuan_details": three_d.hunyuan_detail_choices(),
        "three_d_idol_sources": three_d.idol_source_choices(),
        "three_d_idol_qualities": three_d.idol_quality_choices(),
        "three_d_import_details": three_d.import_detail_choices(),
        "game_sizes": cleanup3d.game_size_choices(),
        # what each model is licensed for and whether it may be used commercially (data/licences.json), with the selectors that reach
        # each ("image:zimage", "voice:qwen"...): the page puts a badge on every model it offers and lists them all
        "licences": licences.catalogue(),
        # how long a deleted character waits in the trash, and how many earlier versions of a redrawn picture are kept
        "library": {"trash_days": (cfg.get("library") or {}).get("trash_days", 30), "picture_history": app.lib.history_keep, "model_history": app.lib.model_history_keep},
        "head_qualities": head3d.quality_choices(),
        "head_expressions": head3d.expression_choices(data["head3d"]),
        "rig_skeletons": rig3d.skeleton_choices(),
        "rig_clip_sets": rig3d.clip_choices(),
        "best_3d": {"steps": list(best3d.STEPS), "estimate": best3d.ESTIMATE},
        "items": items.catalogue(),
        "animations": {
            "clips": [{"id": k, "label": v["label"], "kind": v["kind"], "fps": anim.clip_fps(v, anim.frame_counts(v)[0]),
                       "experimental": v.get("experimental", False), "quality_note": v.get("quality_note", ""),
                       "frames": anim.frame_counts(v), "battle": bool(v.get("battle")), "weapon": bool(v.get("battle")),
                       "experimental_directions": [d for d in service.DIRECTION_ORDER
                                                   if v.get("experimental") and d not in v.get("passed", [])
                                                   and not (d == "left" and "right" in v.get("passed", []))],   # a mirrored left
                       **({"views": v["views"], "gaits": v["gaits"], "default_gait": v["default_gait"],
                           "default_frames": v["default_frames"]} if v["kind"] == "rigged" else {})}
                      for k, v in data["animations"]["clips"].items()],
            "directions": [{"id": k, "label": data["animations"]["directions"][k]["label"]} for k in service.DIRECTION_ORDER],
            "small_body": {"clips": data["animations"]["small_body"]["clips"], "note": data["animations"]["small_body"]["quality_note"]},
            "weapons": [{"id": "auto", "label": "From the description"}]
                       + [{"id": k, "label": w["label"]} for k, w in data["animations"]["weapons"].items() if not k.startswith("_")],
            "presets": [{"id": k, "label": v["label"], "frame": v["frame"], "frames": v["frames"]} for k, v in export.PRESETS.items()],
        },
        "sheet": {
            "views": [{"id": v, "label": data["sheet"]["views"][v]["label"]} for v in sheet.VIEWS],
            "poses": [{"id": k, "label": p["label"]} for k, p in data["sheet"]["poses"].items()],
            "default_pose": data["sheet"]["default_pose"],
        },
        "defaults": {"setting": next(iter(data["settings"])), "style": next(iter(data["styles"])),
                     "assets": DEFAULT_ASSETS, "options": service.default_options(cfg)},
        "comfy_url": cfg["comfy_url"],
        "extensions": [e for e in EXTENSIONS if shown(e["id"])],
        "ui": UI,
    }


@route("GET", "/api/suite/apps")
def suite_apps(q, body):
    """Connected apps (suite contract 14): Voice Lab and Altera where they answer, with their versions and addresses, or why
    they were not found; for Voice Lab, how many of its voices are ready; and whether Send to Altera has an inbox to use."""
    apps = {}
    for app in ("voice-lab", "altera"):
        found = fels_suite.find_app(app)
        block = (found["health"] or {}).get("fels")
        # "is not running" is said by the page in its own words; the other notes say what was tried.
        apps[app] = {"url": found["url"], "version": block.get("version") if isinstance(block, dict) else None,
                     "notes": found["notes"] if found["url"] else found["notes"][:-1]}
    lab = apps["voice-lab"]
    if lab["url"]:
        try:
            lab["voices_ready"] = sum(1 for voice in LabClient.discover(lab["url"]).voices() if voice.get("ready"))
        except LabError as error:
            lab["voices_ready"] = None
            lab["notes"].append(str(error))
    apps["altera"]["inbox"] = character_card.inbox_ready()
    return {"apps": apps, "suite_problem": fels_suite.suite_dir_problem()}
