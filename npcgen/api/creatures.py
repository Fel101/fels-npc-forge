"""The Creatures tab: npcgen/creatures.py keeps them, npcgen/creaturemaker.py makes them."""
from .. import atomic, creature_projects, creaturepack, creatures as creature_records
from ..errors import NotFound
from .core import ApiError, FILE_TYPES, Raw, current_app, route


def load_creature(creature_id):
    try:
        return current_app().creatures.get(creature_id)
    except NotFound:
        raise ApiError(404, f"No creature with id {creature_id}") from None


@route("GET", "/api/creatures")
def list_creatures(q, body):
    raw = q.get("project", [None])[0]                           # ?project=<game> keeps one game's creatures (a name or a slug)
    project = None if raw is None else creature_records.project_slug(raw)
    return {"creatures": current_app().creatures.list(project), "briefs": creature_records.load_briefs(),
            "body_plans": list(creature_records.BODY_PLANS), "rig_built": list(creature_records.RIG_BUILT),
            "plans": creature_records.PLANS, "projects": current_app().creatures.projects.list(),
            "engines": list(creature_projects.ENGINES),
            "stages": [{"id": stage, "label": creature_records.STAGE_LABEL[stage]} for stage in creature_records.STAGES]}


@route("POST", "/api/creatures")
def create_creature(q, body):
    store = current_app().creatures
    if body.get("seed_bestiary"):
        game = creature_records.project_slug(body.get("project"))   # a game's brief creatures, or every game's when none is named
        return store.seed(game) if game else store.seed_all()
    try:
        created = store.create(creature_records.clean_creature(body, store.game(body.get("project"))))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return creature_view(created["id"], created)


def creature_view(creature_id, creature):
    """A creature as the editor reads it: what is on disk (`has`), what the game-model step measured (`report`) and the
    licence rating of the engines that made it (`licence`)."""
    view = dict(creature)
    view["has"] = view.pop("_on_disk", {})
    view["report"] = current_app().creatures.report(creature_id)
    view["licence"] = current_app().creatures.licence(creature_id)
    view["candidates"] = current_app().creatures.candidates(creature_id)
    view["freshness"] = current_app().creatures.freshness(creature_id, creature)     # what each stage was made from
    return view


@route("GET", "/api/creatures/([a-z0-9-]+)")
def get_creature(q, body, creature_id):
    return creature_view(creature_id, load_creature(creature_id))


@route("PUT", "/api/creatures/([a-z0-9-]+)")
def update_creature(q, body, creature_id):
    current = load_creature(creature_id)
    merged = {key: current.get(key) for key in creature_records.EDITABLE}     # a partial edit keeps what it does not name
    merged.update(body)
    try:
        fields = creature_records.clean_creature(merged, current_app().creatures.game(merged.get("project")))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    def apply(creature):
        creature.update(fields)
    return creature_view(creature_id, current_app().creatures.update(creature_id, apply))


@route("DELETE", "/api/creatures/([a-z0-9-]+)")
def delete_creature(q, body, creature_id):
    load_creature(creature_id)
    if current_app().jobs.busy_creature(creature_id):
        raise ApiError(409, "This creature is being made: wait for its job to finish first")
    current_app().creatures.delete(creature_id)
    return {"deleted": creature_id}


@route("GET", "/api/creature-projects")
def list_creature_projects(q, body):
    """The games creatures are made for (npcgen/creature_projects.py), and the engines a pack can be installed for."""
    return {"projects": current_app().creatures.projects.list(), "engines": list(creature_projects.ENGINES),
            "body_plans": list(creature_records.BODY_PLANS)}


@route("GET", "/api/creature-projects/([a-z0-9-]+)")
def get_creature_project(q, body, slug):
    project = current_app().creatures.projects.get(slug)
    if project is None:
        raise ApiError(404, f"No game with the slug {slug}")
    return project


@route("POST", "/api/creature-projects")
def create_creature_project(q, body):
    """A new game, from the Projects panel. A slug a game already has is refused (409): an existing game is changed with PUT."""
    try:
        return current_app().creatures.projects.create(str(body.get("slug") or ""), body, creature_records.BODY_PLANS)
    except creature_projects.ProjectExists as e:
        raise ApiError(409, str(e)) from None
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("PUT", "/api/creature-projects/([a-z0-9-]+)")
def put_creature_project(q, body, slug):
    """Create a game, or change one: its triangle budget, style, licence rule and clip names. A licence acceptance is only the
    director's own record, sent from the Projects panel."""
    try:
        return current_app().creatures.projects.put(slug, body, creature_records.BODY_PLANS)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/creatures/([a-z0-9-]+)/make")
def make_creature(q, body, creature_id):
    """Queue the steps: body {"request": {"steps": ["concept", "3d", "prep"], "redo": [...]}, "options": {}}."""
    load_creature(creature_id)
    app = current_app()
    if app.jobs.busy_creature(creature_id):
        raise ApiError(409, "This creature is already being made")
    options = dict(body.get("options") or {})
    try:
        if body.get("preview"):                                 # what the request would make, and what it leaves out of date (nothing is queued)
            creature = app.creatures.get(creature_id)
            steps = creature_records.plan(creature, body.get("request"))
            return {"steps": steps, "out_of_date": creature_records.out_of_date(creature_records.exists(creature),
                                                                              [step["key"] for step in steps])}
        if "seeds" in options:                                  # a picture grid: its seeds are checked before the job is queued
            options["seeds"] = creature_records.clean_seeds(options["seeds"])
        return {"job": app.jobs.submit_creature(creature_id, body.get("request"), options)}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/creatures/([a-z0-9-]+)/concept/choose")
def choose_creature_concept(q, body, creature_id):
    """Make one picture of the last grid the concept picture (and approve it): body {"seed": n}."""
    load_creature(creature_id)
    if current_app().jobs.busy_creature(creature_id):
        raise ApiError(409, "This creature is being made: choose a picture when the job finishes")
    try:
        seed = int(body.get("seed"))
    except (TypeError, ValueError):
        raise ApiError(400, "Choose a picture by its seed") from None
    try:
        return creature_view(creature_id, current_app().creatures.choose_concept(creature_id, seed))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/creatures/([a-z0-9-]+)/approve")
def approve_creature(q, body, creature_id):
    """Approve the concept picture, so its 3D model can be made."""
    load_creature(creature_id)
    try:
        return creature_view(creature_id, current_app().creatures.approve_concept(creature_id))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/creatures/([a-z0-9-]+)/files/(.+)")
def creature_file(q, body, creature_id, rel):
    try:
        path = current_app().creatures.resolve(creature_id, rel)
    except NotFound:
        raise ApiError(404, "Not found") from None
    suffix = path.suffix.lower()
    if not path.is_file() or suffix not in (*FILE_TYPES, ".log") or path.name in ("creature.json",):
        raise ApiError(404, "Not found")
    stat = path.stat()
    kind = FILE_TYPES.get(suffix, "text/plain; charset=utf-8")
    return Raw(atomic.read_bytes(path), kind, {"Cache-Control": "no-cache"}, etag=f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"')


@route("GET", "/api/creatures/([a-z0-9-]+)/pack\\.zip")
def creature_pack(q, body, creature_id):
    """The creature's pack (npcgen/creaturepack.py): the game model, its concept picture and a manifest, as one ZIP."""
    try:
        files = creaturepack.build(current_app().creatures, creature_id)
    except NotFound:
        raise ApiError(404, f"No creature with id {creature_id}") from None
    except ValueError as e:
        raise ApiError(409, str(e)) from None
    name = creature_id + "-pack.zip"
    return Raw(creaturepack.zip_bytes(files), "application/zip", {"Content-Disposition": f'attachment; filename="{name}"'})
