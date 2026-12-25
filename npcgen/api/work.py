"""Making things: generate requests, the job queue and the graphics card."""
import threading

from .. import bodymaker, config as cfgmod, fels_suite, gpu, import3d, jobs as jobsmod, morphology, roll, suite_gpu
from ..errors import NotFound
from .common import clean_assets, clean_options, load_npc, submit_all, validated
from .core import ApiError, current_app, route
from .extension_host import check_npc


@route("POST", "/api/generate")
def generate(q, body):
    data = roll.load_data()
    assets = clean_assets(body.get("assets"), data)
    app = current_app()
    if assets.get("import_3d"):                              # look inside the file now: a bad one is refused before anything is queued
        if not body.get("npc_id"):
            raise ApiError(400, "A 3D model is imported into one existing character")
        try:
            assets["import_3d"] = import3d.prepare(app.comfy, assets["import_3d"])
        except ValueError as e:
            raise ApiError(400, str(e)) from None
    if assets.get("body_3d"):                                # settle the recipe now: a wrong one is refused before anything is queued
        if not body.get("npc_id"):
            raise ApiError(400, "A designed body is made for one existing character")
        try:
            assets["body_3d"] = bodymaker.prepare(app.lib, load_npc(body["npc_id"]), assets["body_3d"])
        except ValueError as e:
            raise ApiError(400, str(e)) from None
    options = clean_options(body.get("options"), app.cfg)
    style_value = body.get("style")
    style = style_value if isinstance(style_value, str) and style_value in data["styles"] else None
    npcs = []
    morphology_notice = None
    if body.get("npc_id"):
        existing = check_npc(load_npc(body["npc_id"]))     # 404 if it does not exist
        reason = morphology.unsupported_reason(existing.get("morphology"), assets)
        if reason:
            raise ApiError(400, reason)

        def apply(npc):
            npc["morphology"] = existing["morphology"]
            if style and style != npc.get("style"):
                npc["style"] = style
                jobsmod.mark_assets_stale(npc)
        npcs.append(app.lib.update(body["npc_id"], apply))
    elif body.get("npc_ids"):                                 # several existing NPCs, e.g. the library selection
        if not isinstance(body["npc_ids"], list):
            raise ApiError(400, "npc_ids must be a list")
        ids = list(dict.fromkeys(i for i in body["npc_ids"] if isinstance(i, str)))[:200]
        existing = [check_npc(load_npc(npc_id)) for npc_id in ids]   # validate every member before changing records
        for npc in existing:
            reason = morphology.unsupported_reason(npc.get("morphology"), assets)
            if reason:
                raise ApiError(400, f'{npc["profile"].get("first_name", "NPC")}: {reason}')
        for npc_id, known in zip(ids, existing):

            def apply(npc):
                npc["morphology"] = known["morphology"]
                if style and style != npc.get("style"):
                    npc["style"] = style
                    jobsmod.mark_assets_stale(npc)
            npcs.append(app.lib.update(npc_id, apply))
    elif body.get("npc"):
        if not isinstance(body["npc"], dict):
            raise ApiError(400, "npc must be an object")
        draft = dict(body["npc"])
        draft["style"] = style or draft.get("style")
        draft = validated(data, draft)
        reason = morphology.unsupported_reason(draft.get("morphology"), assets)
        if reason:
            raise ApiError(400, reason)
        npcs.append(app.lib.create(draft))
    else:
        setting = body.get("setting")
        if not isinstance(setting, str) or setting not in data["settings"]:
            raise ApiError(400, "Unknown setting")
        constraints = body.get("constraints") or {}
        if not isinstance(constraints, dict):
            raise ApiError(400, "constraints must be an object")
        locked = body.get("locked") or {}                     # the Advanced options pre-sets: every NPC of the batch gets them
        if not isinstance(locked, dict):
            raise ApiError(400, "locked must be an object")
        if (morphology.needs_full_body(assets) and "races" in data["settings"][setting]
                and not constraints.get("morphology") and not constraints.get("origin")
                and not locked.get("profile.race") and not locked.get("morphology")):
            # A random full-body batch is kept on the supported path; users can still request taur portraits by
            # choosing a species, or explicitly select a body plan and receive the support warning below.
            constraints = {**constraints, "morphology": "bipedal"}
            morphology_notice = "This batch is limited to two-legged characters because the other body plans have not been checked for full-body characters yet."
        try:
            rolled = [roll.roll_npc(data, setting, constraints, locked) for _ in range(max(1, min(int(body.get("count") or 1), 50)))]
        except (ValueError, TypeError) as e:
            raise ApiError(400, f"Could not roll with those settings: {e}") from None
        for npc in rolled:
            npc["style"] = style or next(iter(data["styles"]))
            reason = morphology.unsupported_reason(npc.get("morphology"), assets)
            if reason:
                raise ApiError(400, reason)
            npcs.append(app.lib.create(check_npc(npc)))
    response = {"npc_ids": [n["id"] for n in npcs], "jobs": submit_all(npcs, assets, options)}
    if morphology_notice:
        response["warnings"] = [morphology_notice]
    return response


@route("GET", "/api/jobs")
def list_jobs(q, body):
    return current_app().jobs.snapshot()


@route("GET", "/api/gpu")
def gpu_check(q, body):
    """Picture-job readiness, One model at a time and the suite GPU lock. Use `?lock=1` to read just the lock and the switch."""
    suite_lock = fels_suite.gpu_status()
    for entry in [*suite_lock["holders"], suite_lock["alone"]]:
        if entry is not None:
            entry["name"] = fels_suite.short_name(entry["app"])
    if q.get("lock") == ["1"]:
        return {"suite_lock": suite_lock, **_switch_state()}
    app = current_app()
    with app.jobs.lock:
        busy = app.jobs.current is not None
    return {**gpu.check(app.comfy, forge_busy=busy), **_switch_state(), "suite_lock": suite_lock}


def _switch_state():
    """One model at a time as the page shows it: the switch, and whether Forge holds the GPU alone now."""
    rule = gpu.status()
    return {"one_model_at_a_time": rule["switch"], "alone": rule["alone"],
            "unload_external_models": rule["unload_external_models"],
            "switch_applies": "now" if rule["switch"] == rule["one_model_at_a_time"] else "next_job"}


@route("PUT", "/api/gpu/settings")
def gpu_settings(q, body):
    """Save the suite coordination switch or the separate permission to unload external programs."""
    key = next(iter(body)) if isinstance(body, dict) and len(body) == 1 else None
    if key not in {"one_model_at_a_time", "unload_external_models"}:
        raise ApiError(400, "Choose one GPU setting to change.")
    value = body[key]
    if type(value) is not bool:
        raise ApiError(400, f"{key} must be true or false.")
    app = current_app()
    try:
        with app.jobs.lock:
            cfgmod.save_gpu_setting(key, value)
            app.cfg.setdefault("gpu", {})[key] = value
            if key == "unload_external_models":
                gpu.GATE.settings[key] = value
            else:
                busy = app.jobs.current is not None or not app.jobs.queue.empty()
                if gpu.GATE.switch(value, busy) and gpu.GATE.held_the_other_way():
                    threading.Thread(target=gpu.release_comfy, args=(app.comfy,), name="GPU switch", daemon=True).start()
    except (OSError, ValueError) as error:
        raise ApiError(500, f"NPC Forge could not save the switch in config.json ({error}). Check that the NPC Forge folder "
                            "can be written to, then try again.") from None
    return _switch_state()


@route("POST", "/api/gpu/free-voice-lab")
def free_voice_lab(q, body):
    """Ask the current Voice Lab GPU holder to unload after the user requests it in the picture queue."""
    if gpu.GATE.strict:
        raise ApiError(409, "NPC Forge makes room for pictures automatically with One model at a time on.")
    status, answer = suite_gpu.ask_voice_lab()
    if status != 200:
        raise ApiError(status, answer["message"])
    return answer


@route("POST", "/api/jobs/cancel-all")
def cancel_all(q, body):
    current_app().jobs.cancel()
    return {"ok": True}


@route("POST", "/api/jobs/([a-f0-9]+)/cancel")
def cancel_job(q, body, job_id):
    current_app().jobs.cancel(job_id)
    return {"ok": True}


@route("POST", "/api/jobs/([a-f0-9]+)/retry")
def retry_job(q, body, job_id):
    """Queue a failed or cancelled job again, from the steps it did not finish. Body {"wait_for_comfy": true}: with ComfyUI closed it
    waits for it."""
    try:
        return current_app().jobs.retry(job_id, wait_for_comfy=isinstance(body, dict) and body.get("wait_for_comfy") is True)
    except NotFound:
        raise ApiError(404, "No job with that id") from None
    except ValueError as e:
        raise ApiError(409, str(e)) from None
