"""Voices: making, choosing and editing them, lip sync, the voice library and Voice Lab (npcgen/voice)."""
import hashlib

from ..errors import NotFound
from ..library import now
from ..voice import alignment as voice_alignment, audio as voice_audio, audition as voice_audition, authoring as voice_authoring
from ..voice import batch as voice_batch, character_rig as voice_character_rig, comparison as voice_comparison
from ..voice import describe as voice_describe, effects as voice_effects, engines as voice_engines_mod, lab_voice
from ..voice import mesh_rig as voice_mesh_rig, pack as voice_pack_mod, record as voice_record, service as voice_service
from ..voice import transcript_draft as voice_transcript_draft
from ..voice.lab_client import LabClient, LabError
from .common import clean_options, load_npc, submit_all, visible_library
from .core import ApiError, Raw, current_app, route
from .extension_host import check_npc


@route("GET", "/api/voice/engines")
def voice_engines(q, body):
    """Voice authoring options and compatibility metadata for saved records. See /api/voice/lab for available voices."""
    app = current_app()
    return {"engines": voice_engines_mod.choices(), "default": voice_engines_mod.DEFAULT_ENGINE, "lab_api": 1,
            "stock": {e: voice_engines_mod.stock_voices(e) for e in voice_engines_mod.ENGINES if voice_engines_mod.can(e, "stock")}, "presets": voice_describe.presets(), "library_schema": 1,
            "studio_schema": 1, "effects_schema": 1, "effects_caps": voice_effects.capabilities(),
            "audition_schema": 1,
            "alignment_schema": 1, "alignment_caps": voice_alignment.capabilities(app.cfg), "game_export_schema": 1, "character_rig_schema": 1, "mesh_rig_schema": 1,
            "performance_caps": {e: voice_authoring.capabilities(e, directed=True) for e in voice_engines_mod.ENGINES}}


def _voice_library_call(fn):
    try:
        return fn(current_app().voice_library)
    except (ValueError, TypeError) as e:
        raise ApiError(400, str(e)) from None
    except (NotFound, FileNotFoundError):
        raise ApiError(404, "Voice, reference version, or character does not exist") from None


@route("GET", "/api/voice/library")
def voice_library_list(q, body):
    return _voice_library_call(lambda store: {"voices": store.list(q.get("q", [""])[0], q.get("tag", [""])[0],
                                                               q.get("favorites", [""])[0] == "1"), "schema": 1})


@route("POST", "/api/voice/library")
def voice_library_save(q, body):
    npc = _voice_npc(body.get("npc_id"))
    return _voice_library_call(lambda store: {"voice": store.from_npc(npc["id"], body)})


@route("GET", "/api/voice/library/([a-f0-9]{32})")
def voice_library_get(q, body, voice_id):
    return _voice_library_call(lambda store: {"voice": store.get(voice_id)})


@route("PUT", "/api/voice/library/([a-f0-9]{32})")
def voice_library_update(q, body, voice_id):
    return _voice_library_call(lambda store: {"voice": store.update(voice_id, body)})


@route("GET", "/api/voice/library/versions/([a-f0-9]{32})/audio\\.wav")
def voice_library_audio(q, body, version_id):
    return _voice_library_call(lambda store: Raw(store.read_audio(version_id), "audio/wav"))


@route("POST", "/api/voice/library/([a-f0-9]{32})/recordings")
def voice_library_recording(q, body, voice_id):
    return _voice_library_call(lambda store: {"version": store.recording(voice_id, body)})


@route("POST", "/api/voice/library/versions/([a-f0-9]{32})/approval")
def voice_library_approve(q, body, version_id):
    return _voice_library_call(lambda store: {"version": store.approve(version_id, body)})


@route("POST", "/api/voice/library/versions/([a-f0-9]{32})/derive")
def voice_library_derive(q, body, version_id):
    return _voice_library_call(lambda store: {"version": store.derive(version_id, body)})


@route("POST", "/api/voice/library/versions/([a-f0-9]{32})/transcript-draft")
def voice_library_transcript_draft(q, body, version_id):
    """A suggested transcript for the region (default: the whole reference). Nothing is saved; the editor checks it."""
    def draft(store):
        version = store.get_version(version_id)
        language = (version.get("reference") or {}).get("language") or "English"
        return {"draft": voice_transcript_draft.draft(store.read_audio(version_id), start=body.get("start_seconds"),
                                                      end=body.get("end_seconds"), language=language, cfg=current_app().cfg)}
    return _voice_library_call(draft)


@route("POST", "/api/voice/library/versions/([a-f0-9]{32})/denoise")
def voice_library_denoise(q, body, version_id):
    """A new unapproved draft with background noise reduced. Words and timing are unchanged; identity is not checked."""
    return _voice_library_call(lambda store: {"version": store.denoise(version_id, body)})


@route("POST", "/api/voice/library/versions/([a-f0-9]{32})/assign")
def voice_library_assign(q, body, version_id):
    ids = body.get("npc_ids")
    if isinstance(ids, list):
        for npc_id in ids:
            _voice_npc(npc_id)  # Honor extension visibility/adult guards for every selected character.
    return _voice_library_call(lambda store: {"npcs": [voice_authoring.annotate(npc) for npc in store.assign(version_id, ids)]})


@route("GET", "/api/npcs/([a-z0-9-]+)/voice/references")
def voice_reference_history(q, body, npc_id):
    v = voice_record.voice_of(_voice_npc(npc_id))
    return {"references": v.get("reference_history", []), "active_id": voice_record.identity_id(v)}


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/references/([a-f0-9]{12,32})/select")
def voice_reference_restore(q, body, npc_id, reference_id):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_authoring.annotate(voice_record.restore_reference(store.lib, npc_id, reference_id)))


def _voice_npc(npc_id):
    return check_npc(load_npc(npc_id))


@route("POST", "/api/voice/batch")
def voice_batch_route(q, body):
    """Voice many characters: {npc_ids, engine, takes 1-4, lines: bool, redo: bool}. Each gets the voice its sheet suggests
    (unless it has voice settings), `takes` takes with the first used until you pick one on the Review page, and optionally
    its dialogue voiced in the same job. A character whose voice you picked keeps it unless redo is set."""
    ids = body.get("npc_ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ApiError(400, "npc_ids must be a non-empty list")
    try:
        request = voice_batch.clean_request(body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    npcs = [check_npc(load_npc(npc_id)) for npc_id in list(dict.fromkeys(ids))[:1000]]
    jobs = submit_all(npcs, {"voice": request}, clean_options({}, current_app().cfg))
    return {"jobs": jobs, "skipped": len(npcs) - len(jobs)}


@route("GET", "/api/voice/review")
def voice_review(q, body):
    """Characters whose voice waits for you (batch takes, first take in use), with their takes."""
    return voice_batch.review_rows(current_app().lib, [n["id"] for n in visible_library()])


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/suggest")
def voice_suggest(q, body, npc_id):
    """The voice the character sheet suggests: a description, the best stock voices, and what a take reads."""
    npc = load_npc(npc_id)
    if isinstance(body.get("npc"), dict):                   # the unsaved sheet in the editor, if the page sends it
        npc = {**npc, **{k: body["npc"][k] for k in ("profile", "setting", "style", "morphology") if k in body["npc"]}}
    v = voice_record.voice_of(npc)
    return {"description": voice_describe.describe(npc), "stock": voice_describe.stock_match(npc)[:6],
            "script": voice_describe.take_script(npc, v["language"]), "adult": voice_describe.is_adult(npc)}


@route("GET", "/api/voice/lab")
def voice_lab(q, body):
    """Find Voice Lab and list the named preset and Cast voices it offers."""
    try:
        lab = LabClient.discover()
        return {"connected": True, "voices": lab.voices(), "url": lab.url}
    except LabError as error:
        return {"connected": False, "voices": [], "message": str(error)}


@route("PUT", "/api/npcs/([a-z0-9-]+)/voice/lab")
def voice_lab_assign(q, body, npc_id):
    """Use a named Voice Lab voice for new speech while keeping the character's saved WAV files."""
    _voice_npc(npc_id)
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ApiError(400, "Choose a voice from Voice Lab's list.")
    try:
        selected = lab_voice.assign(LabClient.discover(), name)
    except LabError as error:
        raise ApiError(400 if error.code in ("voice_missing", "voice_not_ready") else 503, str(error)) from None
    return voice_authoring.annotate(current_app().lib.update(npc_id, lambda rec: lab_voice.save(rec, selected)))


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/lab")
def voice_lab_create(q, body, npc_id):
    """Queue a new Voice Lab Cast voice from a description or an uploaded or saved reference recording."""
    npc = _voice_npc(npc_id)
    lib = current_app().lib
    try:
        if body.get("source") == "recording" and "audio" in body:
            transcript = str(body.get("transcript") or "").strip()
            if not 3 <= len(transcript) <= 600:
                raise ValueError("Enter the exact words the recording says (3 to 600 characters).")
            if body.get("consent") is not True:
                raise ValueError("Confirm that you may use the recording in Voice Lab.")
            wav, _ = voice_audio.check_upload(voice_service.decode_upload(body["audio"]))
            digest = hashlib.sha256(wav).hexdigest()
            ref = {"file": f"voice/references/{digest}.wav", "sha256": digest, "text": transcript}
            request = lab_voice.request(npc, body, uploaded=ref)
            lib.write_asset(npc_id, ref["file"], wav)
        else:
            request = lab_voice.request(npc, body)
        if request.get("reference") and "sha256" not in request["reference"]:
            frozen = voice_record.freeze_voice(lib, npc_id, {"reference": request["reference"]})
            request["reference"] = frozen["reference"]
    except (ValueError, KeyError, OSError) as error:
        raise ApiError(400, str(error)) from None
    return {"job": _voice_job(npc_id, {"lab_create": request, "quick": True})}


@route("PUT", "/api/npcs/([a-z0-9-]+)/voice")
def voice_save(q, body, npc_id):
    npc = _voice_npc(npc_id)
    try:
        clean = voice_record.clean_settings(body, npc)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return voice_authoring.annotate(current_app().lib.update(npc_id, lambda rec: voice_record.save_settings(rec, clean, current_app().lib)))


@route("PUT", "/api/npcs/([a-z0-9-]+)/voice/studio")
def voice_studio_save(q, body, npc_id):
    npc = _voice_npc(npc_id)
    try:
        studio = voice_authoring.clean_studio(body)
        voice = voice_record.voice_of(npc)
        speaker = voice_record.speaker_for(voice)
        for preset in studio["presets"]:
            voice_authoring.validate_performance({k: preset[k] for k in ("direction", "parameters", "effects") if k in preset},
                                                 speaker, lab_voice=voice.get("lab_voice"))
            problem = voice_describe.adult_problem(npc, preset["direction"])
            if problem:
                raise ValueError(problem)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    def apply(rec):
        v = voice_record.voice_of(rec)
        v["studio"] = studio
        v["updated"] = now()
        rec["voice"] = v
    return voice_authoring.annotate(current_app().lib.update(npc_id, apply))


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/studio/preview")
def voice_studio_preview(q, body, npc_id):
    npc = _voice_npc(npc_id)
    try:
        text = str(body.get("text") or "")
        if not text or len(text) > 500:
            raise ValueError("Preview needs 1-500 characters")
        v = voice_record.voice_of(npc)
        if "studio" in body:
            v["studio"] = voice_authoring.clean_studio(body["studio"])
        _, _, details = voice_authoring.prepare(v, text, preset_id=body.get("performance_id"))
        return {"authored_text": text, **details}
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/effects/preview")
def voice_effects_preview(q, body, npc_id):
    npc = _voice_npc(npc_id)
    try:
        return voice_effects.preview(current_app().lib, npc, body.get("source"), body.get("effects", {}))
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/lip-sync/preview")
def voice_alignment_preview(q, body, npc_id):
    npc = _voice_npc(npc_id)
    try:
        return voice_alignment.analyze_source(current_app().lib, npc, body.get('source'),
            body.get('settings', (voice_record.voice_of(npc).get('studio') or {}).get('lip_sync')), current_app().cfg)
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise ApiError(400, str(e)) from None


@route('GET', '/api/npcs/([a-z0-9-]+)/voice/rigs')
def voice_rigs(q, body, npc_id):
    npc = _voice_npc(npc_id)
    return {kind: voice_character_rig.describe(current_app().lib, npc, kind) for kind in voice_character_rig.KINDS}


@route('GET','/api/npcs/([a-z0-9-]+)/voice/mesh-rig')
def voice_mesh_get(q,body,npc_id):
    return voice_mesh_rig.describe(current_app().lib,_voice_npc(npc_id))


@route('PUT','/api/npcs/([a-z0-9-]+)/voice/mesh-rig')
def voice_mesh_save(q,body,npc_id):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store:voice_authoring.annotate(voice_mesh_rig.save(store.lib,npc_id,body)))


@route('PUT', '/api/npcs/([a-z0-9-]+)/voice/rig/(portrait|sprite)')
def voice_rig_save(q, body, npc_id, kind):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_authoring.annotate(voice_character_rig.save(store.lib, npc_id, kind, body)))


@route('POST', '/api/npcs/([a-z0-9-]+)/voice/rig/(portrait|sprite)/frames')
def voice_rig_frame(q, body, npc_id, kind):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_authoring.annotate(voice_character_rig.upload(store.lib, npc_id, kind, body)))


@route('POST', '/api/npcs/([a-z0-9-]+)/voice/rig/(portrait|sprite)/restore/([a-f0-9]{64})')
def voice_rig_restore(q, body, npc_id, kind, version):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_authoring.annotate(voice_character_rig.restore(store.lib,npc_id,kind,version)))


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/lip-sync")
def voice_alignment_save(q, body, npc_id):
    npc = _voice_npc(npc_id)
    key = body.get('source')
    if not isinstance(key, str) or not key.startswith(('line:', 'test:')):
        raise ApiError(400, 'Choose a dialogue line or speech test to update its alignment')
    try:
        app = current_app()
        result = voice_alignment.analyze_source(app.lib, npc, key, (voice_record.voice_of(npc).get('studio') or {}).get('lip_sync'), app.cfg)
        captured = voice_alignment.source(npc, key)
        def apply(rec):
            current = voice_alignment.source(rec, key)
            if current.get('file') != captured.get('file') or hashlib.sha256(app.lib.read_asset(npc_id, current['file'])).hexdigest() != result['lip_sync']['audio_sha256']:
                raise ValueError('The speech clip changed while it was being aligned; try again')
            if voice_alignment.signature((voice_record.voice_of(rec).get('studio') or {}).get('lip_sync')) != result['lip_sync']['config_signature']:
                raise ValueError('Lip-sync settings changed while the clip was being aligned; try again')
            current['lip_sync'] = result['lip_sync']
        return voice_authoring.annotate(app.lib.update(npc_id, apply))
    except (ValueError, KeyError, FileNotFoundError) as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/comparisons")
def voice_comparison_create(q, body, npc_id):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_comparison.create(store.lib, npc_id, body))


@route("PUT", "/api/npcs/([a-z0-9-]+)/voice/comparisons/([a-f0-9]{12})/candidates/([a-f0-9]{8})")
def voice_comparison_review(q, body, npc_id, comparison_id, take_id):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_comparison.review(store.lib, npc_id, comparison_id, take_id, body))


def _voice_job(npc_id, request):
    npc = _voice_npc(npc_id)
    if request.get("voice_snapshot"):
        try:
            request["voice_snapshot"] = voice_record.freeze_voice(current_app().lib, npc_id, request["voice_snapshot"])
        except ValueError as e:
            raise ApiError(400, str(e)) from None
    return current_app().jobs.submit(npc, {"voice": request}, clean_options({}, current_app().cfg))


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/takes")
def voice_takes(q, body, npc_id):
    """Queue 1-4 candidate voices (the quick lane: they run before waiting picture jobs, never in the middle of one)."""
    npc = _voice_npc(npc_id)
    if isinstance(body.get("settings"), dict):              # save what the designer shows first, so the takes match it
        try:
            clean = voice_record.clean_settings(body["settings"], npc)
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        npc = current_app().lib.update(npc_id, lambda rec: voice_record.save_settings(rec, clean, current_app().lib))
    try:
        request = voice_service.takes_request(npc, body,current_app().cfg)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {"job": _voice_job(npc_id, request)}


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/takes/([a-f0-9]+)/select")
def voice_select(q, body, npc_id, take_id):
    _voice_npc(npc_id)
    try:
        return voice_authoring.annotate(voice_record.select_take(current_app().lib, npc_id, take_id))
    except NotFound:
        raise ApiError(404, "That take does not exist") from None
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("DELETE", "/api/npcs/([a-z0-9-]+)/voice/takes/([a-f0-9]+)")
def voice_delete_take(q, body, npc_id, take_id):
    npc = load_npc(npc_id)
    if take_id in voice_comparison.protected_take_ids(voice_record.voice_of(npc)):
        raise ApiError(400, "This candidate is retained by a comparison session")
    lib = current_app().lib

    def apply(rec):
        v = voice_record.voice_of(rec)
        take = next((t for t in v["takes"] if t["id"] == take_id), None)
        if take is None:
            raise NotFound(take_id)
        v["takes"] = [t for t in v["takes"] if t["id"] != take_id]
        lib.remove_asset_files(npc_id, take)
        rec["voice"] = v
    try:
        return lib.update(npc_id, apply)
    except NotFound:
        raise ApiError(404, "That take does not exist") from None


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/test")
def voice_test(q, body, npc_id):
    """Say a line (or preview a mood) in the current voice: a quick job, its clip lands in voice/tests/."""
    npc = _voice_npc(npc_id)
    try:
        request = voice_service.test_request(npc, body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {"job": _voice_job(npc_id, request)}


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/auditions")
def voice_audition_create(q, body, npc_id):
    npc = _voice_npc(npc_id)
    session_id, request = _voice_library_call(lambda store: voice_audition.request(store.lib, npc, body))
    try:
        job = _voice_job(npc_id, request)
    except Exception as error:
        voice_audition.attach_job(current_app().lib, npc_id, session_id, error=str(error))
        raise
    saved = voice_audition.attach_job(current_app().lib, npc_id, session_id, job=job['id'])
    return {"job": job, "npc": voice_authoring.annotate(saved)}


@route("PUT", "/api/npcs/([a-z0-9-]+)/voice/auditions/([a-f0-9]{12})/cases/([a-z]+)")
def voice_audition_review(q, body, npc_id, session_id, case_id):
    _voice_npc(npc_id)
    return _voice_library_call(lambda store: voice_audition.review(store.lib, npc_id, session_id, case_id, body))


@route("GET", "/api/npcs/([a-z0-9-]+)/voice/auditions/([a-f0-9]{12})/pack\\.zip")
def voice_audition_pack(q, body, npc_id, session_id):
    npc = _voice_npc(npc_id)
    data = _voice_library_call(lambda store: voice_audition.pack(store.lib, npc, session_id))
    return Raw(data, 'application/zip', {'Content-Disposition': f'attachment; filename="{npc_id}-audition-{session_id}.zip"'})


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/lines")
def voice_lines(q, body, npc_id):
    """Voice the dialogue lines named in `ids` (every line when none are named) in the saved voice."""
    npc = _voice_npc(npc_id)
    try:
        request = voice_service.lines_request(npc, body)
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return {"job": _voice_job(npc_id, request)}


@route("GET", "/api/npcs/([a-z0-9-]+)/voice-pack\\.zip")
def voice_pack(q, body, npc_id):
    """The voice and every up-to-date voiced line, with lip-sync tracks and the dialogue files (npcgen/voice/pack.py)."""
    try:
        data, stem = voice_pack_mod.build(current_app().lib, load_npc(npc_id))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
    return Raw(data, "application/zip", {"Content-Disposition": f'attachment; filename="{stem}-voice-pack.zip"'})


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/upload")
def voice_upload(q, body, npc_id):
    """A recording to copy: {audio: WAV data URL, text, consent: true}. The page converts any clip to 16 kHz mono WAV so 40 s
    fits the 2 MB request limit; that is plenty for the models to copy a voice from."""
    npc = _voice_npc(npc_id)
    try:
        return voice_authoring.annotate(voice_service.apply_upload(current_app().lib, npc, body))
    except ValueError as e:
        raise ApiError(400, str(e)) from None


@route("POST", "/api/npcs/([a-z0-9-]+)/voice/copy")
def voice_copy(q, body, npc_id):
    npc = _voice_npc(npc_id)
    source_id = body.get("from")
    if not isinstance(source_id, str) or source_id == npc_id:
        raise ApiError(400, "Name another character to copy the voice from")
    try:
        return voice_authoring.annotate(voice_service.apply_copy(current_app().lib, npc, load_npc(source_id)))
    except ValueError as e:
        raise ApiError(400, str(e)) from None
