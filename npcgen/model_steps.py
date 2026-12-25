"""The 3D steps of a character's job: a model from a generator or a file, its clean-up and check, its skeleton, and the detailed head.

npcgen/jobs.py plans the steps and hands each one to the module that has its kind in RUNNERS; the steps that draw pictures are in
picture_steps.py. A generator has a function of its own in MAKERS, which prepares its pictures and its ComfyUI graph; running the graph
and keeping what it made is the same for all of them (_model)."""
import collections
import shutil
import time

from . import check3d, cleanup3d, eyes, eyesoft, glassesoff, hairmask, hands3d, headdetail, headgraft, import3d, licences, media
from . import posekeys, rig3d, roll, three_d
from .comfy import ComfyError
from .library import now
from .picture_steps import step_seed

Making = collections.namedtuple("Making", "graph timeout nodes info")    # what a generator runs: nodes = the ones that save (model, preview)
# what a clean-up was asked to do besides; poses and no_poses: the hands found for the painting alone, or why they cannot be
Extras = collections.namedtuple("Extras", "closeups face eyes eye_info hair head hands poses no_poses")


def run(worker, job, step, npc):
    """Run one step on the job worker's thread."""
    RUNNERS[step["kind"]](worker, job, step, npc)


def replace_model(npc, info):
    """A new model: any skeleton made for the old one no longer fits it."""
    assets = npc.setdefault("assets", {})
    assets["model_3d"] = info
    if "rig_3d" in assets:
        assets["rig_3d"]["stale"] = True


# ---- a model from a generator -------------------------------------------------------------------------------------------
def _sheet_view(npc, view, sprite_meta):
    """The model sheet's picture of one side when it was made from the sprite in use, else None."""
    meta = npc.get("assets", {}).get("sheet", {}).get("views", {}).get(view) or {}
    if not meta.get("file") or meta.get("stale") or meta.get("source_sprite_created") != sprite_meta.get("created"):
        return None
    return meta


def _four_views(npc, quality):
    """What is written down about a model made from the four sides of the model sheet."""
    views = npc["assets"]["sheet"]["views"]
    return {"quality": quality, "quality_label": three_d.PIXAL_QUALITIES[quality]["label"].split(" · ", 1)[0],
            "source_sheet_views": {view: views[view].get("created") for view in three_d.PIXAL_SHEET_VIEWS}}


def _idol(worker, job, step, npc, sprite_meta, seed):
    """Idol, from the model sheet's front or the sprite."""
    comfy, lib, opt = worker.comfy, worker.lib, job.options
    quality = three_d.clean_idol_quality(opt.get("three_d_idol_quality"))
    source = lib.read_asset(job.npc_id, sprite_meta["file"])
    idol_source = three_d.clean_idol_source(opt.get("three_d_idol_source"))
    if idol_source == "turnaround":
        meta = _sheet_view(npc, "front", sprite_meta)
        if meta is None:
            raise ComfyError("Idol from the model sheet needs a current front picture. Regenerate the 3D model to make it.")
        # cut the panel's backdrop off first: prepare_reference only crops to a figure that has alpha, so an
        # RGB panel would be scaled whole and the figure would come out smaller than the sprite's
        source = three_d.cut_out(lib.read_asset(job.npc_id, meta["file"]))
    prepared = three_d.prepare_reference(source)
    image_name = comfy.upload_image(prepared, f"{job.npc_id}_idol_input.png")
    graph = three_d.idol_graph(image_name, job.npc_id, job.id, seed, quality=quality)
    return Making(graph, 1800, three_d.IDOL_OUTPUTS, {
        "quality": quality, "quality_label": three_d.IDOL_QUALITIES[quality]["label"].split(" · ", 1)[0], "source_picture": idol_source})


def _trellis2(worker, job, step, npc, sprite_meta, seed):
    """Trellis2, from four sides of the model sheet, without glasses or eyes when asked."""
    cfg, comfy, lib, opt = worker.cfg, worker.comfy, worker.lib, job.options
    quality = three_d.clean_quality(opt.get("three_d_quality"))
    pictures = {}
    for view in three_d.PIXAL_SHEET_VIEWS:
        meta = _sheet_view(npc, view, sprite_meta)
        if meta is None:
            raise ComfyError(f"Trellis2 needs a current '{view.replace('_', ' ')}' model-sheet view. Regenerate the 3D model to make it.")
        pictures[view] = lib.read_asset(job.npc_id, meta["file"])
    stripped = unstripped = None
    worn = eyesoft.glasses_of(npc)
    if opt.get("three_d_glasses_off") and worn:  # only when asked: model, paint and head are made from copies without the glasses
        try:
            sheet_quality = cfg["quality"].get(opt["quality"]) or cfg["quality"]["standard"]
            pictures, stripped = glassesoff.strip(comfy, pictures, job.npc_id, seed, sheet_quality["sheet_steps"], cfg["sheet_cfg"],
                                                  engine=opt.get("edit_model"), cancel=job.cancel)
            for view, png in pictures.items():
                lib.write_asset(job.npc_id, f"{glassesoff.DIR}/{view}.png", media.label(png, [stripped.get("engine")]))
        except glassesoff.StripError as exc:
            if not opt.get("three_d_pictures_optional"):    # asked for on its own: stop rather than make a model with glasses
                raise
            unstripped = str(exc)                          # inside the best-quality chain: made from the pictures as they are
            step["note"] = "Glasses not taken off: " + unstripped
    softened = skipped = None
    if opt.get("three_d_soften_eyes"):          # only when asked: the shape is made from copies with skin where the eyes were
        skipped = eyesoft.skip_reason(npc, glasses_off=bool(stripped))
        if skipped:                              # glasses: filled in, the frames come out as solid lenses
            step["note"] = "Eyes not softened: " + skipped
        else:
            poses = posekeys.availability(comfy)
            if poses["missing"]:
                raise ComfyError("Softening the eyes needs " + "; ".join(poses["missing"]) + " (it finds the eyes with SDPose)")
            try:
                pictures, softened = eyesoft.soften(comfy, pictures, job.npc_id, cancel=job.cancel)
            except eyesoft.SoftenError as exc:
                if not opt.get("three_d_pictures_optional"):      # asked for on its own: stop rather than make an unchanged model
                    raise
                skipped = str(exc)                              # inside the best-quality chain: made from the pictures as they are
                step["note"] = ((step.get("note") or "") + " Eyes not softened: " + skipped).strip()
    image_names = {view: comfy.upload_image(png, f"{job.npc_id}_trellis2_{view}.png") for view, png in pictures.items()}
    graph = three_d.trellis2_graph(image_names, job.npc_id, job.id, seed, quality=quality,
                                   sparse_backend=three_d.sparse_backend(comfy))
    info = _four_views(npc, quality)
    if softened:
        info["eyes_softened"] = softened               # {"eye_width_px", "views": {view: [sides]}}: the paint still reads the original pictures
    elif skipped:
        info["eyes_not_softened"] = skipped
    if stripped:
        info["glasses_off"] = {"worn": worn, "engine": stripped.get("engine"), "views": stripped["views"],
                               "pictures": {view: f"{glassesoff.DIR}/{view}.png" for view in stripped["views"]}}
    elif unstripped:
        info["glasses_not_taken_off"] = unstripped
    return Making(graph, 3600, three_d.TRELLIS2_OUTPUTS, info)


def _pixal3d(worker, job, step, npc, sprite_meta, seed):
    """Pixal3D, from four sides of the model sheet and close-ups of the head."""
    comfy, lib, opt = worker.comfy, worker.lib, job.options
    quality = three_d.clean_quality(opt.get("three_d_quality"))
    image_names = {}
    head_image_names = {}
    head_target_up = None
    for view in three_d.PIXAL_SHEET_VIEWS:
        meta = _sheet_view(npc, view, sprite_meta)
        if meta is None:
            raise ComfyError(f"Pixal3D needs a current '{view.replace('_', ' ')}' model-sheet view. Regenerate the 3D model to make it.")
        source_view = lib.read_asset(job.npc_id, meta["file"])
        image_names[view] = comfy.upload_image(source_view,
                                               f"{job.npc_id}_pixal_{view}.png")
        head_view, target_up = three_d.prepare_head_reference(source_view)
        head_image_names[view] = comfy.upload_image(head_view, f"{job.npc_id}_pixal_head_{view}.png")
        if view == "front":
            head_target_up = target_up
    portrait_meta = npc.get("assets", {}).get("portrait") or {}
    front_reference = "turnaround"
    requested_front_reference = three_d.clean_face_source(opt.get("three_d_face_source"))
    if requested_front_reference == "portrait" and portrait_meta.get("file") and not portrait_meta.get("stale"):
        portrait = lib.read_asset(job.npc_id, portrait_meta["file"])
        portrait_head = three_d.prepare_portrait_head_reference(portrait)
        head_image_names["front"] = comfy.upload_image(
            portrait_head, f"{job.npc_id}_pixal_portrait_head.png")
        front_reference = "portrait"
    graph = three_d.pixal3d_graph(image_names, head_image_names, head_target_up,
                                  job.npc_id, job.id, seed, quality=quality)
    return Making(graph, 5400 if quality == "high" else 3600, (None, None),
                  {**_four_views(npc, quality), "front_reference": front_reference})


def _hunyuan(worker, job, step, npc, sprite_meta, seed):
    """Hunyuan3D, from the model sheet's front or the sprite."""
    comfy, lib, opt = worker.comfy, worker.lib, job.options
    source = lib.read_asset(job.npc_id, sprite_meta["file"])
    hunyuan_source = three_d.clean_hunyuan_source(opt.get("three_d_hunyuan_source"))
    if hunyuan_source == "turnaround":
        meta = _sheet_view(npc, "front", sprite_meta)
        if meta is None:
            raise ComfyError("Hunyuan3D from the model sheet needs a current front picture. Regenerate the 3D model to make it.")
        source = three_d.cut_out(lib.read_asset(job.npc_id, meta["file"]))
    prepared = three_d.prepare_reference(source)
    image_name = comfy.upload_image(prepared, f"{job.npc_id}_3d_input.png")
    detail = three_d.clean_hunyuan_detail(opt.get("three_d_hunyuan_detail"))
    graph = three_d.graph(image_name, job.npc_id, job.id, seed, detail=detail)
    return Making(graph, 1800, (None, None), {
        "source_picture": hunyuan_source, "quality": detail, "quality_label": three_d.HUNYUAN_DETAILS[detail]["label"].split(" · ", 1)[0]})


MAKERS = {"idol": _idol, "trellis2": _trellis2, "pixal3d": _pixal3d, "hunyuan21": _hunyuan}


def _model(worker, job, step, npc):
    """A 3D model made by the generator that was chosen."""
    comfy, lib, opt = worker.comfy, worker.lib, job.options
    sprite_meta = npc.get("assets", {}).get("sprite")
    if not sprite_meta:
        raise ComfyError("There is no full-body sprite to use for 3D generation")
    engine = three_d.clean(opt.get("three_d_model"))
    seed = step_seed(job, npc)
    making = MAKERS.get(engine, _hunyuan)(worker, job, step, npc, sprite_meta, seed)
    generation_started = time.monotonic()
    entry = comfy.run_entry(making.graph, cancel=job.cancel, timeout=making.timeout, unload_models=True)
    model_file = three_d.saved_file(entry, "3d", "GLB model", node=making.nodes[0])
    preview_file = three_d.saved_file(entry, "images", "3D preview", node=making.nodes[1])
    model = comfy.fetch_file(model_file["filename"], model_file.get("subfolder", ""), model_file.get("type", "output"))
    preview = comfy.fetch_file(preview_file["filename"], preview_file.get("subfolder", ""), preview_file.get("type", "output"))
    lib.archive_model(job.npc_id)                       # the model this one replaces is kept among the earlier ones
    model_names = [licences.model_name(f"three_d:{engine}")]
    model = media.label(model, model_names)
    lib.write_asset(job.npc_id, "model_3d.glb", model)
    lib.write_asset(job.npc_id, "model_3d_preview.png", media.label(preview, model_names))
    try:
        lib.resolve(job.npc_id, cleanup3d.ORIGINAL_FILE).unlink()   # kept from the previous model's clean-up
    except FileNotFoundError:
        pass
    shutil.rmtree(lib.resolve(job.npc_id, "model_3d_head"), ignore_errors=True)   # its sharper face's close-ups
    info = {"file": "model_3d.glb", "preview": "model_3d_preview.png", "created": now(), "seed": seed,
            "engine": three_d.GENERATORS[engine]["label"], "engine_id": engine,
            "source_sprite_created": sprite_meta.get("created"), "size": len(model), "format": "glb",
            "textured": three_d.GENERATORS[engine]["textured"],
            "generation_seconds": round(time.monotonic() - generation_started)}
    info.update(making.info)
    if engine in three_d.FOUR_VIEW_GENERATORS and "glasses_off" not in info:     # copies of an earlier model are of no use to this one
        shutil.rmtree(lib.resolve(job.npc_id, glassesoff.DIR), ignore_errors=True)
    lib.update(job.npc_id, lambda n: replace_model(n, info))


# ---- a model from a file --------------------------------------------------------------------------------------------------
def _import(worker, job, step, npc):
    """Make the file an import request names this character's 3D model: closed and simplified by ComfyUI's mesh nodes
    (`clean`), or taken as it is. The file stays where it was; ComfyUI reads it from its own folder."""
    comfy, lib = worker.comfy, worker.lib
    request = job.options.get("import_3d") or {}
    try:
        model_file = import3d.canonical(request.get("model_file"))
        folder, sub, name = import3d.locate(model_file)
        info = import3d.describe(comfy, model_file)
    except ValueError as exc:
        raise ComfyError(str(exc)) from None
    clean = request.get("clean", "auto")
    clean = import3d.default_clean(info) if clean == "auto" else bool(clean)
    detail = three_d.clean_quality(request.get("detail"))
    started = time.monotonic()
    preview = None
    if clean:
        entry = comfy.run_entry(three_d.import_graph(model_file, job.npc_id, job.id, detail), cancel=job.cancel,
                                timeout=1800, unload_models=True)
        saved = three_d.saved_file(entry, "3d", "GLB model", node=three_d.IMPORT_OUTPUTS[0])
        shot = three_d.saved_file(entry, "images", "3D preview", node=three_d.IMPORT_OUTPUTS[1])
        model = comfy.fetch_file(saved["filename"], saved.get("subfolder", ""), saved.get("type", "output"))
        preview = comfy.fetch_file(shot["filename"], shot.get("subfolder", ""), shot.get("type", "output"))
    else:
        model = comfy.fetch_file(name, sub, folder)
    if clean:
        model = media.label(model, ai_generated=False)
    lib.archive_model(job.npc_id)                           # the model this one replaces is kept among the earlier ones
    lib.write_asset(job.npc_id, "model_3d.glb", model)
    if preview:
        lib.write_asset(job.npc_id, "model_3d_preview.png", media.label(preview, ai_generated=False))
    else:
        try:
            lib.resolve(job.npc_id, "model_3d_preview.png").unlink()      # the old model's picture is not this one's
        except FileNotFoundError:
            pass
    try:
        lib.resolve(job.npc_id, cleanup3d.ORIGINAL_FILE).unlink()         # kept from the previous model's clean-up
    except FileNotFoundError:
        pass
    shutil.rmtree(lib.resolve(job.npc_id, "model_3d_head"), ignore_errors=True)    # its sharper face's close-ups
    try:
        faces = import3d.inspect(model[:import3d.HEAD_BYTES])["faces"] if clean else info["faces"]
    except ValueError:
        faces = None
    meta = {"file": "model_3d.glb", "created": now(), "size": len(model), "format": "glb",
            "engine": f"Imported: {name}", "engine_id": "import", "textured": bool(info["textured"] and not clean),
            "imported": {"name": name, "folder": folder, "faces_in": info["faces"], "faces": faces, "cleaned": clean,
                         "seconds": round(time.monotonic() - started)}}
    if preview:
        meta["preview"] = "model_3d_preview.png"
    if clean:
        meta["quality"] = detail
        meta["quality_label"] = three_d.PIXAL_QUALITIES[detail]["label"].split(" · ", 1)[0]
    if info["warnings"]:
        note = "; ".join(info["warnings"])
        step["note"] = note[:1].upper() + note[1:] + "."
    lib.update(job.npc_id, lambda n: replace_model(n, meta))


# ---- the clean-up and its check ----------------------------------------------------------------------------------------------
def _extras(worker, job, npc, wanted, original, pictures):
    """Get ready what the clean-up was asked to do besides: smooth eye rings, a sharper face, matched hair, the detailed head, clean hands."""
    cfg, comfy, lib = worker.cfg, worker.comfy, worker.lib
    closeups, face, located, eye_info, hair, attacher, hands, poses, no_poses = (None,) * 9
    shutil.rmtree(lib.resolve(job.npc_id, "model_3d_head"), ignore_errors=True)
    if "eyes" in wanted:
        if "front" not in pictures:
            raise ComfyError("Smoothing the eye rings needs the front turnaround picture: make the model sheet first")
        located, eye_info = eyes.locate(cfg, original, pictures["front"], comfy, cancel=job.cancel)
    if "face" in wanted:
        if not pictures:
            raise ComfyError("The sharper face is painted from the turnaround pictures: make the model sheet first")
        upscaler = headdetail.pick_upscaler(comfy, cfg.get("face_upscaler"))
        closeups = headdetail.closeups(comfy, pictures, job.npc_id, upscaler, cancel=job.cancel)
        for view, close in closeups.items():
            lib.write_asset(job.npc_id, f"model_3d_head/{view}.png", media.label(close["png"], [upscaler]))
        face = {"upscaler": upscaler, "licence": headdetail.LICENCES.get(upscaler),
                "closeups": {v: f"model_3d_head/{v}.png" for v in closeups}}
    if "hair" in wanted:
        if not pictures:
            raise ComfyError("Matching the hair compares the model with the turnaround pictures: make the model sheet first")
        missing_sam = hairmask.availability(comfy)["missing"]
        if missing_sam:
            raise ComfyError(f"Matching the hair needs {' and '.join(missing_sam)}")
        hair = hairmask.finder(comfy, job.npc_id, cancel=job.cancel)
    if "head" in wanted:
        head_meta = npc.get("assets", {}).get("head_3d") or {}
        if not head_meta.get("file"):
            raise ComfyError("Attaching the detailed head needs the detailed head: make it first")
        missing_face = headgraft.availability(cfg, comfy)["missing"]
        if missing_face:
            raise ComfyError(f"Attaching the detailed head needs {' and '.join(missing_face)}")
        attacher = headgraft.Attacher(comfy, job.npc_id, lib.read_asset(job.npc_id, head_meta["file"]), head_meta.get("created"))
    if "hands" in wanted:
        missing_pose = hands3d.availability(cfg, comfy)["missing"]
        if missing_pose:
            raise ComfyError(f"Clean hands needs {' and '.join(missing_pose)}")
        hands = hands3d.Finder(comfy, job.npc_id, cancel=job.cancel)
    elif pictures:                                          # not asked for, so never a reason to stop
        no_poses = " and ".join(hands3d.availability(cfg, comfy)["missing"]) or None
        poses = None if no_poses else hands3d.Finder(comfy, job.npc_id, cancel=job.cancel)
    return Extras(closeups, face, located, eye_info, hair, attacher, hands, poses, no_poses)


def _refined(step, npc, report, game_faces, pictures, face, eye_info, attacher, no_poses=None):
    """What is written down about a clean-up. Says on the step what was left as it was."""
    game = report.get("game_version", {})
    refined_info = {"created": now(), "faces": game.get("faces_after"), "faces_requested": game_faces,
                    "faces_generated": report["inner_skin"]["faces_before"],
                    "inner_skin_removed": report["inner_skin"]["faces_removed"], "painted_from": sorted(pictures),
                    "unwrapped": "unwrap" in report,
                    "paint": {v: {k: r.get(k) for k in ("outline_match", "trust")}
                              for v, r in report.get("paint", {}).get("views", {}).items()},
                    **({"face": face} if face else {}), **({"eyes": eye_info} if eye_info else {})}
    hair_report = report.get("paint", {}).get("hair")
    if hair_report:
        refined_info["hair"] = {"model": hairmask.CHECKPOINT, "licence": hairmask.LICENCE,
                                "hair_texels": hair_report.get("texels", 0), "texels_refused": hair_report.get("refused", 0)}
    drawn = report.get("hands_pictures")
    failed = no_poses or (drawn or {}).get("error")
    if failed:                            # the rest of the clean-up is kept; a hand in a side picture may be on the clothes
        refined_info["drawn_hands"] = {"error": failed}
        step["note"] = f"Hands the pictures draw in front of the clothes may be painted on them ({'missing: ' if no_poses else ''}{failed})"
    elif drawn:
        refined_info["drawn_hands"] = {"seen": drawn.get("hands_seen", 0), "pose_model": posekeys.CHECKPOINT}
    hands_report = report.get("hands")
    if hands_report is not None:
        if "error" in hands_report:       # the rest of the clean-up is kept; the model keeps its own hands
            refined_info["hands"] = {"error": hands_report["error"]}
            step["note"] = f"The hands were left as they were: {hands_report['error']}"
        else:
            refined_info["hands"] = {**hands3d.summary(hands_report, pictures=bool(pictures)),
                                     "pose_model": posekeys.CHECKPOINT}
            if refined_info["hands"].get("colour_note"):
                step["note"] = f"The new hands were {refined_info['hands']['colour_note']}"
    head_report = report.get("head")
    if head_report is not None:
        if "error" in head_report:        # the rest of the clean-up is kept; the model keeps its own face
            refined_info["head"] = {"error": head_report["error"]}
            step["note"] = f"The face was left as it was: {head_report['error']}"
        else:
            refined_info["head"] = {**headgraft.summary(head_report), "source_head_created": attacher.head_created}
            refined_info["faces"] = head_report.get("faces_after") or refined_info["faces"]     # the game version and the patch
            assets, worn = npc["assets"], eyesoft.glasses_of(npc)
            if worn:                        # the arms and lens corners lie beyond the patch's edge: the body's frames show there too
                refined_info["head"]["glasses"] = worn
                said = glassesoff.attach_note(worn, bool(assets["model_3d"].get("glasses_off")), bool(assets["head_3d"].get("glasses_off")))
                if said:
                    step["note"] = ((step.get("note") or "") + " " + said).strip()
    return refined_info


def _refine(worker, job, step, npc):
    """The clean-up: the generator's own model closed, simplified and painted from the turnaround pictures."""
    cfg, lib, opt = worker.cfg, worker.lib, job.options
    model_meta = npc.get("assets", {}).get("model_3d")
    if not model_meta:
        raise ComfyError("There is no 3D model to clean up")
    # always start from the generator's own model, so doing it again never stacks one clean-up on another
    original = lib.read_asset(job.npc_id, model_meta.get("raw") or model_meta["file"])
    views = npc.get("assets", {}).get("sheet", {}).get("views", {})
    pictures = glassesoff.pictures_for(lambda path: lib.read_asset(job.npc_id, path), model_meta, views)    # without the glasses, if so made
    missing = [v.replace("_", " ") for v in three_d.PIXAL_SHEET_VIEWS if v not in pictures]
    if not model_meta.get("textured") and missing:
        raise ComfyError(f"This model has no colour of its own, so it is painted from the model sheet: make its "
                         f"{', '.join(missing)} {'picture' if len(missing) == 1 else 'pictures'} first")
    extra = _extras(worker, job, npc, set((step.get("key") or "").split("+")), original, pictures)
    face, eye_info, attacher = extra.face, extra.eye_info, extra.head
    game_faces = cleanup3d.clean_faces(opt.get("game_faces"))
    refined, poster, report = cleanup3d.refine(cfg, original, pictures or None, faces=game_faces, cancel=job.cancel, closeups=extra.closeups,
                                               eyes=extra.eyes, hair=extra.hair, hands=extra.hands,
                                               **({"head": attacher} if attacher is not None else {}),
                                               **({"poses": extra.poses} if extra.poses is not None else {}))
    if eye_info:
        eye_info.update({k: v for k, v in report.get("eyes", {}).items() if k != "seconds"})
    if face:
        layout = report.get("head_layout") or report.get("unwrap") or {}
        face.update(texels_before=layout.get("head_texels_per_unit_before"), texels=layout.get("head_texels_per_unit"),
                    texture=layout.get("texture"))
    model_names = licences.shape_models(model_meta, original)
    if not model_meta.get("raw"):
        lib.write_asset(job.npc_id, cleanup3d.ORIGINAL_FILE, original)  # keep the source byte for byte
    model_names.extend(media.source_models(*pictures.values()))
    if face:
        model_names.append(face["upscaler"])
    if attacher is not None:
        model_names.extend(media.source_models(attacher.head_glb) or [licences.model_name("three_d:pixal3d")])
    generated = bool(model_names) or media.read_label(original).get("ai-generated", not model_meta.get("imported"))
    refined = media.label(refined, model_names, ai_generated=generated)
    lib.write_asset(job.npc_id, "model_3d.glb", refined)
    if poster:
        lib.write_asset(job.npc_id, "model_3d_preview.png", media.label(poster, model_names, ai_generated=generated))
    refined_info = _refined(step, npc, report, game_faces, pictures, face, eye_info, attacher, extra.no_poses)

    def apply(n):
        meta = n["assets"]["model_3d"]
        meta.update(file="model_3d.glb", raw=cleanup3d.ORIGINAL_FILE, size=len(refined), refined=refined_info)
        if poster:
            meta["preview"] = "model_3d_preview.png"
        if "rig_3d" in n["assets"]:
            n["assets"]["rig_3d"]["stale"] = True
    lib.update(job.npc_id, apply)


def _check(worker, job, step, npc):
    """Compare the cleaned-up model with the generator's own."""
    cfg, comfy, lib = worker.cfg, worker.comfy, worker.lib
    model_meta = npc.get("assets", {}).get("model_3d") or {}
    if not model_meta.get("refined") or not model_meta.get("raw"):
        raise ComfyError("The check compares the cleaned-up model with the generator's original: clean the model up first")
    front = npc.get("assets", {}).get("sheet", {}).get("views", {}).get("front") or {}
    if not front.get("file"):
        raise ComfyError("The check compares the model with the model sheet's front picture: make the model sheet first")
    result, shown = check3d.check(cfg, lib.read_asset(job.npc_id, model_meta["raw"]),
                                  lib.read_asset(job.npc_id, model_meta["file"]), lib.read_asset(job.npc_id, front["file"]),
                                  comfy, cancel=job.cancel)
    lib.write_asset(job.npc_id, check3d.BOARD_FILE, media.label(shown, licences.shape_models(model_meta)))
    result.update(created=now(), board=check3d.BOARD_FILE)

    def apply(n):
        refined = n["assets"].get("model_3d", {}).get("refined")
        if refined is not None:                 # (a clean-up done meanwhile has no check yet)
            refined["check"] = result
    lib.update(job.npc_id, apply)


# ---- skeleton and head ---------------------------------------------------------------------------------------------------
def _rig(worker, job, step, npc):
    """A skeleton and its clips."""
    cfg, comfy, lib, opt = worker.cfg, worker.comfy, worker.lib, job.options
    model_meta = npc.get("assets", {}).get("model_3d")
    if not model_meta:
        raise ComfyError("There is no 3D model to rig")
    model = lib.read_asset(job.npc_id, model_meta["file"])
    # a cleaned-up model is rigged with its untouched original as the shape to work out joints and weights on
    shape = lib.read_asset(job.npc_id, model_meta["raw"]) if model_meta.get("raw") else None
    # the joints come from SDPose's keypoints whenever it is installed, else from the model's outline
    skeleton = rig3d.clean_skeleton(opt.get("rig_skeleton"))
    poses = posekeys.availability(comfy)
    finder = None if poses["missing"] else posekeys.finder(comfy, job.npc_id, cancel=job.cancel)
    if skeleton == "medium" and finder is None:
        raise ComfyError("The medium skeleton needs " + "; ".join(poses["missing"]) +
                         " (it finds the fingers and the face with it)")
    hands = (model_meta.get("refined") or {}).get("hands") or {}
    hands = hands if hands.get("l") or hands.get("r") else None   # clean hands: the rig uses their own joints
    rigged, poster, report = rig3d.run(cfg, model, cancel=job.cancel, shape_glb=shape, skeleton=skeleton,
                                       keypoints=finder, clips=opt.get("rig_clips"), hands=hands)
    model_names = licences.shape_models(model_meta, model)
    if report.get("keypoint_scores"):
        model_names.append(posekeys.CHECKPOINT)
    generated = bool(model_names) or media.read_label(model).get("ai-generated", not model_meta.get("imported"))
    rigged = media.label(rigged, model_names, ai_generated=generated)
    lib.write_asset(job.npc_id, "model_3d_rigged.glb", rigged)
    notes = report.get("notes") or []
    if finder is None:
        notes = notes + ["joints from the model's outline (SDPose could not be used; missing: " + "; ".join(poses["missing"]) + ")"]
    info = {"file": "model_3d_rigged.glb", "created": now(), "size": len(rigged), "format": "glb",
            "source_model_created": model_meta.get("created"), "clips": report.get("clips") or list(rig3d.CLIPS),
            "height_m": report.get("height_m"), "notes": notes,
            "bones": report.get("bones"), "faces": report.get("faces"), "skeleton": report.get("skeleton", skeleton),
            "joints_from": report.get("joints_from") or ("pose keypoints" if finder else "outline"),
            "clip_set": report.get("clip_set", "basic")}
    if report.get("clip_info"):
        info["clip_info"] = report["clip_info"]         # [{name, seconds, loop, source, [moves, speed_m_s]}]
    if info["clip_set"] == "library":
        info["animation_library"] = rig3d.LIBRARY
    if report.get("keypoint_scores"):
        info["keypoint_scores"] = report["keypoint_scores"]
        info["pose_model"] = {"model": posekeys.CHECKPOINT, "licence": posekeys.LICENCE}
    if poster:
        lib.write_asset(job.npc_id, "model_3d_rigged.png", media.label(poster, model_names, ai_generated=generated))
        info["preview"] = "model_3d_rigged.png"
    lib.update(job.npc_id, lambda n: n.setdefault("assets", {}).update(rig_3d=info))


def _head_view(worker, job, step, npc):
    """One picture the detailed head is made from."""
    worker.headmaker.make_view(job, npc, roll.load_data(), step["key"], step_seed(job, npc))
    worker._engine_note(step, {"engine_note": job.cache.pop("engine_note", None)})


def _head(worker, job, step, npc):
    """The detailed head."""
    worker.headmaker.make_model(job, npc, step_seed(job, npc))


RUNNERS = {"model_3d": _model, "import_3d": _import, "refine_3d": _refine, "check_3d": _check, "rig_3d": _rig, "head_view": _head_view, "head_3d": _head}
