"""A scheduled routine run that waits in the queue (T11.3, T11.1): what
changed between the schedule firing and the run starting is checked again
when it starts. A routine deleted meanwhile never runs as a free-form
request, a routine saved again with another plan gets its own first dry
run, and a screen that locked meanwhile skips it."""

import asyncio

from test_session_turn_fixes import session, settle

from skydive.gateway.schedules import ScheduledRuns, run_key
from skydive.storage.routines import Routine
from skydive.system.types import Frame


def plan(request="send the weekly report"):
    return Routine.read({"request": request, "target": "Mail", "steps": [{"action": "plan"}]})


def private(s, routine):
    s.target_app, s.capture_mode, s.session_mode = "Mail", "app", "background"
    s.modes, s.local = ["dry-run", "background"], False  # a remote client bound to one app
    s.routines = {"weekly report": routine}
    s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))


def run_queued(tmp_path, change, prior_runs=0, also_queue=()):
    """A scheduled run queued behind "first task"; `change(s)` runs while it waits."""
    result = {}

    async def go():
        s, script = session(tmp_path)
        private(s, plan())
        runs = ScheduledRuns(s.cfg.data_dir)
        for _ in range(prior_runs):
            runs.record(run_key("run weekly report", plan()))
        try:
            await s.start("first task", user=True)
            await settle()
            await s._on_text({"text": "run weekly report", "routine_only": True, "scheduled": True}, "")
            for extra in also_queue:
                await s.start(extra, user=True)
            assert len(s.queue) == 1 + len(also_queue)
            change(s)
            script.finish("first task")
            await settle(200)
            result["started"] = list(script.started)
            result["modes"] = list(script.modes)
            result["views"] = s.task_service.views()
            result["counts"] = runs.counts()
            for title in script.started:
                script.finish(title)
            await settle()
        finally:
            await s.close()

    asyncio.run(go())
    return result


def test_a_routine_deleted_while_its_scheduled_run_waits_never_runs(tmp_path):
    r = run_queued(tmp_path, lambda s: setattr(s, "routines", {}), prior_runs=1)
    assert r["started"] == ["first task"]  # never planned as the free-form request "run weekly report"
    queued = [v for v in r["views"] if v["title"] == "run weekly report"][0]
    assert queued["state"] == "stopped" and "deleted" in queued["notes"][-1]
    assert r["counts"] == {run_key("run weekly report", plan()): 1}  # nothing counted for a run that never ran


def test_a_routine_saved_again_with_another_plan_while_queued_gets_a_dry_run(tmp_path):
    changed = plan(request="delete the weekly report")
    r = run_queued(tmp_path, lambda s: s.routines.update({"weekly report": changed}), prior_runs=1)
    assert r["started"] == ["first task", "run weekly report"]
    assert r["modes"][1] == "dry-run"  # the old plan had run before; this one never has
    assert r["counts"].get(run_key("run weekly report", changed)) == 1


def test_the_same_plan_queued_acts_after_its_first_run(tmp_path):
    r = run_queued(tmp_path, lambda s: None, prior_runs=1)
    assert r["started"] == ["first task", "run weekly report"] and r["modes"][1] != "dry-run"
    assert r["counts"] == {run_key("run weekly report", plan()): 2}


def test_a_screen_locked_while_the_scheduled_run_waits_skips_it(tmp_path):
    r = run_queued(tmp_path, lambda s: s.state.update(screen_locked=True), prior_runs=1)
    assert r["started"] == ["first task"]
    queued = [v for v in r["views"] if v["title"] == "run weekly report"][0]
    assert queued["state"] == "stopped" and "locked" in queued["notes"][-1]
    assert r["counts"] == {run_key("run weekly report", plan()): 1}


def test_a_skipped_scheduled_run_lets_the_next_request_start(tmp_path):
    """Before: the skipped run started no job and never moved the queue on,
    so a request waiting behind it sat there until some other task ended."""
    r = run_queued(tmp_path, lambda s: setattr(s, "routines", {}), prior_runs=1, also_queue=("second task",))
    assert r["started"] == ["first task", "second task"]
