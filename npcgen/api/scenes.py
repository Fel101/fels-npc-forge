"""The scene maker."""
import hashlib
import re

from .. import atomic, config as cfgmod, scene_export, scene_recording, scene_sound, scene_takes, scene_writer
from ..scene_render import ffmpeg_path
from ..scenes import clean_scene, compile_timeline
from ..voice import engines as voice_engines_mod
from .common import clean_options
from .core import ApiError, Raw, current_app, route


@route("GET", "/api/scenes/capabilities")
def scene_capabilities(q, body):
    return {"mp4": bool(ffmpeg_path()), "voice_studio_schema": 1, "director_schema": 1, "studio_schema": 1,
            "stock_voices":voice_engines_mod.stock_voices('kokoro')}


@route("GET", "/api/scenes")
def list_scenes(q, body):
    return current_app().scenes.list()


@route("POST", "/api/scenes")
def create_scene(q, body):
    try:
        return current_app().scenes.create(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/preview")
def preview_scene(q, body):
    app = current_app()
    previous = app.scenes.get(body["id"]) if isinstance(body, dict) and body.get("id") else None
    try:
        draft = clean_scene(body, app.lib, previous)
        return compile_timeline(draft, app.lib, app.scenes)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/suggest")
def suggest_scene(q, body):
    app = current_app()
    raw_scene = body.get('scene') if isinstance(body, dict) else None
    previous = app.scenes.get(raw_scene['id']) if isinstance(raw_scene, dict) and raw_scene.get('id') else None
    try:
        return scene_writer.suggest(body, app.lib, previous)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/scenes/([a-z0-9-]+)")
def get_scene(q, body, scene_id):
    return current_app().scenes.get(scene_id)


@route("POST", "/api/scenes/([a-z0-9-]+)/duplicate")
def duplicate_scene(q, body, scene_id):
    try:
        return current_app().scenes.duplicate(scene_id)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/media")
def upload_scene_sound(q, body, scene_id):
    try:
        return scene_sound.upload(current_app().scenes, scene_id, body)
    except ValueError as e:
        raise ApiError(409 if 'changed since' in str(e) else 400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/takes/([a-z0-9_-]+)/select")
def select_scene_take(q, body, scene_id, beat_id):
    try:
        return scene_takes.select(current_app().scenes, scene_id, beat_id, body)
    except ValueError as e:
        raise ApiError(409 if 'changed since' in str(e) else 400, str(e)) from None


@route("PUT", "/api/scenes/([a-z0-9-]+)")
def update_scene(q, body, scene_id):
    try:
        return current_app().scenes.update(scene_id, body)
    except ValueError as e:
        raise ApiError(409 if "changed since" in str(e) else 400, str(e)) from None


@route("DELETE", "/api/scenes/([a-z0-9-]+)")
def delete_scene(q, body, scene_id):
    app = current_app()
    if app.scene_jobs.busy(scene_id) or app.jobs.busy_scene(scene_id):
        raise ApiError(409, "Cancel scene jobs before deleting this scene")
    app.scenes.delete(scene_id)
    return {"deleted": scene_id}


@route("GET", "/api/scenes/([a-z0-9-]+)/timeline")
def scene_timeline(q, body, scene_id):
    try:
        scene = current_app().scenes.get(scene_id)
        return compile_timeline(scene, current_app().lib, current_app().scenes)
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/render")
def render_scene(q, body, scene_id):
    if current_app().scenes.get(scene_id).get("mode") == "stage3d":
        raise ApiError(400, "Use the 3D stage recorder for this scene")
    if not ffmpeg_path():
        raise ApiError(400, "Install FFmpeg to export MP4 video")
    try:
        return {"job": current_app().scene_jobs.submit(scene_id)}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/voice")
def voice_scene(q, body, scene_id):
    try:
        return {"job": current_app().jobs.submit_scene_voice(scene_id, body)}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/background")
def generate_scene_background(q, body, scene_id):
    options = clean_options(body.get("options"), current_app().cfg)     # the page sends its Models choice; none sent = the app's defaults
    try:
        return {"job": current_app().jobs.submit_scene_background(scene_id, options)}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/scenes/([a-z0-9-]+)/frames")
def upload_scene_frames(q, body, scene_id):
    current_app().scenes.get(scene_id)
    try:
        return {"render": scene_recording.publish(current_app().scenes, scene_id, body["revision"],
                                                  body["fingerprint"], body["frames"])}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("GET", "/api/scenes/jobs/([a-f0-9]+)")
def scene_job(q, body, job_id):
    return current_app().scene_jobs.get(job_id)


@route("POST", "/api/scenes/jobs/([a-f0-9]+)/cancel")
def cancel_scene_job(q, body, job_id):
    return current_app().scene_jobs.cancel(job_id)


@route("GET", "/api/scenes/([a-z0-9-]+)/files/(render/[a-f0-9]+\\.mp4)")
def scene_file(q, body, scene_id, rel):
    path = current_app().scenes.resolve(scene_id, rel)
    if not path.is_file():
        raise ApiError(404, "Scene video not found")
    return Raw(atomic.read_bytes(path), "video/mp4", {"Cache-Control": "no-cache"})


@route("GET", "/api/scenes/([a-z0-9-]+)/files/(audio/[a-z0-9_-]+-[a-f0-9]{10}\\.wav)")
def scene_audio_file(q, body, scene_id, rel):
    path = current_app().scenes.resolve(scene_id, rel)
    if not path.is_file():
        raise ApiError(404, "Scene audio not found")
    return Raw(atomic.read_bytes(path), "audio/wav", {"Cache-Control": "no-cache"})


@route("GET", "/api/scenes/([a-z0-9-]+)/files/(background/[a-f0-9]{10}\\.png)")
def scene_background_file(q, body, scene_id, rel):
    scene = current_app().scenes.get(scene_id)
    if (scene.get("background") or {}).get("file") != rel:
        raise ApiError(404, "Scene background not found")
    path = current_app().scenes.resolve(scene_id, rel)
    if not path.is_file():
        raise ApiError(404, "Scene background not found")
    return Raw(atomic.read_bytes(path), "image/png", {"Cache-Control": "no-cache"})


@route('GET', r'/api/scenes/([a-z0-9-]+)/files/((?:media/[a-f0-9]{64}\.wav|props/[a-f0-9]{64}\.glb))')
def scene_studio_media_file(q, body, scene_id, rel):
    scenes = current_app().scenes; scene = scenes.get(scene_id)
    manifest = [*scene.get('media', {}).values(), *scene.get('prop_sources', {}).values()]
    meta = next((row for row in manifest if row.get('file') == rel), None)
    if not meta:
        raise ApiError(404, 'Scene media not found')
    data = atomic.read_bytes(scenes.resolve(scene_id, rel))
    if hashlib.sha256(data).hexdigest() != meta.get('sha256'):
        raise ApiError(409, 'Scene media changed; review it before use')
    return Raw(data, 'audio/wav' if rel.endswith('.wav') else 'model/gltf-binary', {'Cache-Control': 'no-cache'})


@route("GET", "/api/scenes/([a-z0-9-]+)/export\\.zip")
def export_scene(q, body, scene_id):
    app = current_app()
    scene = app.scenes.get(scene_id)
    try:
        data = scene_export.make_zip(scene, app.scenes, (cfgmod.ROOT / "NOTICE.md").read_text("utf-8"))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    stem = re.sub(r"[^a-z0-9]+", "-", scene["title"].lower()).strip("-")[:60] or "scene"
    return Raw(data, "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-scene.zip"'})
