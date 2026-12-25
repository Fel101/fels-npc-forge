"""The steps of a character's job that draw: portrait, full body, expressions, model sheet, living portrait and animation frames.

npcgen/jobs.py plans the steps and hands each one to the module that has its kind in RUNNERS; the 3D steps are in model_steps.py. What a
step makes is stored by the worker (Jobs._store and its neighbours), which also marks what no longer matches it."""
import collections
import random

from . import engines, living, prompts, roll
from .anim import FRONT_RELAXED, READY, SMALL, refs_for, small_body, views_for
from .comfy import ComfyError
from .errors import StepSkipped

ENGINE_NOTE = "Drawn with the built-in engine instead: "
Look = collections.namedtuple("Look", "data style setting quality seed key")      # what every picture of one step is drawn with


def step_seed(job, npc):
    """The seed that was asked for, a new one for a reroll, or the character's own."""
    opt = job.options
    return int(opt["seed"]) if opt.get("seed") is not None else (random.randrange(2 ** 32) if opt.get("reroll") else npc["seed"])


def run(worker, job, step, npc):
    """Run one step on the job worker's thread."""
    data, cfg = roll.load_data(), worker.cfg
    style = data["styles"][npc["style"]]
    look = Look(data=data, style=style, setting=data["settings"].get(npc["setting"], {}),
                quality=cfg["quality"].get(job.options["quality"]) or cfg["quality"]["standard"],
                seed=step_seed(job, npc), key=prompts.pick_key(npc, style))
    RUNNERS[step["kind"]](worker, job, step, npc, look)


def resolve_sprite_mode(option, freeform, has_portrait):
    """Which way the full-body sprite is made. 'auto' edits the portrait for ordinary characters (measured to keep the face
    and outfit in all three styles) but draws freeform ones from their description: in a test, editing a robot's
    shoulders-up portrait into a full body lost its teapot-shaped head, while the description kept it."""
    if not has_portrait:
        return "independent"
    if option == "auto":
        return "independent" if freeform else "match"
    return option


def _portrait(worker, job, step, npc, look):
    """The portrait: from the owner's photo, by an extension's engine, or drawn from the sheet."""
    cfg, comfy, opt = worker.cfg, worker.comfy, job.options
    style, setting, quality, seed, key = look.style, look.setting, look.quality, look.seed, look.key
    transparent = bool(opt["transparent_portrait"])
    w, h = quality["portrait"]
    photo_meta = npc.get("assets", {}).get("source_photo")
    if photo_meta:
        pr = prompts.portrait_from_photo(npc, style, setting, key if transparent else None,
                                        framing=opt.get("portrait_framing") or "bust")
        photo_name = worker._reference_photo(job, photo_meta)
        png, used = engines.edit(comfy, opt.get("edit_model"), photo_name, pr["positive"], seed, quality["steps"],
                                 cfg["edit_cfg"], size=(w, h), negative=pr["negative"], cancel=job.cancel)
        engine = {"source": "photo", **used}
    else:
        pr = prompts.portrait(npc, style, setting, key if transparent else None, framing=opt.get("portrait_framing") or "bust")
        png, engine = worker._portrait_from_hooks(job, npc, setting, pr, (w, h), seed)
        if png is None:
            png, used = engines.image(comfy, opt.get("image_model"), pr["positive"], pr["negative"], w, h, seed,
                                      quality["steps"], cfg["cfg"], job.cancel)
            engine = {**engine, **used}
    if engine.get("engine_note"):
        step["note"] = ENGINE_NOTE + engine["engine_note"]
    replaced = worker._store(job, "portrait", "portrait", png, transparent, style, key, trim=False, prompt=pr, seed=seed,
                           quality=opt["quality"], style_id=npc["style"], extra=engine)
    job.ref = None
    if replaced:                                  # (a reroll saved beside the portrait changes nothing made from it)
        job.cache["portrait_regenerated"] = True  # the small body is drawn from it: redrawn in this job too
        worker._mark_derived_stale(job.npc_id)


def _sprite(worker, job, step, npc, look):
    """The full body: the portrait edited, or drawn from the sheet."""
    cfg, comfy, lib, opt = worker.cfg, worker.comfy, worker.lib, job.options
    style, setting, quality, seed, key = look.style, look.setting, look.quality, look.seed, look.key
    transparent = bool(opt["transparent_sprite"])
    view = opt.get("sprite_view", "front")
    w, h = quality["sprite"]
    portrait_meta = lib.get(job.npc_id)["assets"].get("portrait")
    mode = resolve_sprite_mode(opt.get("sprite_mode", "auto"), npc.get("freeform", False), bool(portrait_meta))
    if mode == "match":
        pr = prompts.sprite_edit(npc, style, key, view, engines.draws("edit", opt.get("edit_model")))
        png, used = engines.edit(comfy, opt.get("edit_model"), worker._reference(job, portrait_meta), pr["positive"], seed,
                                 quality["steps"], cfg["edit_cfg"], size=(w, h), negative=pr["negative"], cancel=job.cancel)
    else:
        pr = prompts.sprite(npc, style, setting, key, view)
        png, used = engines.image(comfy, opt.get("image_model"), pr["positive"], pr["negative"], w, h, seed,
                                  quality["steps"], cfg["cfg"], job.cancel)
    worker._engine_note(step, used)
    replaced = worker._store(job, "sprite", "sprite", png, transparent, style, key, trim=True, prompt=pr, seed=seed,
                           quality=opt["quality"], style_id=npc["style"], extra={"mode": mode, "view": view, **worker._engine_meta(used)})
    if replaced:
        job.cache.pop("refs", None)
        job.cache.pop("canon", None)
        job.cache["sprite_regenerated"] = True      # views and frames made from the old sprite no longer match it
        worker._mark_animations_stale(job.npc_id)


def _expression(worker, job, step, npc, look):
    """One expression: the portrait with only the face changed."""
    cfg, comfy, lib, opt = worker.cfg, worker.comfy, worker.lib, job.options
    data, style, quality, seed, key = look.data, look.style, look.quality, look.seed, look.key
    expr = next(e for e in data["expressions"] if e["id"] == step["key"])
    portrait_meta = lib.get(job.npc_id)["assets"].get("portrait")
    if not portrait_meta:
        raise ComfyError("There is no portrait to edit yet: generate the portrait first")
    pr = prompts.expression_edit(expr["phrase"], style)
    png, used = engines.edit(comfy, opt.get("edit_model"), worker._reference(job, portrait_meta), pr["positive"], seed,
                             quality["steps"], cfg["edit_cfg"], megapixels=quality["edit_megapixels"], negative=pr["negative"],
                             like=portrait_meta.get("size"), cancel=job.cancel)
    worker._engine_note(step, used)
    worker._store(job, ("expressions", expr["id"]), f"expressions/{expr['id']}", png, bool(portrait_meta.get("transparent")),
                style, key, trim=False, prompt=pr, seed=seed, quality=opt["quality"], style_id=npc["style"],
                extra=worker._engine_meta(used))


def _sheet_view(worker, job, step, npc, look):
    """One side of the model sheet."""
    data, seed = look.data, look.seed
    worker.sheeter.make_view(job, npc, data, step["key"], seed)
    worker._engine_note(step, {"engine_note": job.cache.pop("engine_note", None)})


def _sheet(worker, job, step, npc, look):
    """The model sheet, put together from its sides."""
    data = look.data
    worker.sheeter.stitch(job, npc, data)


def _living(worker, job, step, npc, look):
    """The living portrait, put together from the portrait and its expressions."""
    lib = worker.lib
    data = look.data
    try:
        living.assemble(lib, job.npc_id, data)
    except ValueError as e:
        failed = [s for s in job.steps if s.get("status") == "error" and s.get("kind") in ("portrait", "expression")]
        if failed:                                 # what it needs was not made: say why, not a new error of its own
            what = "portrait" if str(e).startswith("There is no portrait") else "expression"
            raise StepSkipped(f"no {what} was made: {failed[0].get('error')}") from None
        raise ComfyError(str(e)) from None


def _not_made(job, kind, keys):
    """A step of this job that should have made what this one needs, and failed or was not run: say why."""
    gone = next((s for s in job.steps if s.get("kind") == kind and s.get("key") in keys
                 and s.get("status") in ("error", "cancelled")), None)
    return gone and (gone.get("error") or gone.get("reason") or "it did not finish")


def _view(worker, job, step, npc, look):
    """A reference view that animation frames are drawn from."""
    data, seed = look.data, look.seed
    if step["key"].startswith(READY):          # a ready view is drawn from the relaxed view of its direction
        side = step["key"][len(READY):]
        why = _not_made(job, "view", views_for(data["animations"]["battle_refs"][side], side))
        if why:
            raise StepSkipped(f"its reference view was not made: {why}")
    if step["key"] == SMALL + "down":           # the small body's front is drawn from the portrait
        why = _not_made(job, "portrait", {None})
        if why:
            raise StepSkipped(f"no portrait was made: {why}")
    elif step["key"].startswith(SMALL):         # and its side and back views from that front
        why = _not_made(job, "view", {SMALL + "down"})
        if why:
            raise StepSkipped(f"the small body's front was not made: {why}")
    worker.animator.make_view(job, npc, data, step["key"], seed)
    worker._engine_note(step, {"engine_note": job.cache.pop("engine_note", None)})


def _direction(worker, job, step, npc, look):
    """One direction of an animation."""
    data, seed = look.data, look.seed
    clip_id, direction = step["key"].split(":")
    needs = views_for(refs_for(data["animations"], data["animations"]["clips"][clip_id], direction), direction) | {direction}
    if small_body(job):                        # the small body's own views, and its front, which every frame is drawn from
        needs = {SMALL + ("down" if v == FRONT_RELAXED else v) for v in needs} | {SMALL + "down"}
    why = _not_made(job, "view", needs)
    if why:                                    # each frame is drawn from that view
        raise StepSkipped(f"no {direction} reference view was made: {why}")
    worker.animator.make_direction(job, step, npc, data, clip_id, direction, seed)
    worker._engine_note(step, {"engine_note": job.cache.pop("engine_note", None)})


def _animation(worker, job, step, npc, look):
    """An animation, put together from its directions."""
    data = look.data
    clip = data["animations"]["clips"].get(step["key"], {})
    views = {s.get("key") for s in job.steps if s.get("kind") == "view"}
    ready = {v for v in views if v.startswith(READY)}
    views = ready if clip.get("stance") else views - ready     # the battle idle is made from its ready views alone
    if not (clip.get("relaxed_front") or clip.get("battle")):
        views.discard(FRONT_RELAXED)           # only the idle and the battle poses are made from it: a walk does not wait
    directions = {s.get("key") for s in job.steps if s.get("kind") == "anim" and s["key"].startswith(step["key"] + ":")}
    why = _not_made(job, "view", views) or _not_made(job, "anim", directions)
    if why:                                    # a direction is missing: nothing whole to assemble
        raise StepSkipped(f"not every direction was made: {why}")
    worker.animator.assemble(job, npc, data, step["key"])
    worker._engine_note(step, {"engine_note": job.cache.pop("engine_note", None)})


RUNNERS = {"portrait": _portrait,
           "sprite": _sprite,
           "expression": _expression,
           "sheet": _sheet_view,
           "sheet_stitch": _sheet,
           "living": _living,
           "view": _view,
           "anim": _direction,
           "assemble": _animation}
