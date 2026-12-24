"""A job asked for with `wait_for_comfy` (the page's are) while ComfyUI is closed: it is put aside until ComfyUI answers instead
of failing, the jobs behind it go on, and it can still be cancelled, retried and kept over a restart. A program that does not
ask for it gets comfy_down at once, as before (tests/test_job_codes.py). Nothing here needs ComfyUI."""
import time

import pytest
from test_job_codes import finish, make_jobs, queue_job

from npcgen import creatures, items, jobs as jobsmod, service
from npcgen.comfy import ComfyStopped, ComfyUnreachable
from npcgen.config import DEFAULTS
from npcgen.jobs import NOT_RUN, WAITING_FOR_COMFY, Jobs


class Switch:
    """A ComfyUI that is closed until `open` is set."""
    models = {}
    open = False

    def health(self, timeout=5):
        return {"online": self.open, "missing": []}


def needs_comfy(ran, comfy):
    def run_step(self, job, step):
        if step["kind"] != "voice" and not comfy.open:
            raise ComfyUnreachable("Cannot reach ComfyUI at http://127.0.0.1:8188. Is it running?")
        ran.append((job.id, step["kind"]))
    return run_step


def waiting_jobs(tmp_path, monkeypatch, run_step, comfy):
    monkeypatch.setattr(jobsmod, "COMFY_LOOK_SECONDS", 0.02)
    jobs = make_jobs(tmp_path, monkeypatch, run_step)
    jobs.comfy = comfy
    return jobs


def ask(jobs, *steps, npc_id="mira-vale-123456"):
    """Queue a job as the page does. (The option is set before the worker can see the job.)"""
    with jobs.lock:
        job = queue_job(jobs, *steps, npc_id=npc_id)
        job.options["wait_for_comfy"] = True
    return job


def row_of(jobs, job):
    return next(r for r in jobs.snapshot() if r["id"] == job.id)


def until(test, seconds=10.0):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def test_a_job_waits_for_comfyui_lets_the_others_go_on_and_then_runs_by_itself(tmp_path, monkeypatch):
    ran, comfy = [], Switch()
    jobs = waiting_jobs(tmp_path, monkeypatch, needs_comfy(ran, comfy), comfy)
    try:
        first = ask(jobs, ("portrait", None), ("expression", "happy"))
        second = ask(jobs, ("portrait", None))
        voice = queue_job(jobs, ("voice", "takes"))
        assert finish(jobs, voice)["status"] == "done"                      # behind two jobs that wait, and not held up by them
        until(lambda: len(jobs.parked) == 2)
        row = row_of(jobs, first)
        assert row["status"] == "queued" and row["error"] is None and row["code"] is None and row["finished_at"] is None
        assert [(s["status"], s.get("detail")) for s in row["steps"]] == [("pending", WAITING_FOR_COMFY), ("pending", None)]
        assert "seconds" not in row["steps"][0]
        assert not jobs.busy()                                              # nothing is held up: an update may start, for one
        assert jobs.busy_npc("mira-vale-123456")

        comfy.open = True
        assert finish(jobs, first)["status"] == finish(jobs, second)["status"] == "done"
        assert ran == [(voice.id, "voice"), (first.id, "portrait"), (first.id, "expression"), (second.id, "portrait")]
        assert "detail" not in row_of(jobs, first)["steps"][0] and jobs.parked == []
    finally:
        jobs.close()


def test_a_waiting_job_can_be_cancelled_and_retried_and_runs_once(tmp_path, monkeypatch):
    ran, comfy = [], Switch()
    jobs = waiting_jobs(tmp_path, monkeypatch, needs_comfy(ran, comfy), comfy)
    try:
        job = ask(jobs, ("portrait", None))
        until(lambda: jobs.parked)
        jobs.cancel(job.id)
        assert row_of(jobs, job)["status"] == "cancelled" and jobs.parked == []
        comfy.open = True
        time.sleep(0.1)
        assert ran == [] and row_of(jobs, job)["status"] == "cancelled"      # ComfyUI coming back does not bring it back
        jobs.retry(job.id)
        assert finish(jobs, job)["status"] == "done" and ran == [(job.id, "portrait")]
    finally:
        jobs.close()


def test_a_job_that_waited_is_kept_over_a_restart(tmp_path, monkeypatch):
    ran, comfy = [], Switch()
    jobs = waiting_jobs(tmp_path, monkeypatch, needs_comfy(ran, comfy), comfy)
    job = ask(jobs, ("portrait", None))
    until(lambda: jobs.parked)
    jobs.close()
    comfy.open = True
    again = Jobs(jobs.cfg, comfy, jobs.lib, state_path=tmp_path / "jobs.json")
    try:
        row = finish(again, job)
        assert row["status"] == "done" and "detail" not in row["steps"][0] and ran == [(job.id, "portrait")]
    finally:
        again.close()


def test_comfyui_that_dies_on_a_step_or_goes_away_again_and_again_fails_it(tmp_path, monkeypatch):
    """Waiting is for a ComfyUI that is closed. One that a step takes down would be started, taken down and waited for, for ever."""
    tries, comfy = [], Switch()
    comfy.open = True

    def run_step(self, job, step):
        tries.append(step["kind"])
        raise (ComfyStopped("ComfyUI stopped") if step["kind"] == "crash" else ComfyUnreachable("Cannot reach ComfyUI at x"))

    jobs = waiting_jobs(tmp_path, monkeypatch, run_step, comfy)
    try:
        crashed = finish(jobs, ask(jobs, ("crash", None), ("portrait", None)))
        assert crashed["status"] == "error" and crashed["code"] == "comfy_down" and tries == ["crash"]
        assert crashed["steps"][1]["reason"] == NOT_RUN["comfy_down"]
        flaky = finish(jobs, ask(jobs, ("portrait", None)))
        assert flaky["code"] == "comfy_down" and tries.count("portrait") == jobsmod.COMFY_WAITS + 1
    finally:
        jobs.close()


def test_retry_can_ask_a_job_that_failed_before_to_wait(tmp_path, monkeypatch):
    ran, comfy = [], Switch()
    jobs = waiting_jobs(tmp_path, monkeypatch, needs_comfy(ran, comfy), comfy)
    try:
        job = queue_job(jobs, ("portrait", None))
        assert finish(jobs, job)["code"] == "comfy_down"
        jobs.retry(job.id)
        assert finish(jobs, job)["code"] == "comfy_down"                     # as a program that does not ask for it gets
        jobs.retry(job.id, wait_for_comfy=True)
        until(lambda: jobs.parked)
        comfy.open = True
        assert finish(jobs, job)["status"] == "done"
    finally:
        jobs.close()


@pytest.mark.parametrize("clean", [service.clean_options, items.clean_options])
def test_only_a_request_that_asks_for_it_waits(clean):
    assert clean({}, DEFAULTS)["wait_for_comfy"] is False
    assert clean({"wait_for_comfy": True}, DEFAULTS)["wait_for_comfy"] is True


def test_a_creatures_and_a_scene_backgrounds_job_carry_it_too(tmp_path, monkeypatch):
    ran, comfy = [], Switch()
    jobs = waiting_jobs(tmp_path, monkeypatch, needs_comfy(ran, comfy), comfy)

    class One:
        def __init__(self, record):
            self.record = record

        def get(self, _id):
            return self.record

    monkeypatch.setattr(creatures, "plan", lambda creature, request: [
        {"kind": "creature_concept", "key": "concept", "label": "Concept", "status": "pending", "error": None}])
    try:
        jobs.creatures = One({"id": "wolf", "name": "Wolf"})
        jobs.scenes = One({"id": "gate", "title": "The gate", "mode": "stage3d", "background_prompt": "a city gate"})
        wolf = jobs.submit_creature("wolf", {}, {"wait_for_comfy": True})
        gate = jobs.submit_scene_background("gate", service.clean_options({"wait_for_comfy": True}, DEFAULTS))
        until(lambda: {job.id for job in jobs.parked} == {wolf["id"], gate["id"]})
    finally:
        jobs.close()
