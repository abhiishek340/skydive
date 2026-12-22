"""Every run ends with its own reason and a receipt (T8.2, upstream #96)."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_brain import make

from skydive.agent import RunResult
from skydive.agent.receipt import ENDINGS, MAX_LINES, build_receipt, ending_reason, receipt_text, stop_reason
from skydive.gateway.session import Session
from skydive.models.deciders.fake import FakeDecider
from skydive.system.clock import ActionTiming
from skydive.system.config import Config

FAKE_KEY = "-".join(["sk", "test", "0123456789abcdef"])  # joined at runtime: not a literal for secret scanners


def with_events(brain):
    brain.events = []
    orig = brain._log

    def log(type_, **fields):
        brain.events.append({"type": type_, **fields})
        orig(type_, **fields)

    brain._log = log
    return brain


# ---------------------------------------------------------------- endings


def test_every_ending_has_its_own_reason():
    results = {
        "done": RunResult("done", summary="opened Mail"),
        "asked": RunResult("asked", summary="Which Anna?"),
        "unverified": RunResult("unverified", error="model said done but step_done p=0.20 < 0.5"),
        "max_turns": RunResult("max_turns", turns=6),
        "timeout": RunResult("timeout"),
        "stopped": RunResult("stopped", summary="Esc twice"),
        "stuck": RunResult("stuck", error="skipped a third attempt at the same actions: click 1 2"),
        "error": RunResult("error", error="HTTPStatusError: 401"),
    }
    assert set(results) == set(ENDINGS)
    reasons = {status: ending_reason(r) for status, r in results.items()}
    assert len(set(reasons.values())) == len(ENDINGS)  # no two endings read the same
    assert reasons["done"] == "Done: opened Mail"
    assert reasons["asked"] == "Waiting for your answer: Which Anna?"
    assert reasons["error"] == "Task failed: HTTPStatusError: 401"
    assert reasons["max_turns"] == "Stopped after 6 turns without finishing"
    assert reasons["stopped"] == "Task stopped: Esc twice"
    assert reasons["unverified"].startswith("Task ended without verification: ")


def test_a_reason_never_carries_a_key_and_is_capped(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    text = ending_reason(RunResult("error", error=f"401 for {FAKE_KEY} " + "x" * 400))
    assert FAKE_KEY not in text and "[redacted]" in text and len(text) == 300


# ---------------------------------------------------------------- receipt


def test_a_done_run_has_a_receipt_with_its_lines_and_done_check():
    brain, _, _, _ = make(['click 10 10\ntype "my secret note"\n', 'done "typed the note"\n'], dry_run=False)
    brain.cfg.app_response_timeout_s = 0.01
    brain.cfg.early_done_threshold = None
    with_events(brain)
    result = asyncio.run(brain.run("save my note"))
    r = result.receipt
    assert result.reason == ending_reason(result)
    assert r["request"] == "save my note" and r["mode"] == "drive" and r["planner"]
    assert r["status"] == result.status and r["reason"] == result.reason
    lines = [e["line"] for e in r["lines"]]
    assert lines[0] == "click 10 10"
    assert any(line.startswith("type ") for line in lines)
    assert "my secret note" not in str(r)  # typed text is masked
    assert all(e["verdict"] in ("allow", "confirm", "deny", "none") for e in r["lines"])
    assert r["done_check"] is None or r["done_check"]["threshold"] == brain.cfg.done_threshold
    assert [e for e in brain.events if e["type"] == "receipt"][0]["status"] == result.status


def test_a_done_check_is_on_the_receipt():
    brain, _, _, _ = make(['done "nothing to do"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9}), dry_run=False)
    result = asyncio.run(brain.run("check"))
    assert result.status == "done"
    assert result.receipt["done_check"] == {"p": 0.9, "threshold": 0.5, "expected": "nothing to do"}


def test_denied_and_asked_lines_say_so_on_the_receipt():
    brain, _, _, _ = make(
        ["click 10 10\n", "press cmd+delete\n", 'done "ok"\n'],
        decider=FakeDecider({"risk": 4, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )
    answers = iter([True, False])

    async def confirm(cmd, verdict):
        return next(answers)

    brain.gate.confirm, brain.gate.live = confirm, True
    result = asyncio.run(brain.run("tidy up"))
    lines = result.receipt["lines"]
    denied = [e for e in lines if e["line"] == "press cmd+delete"][0]
    assert denied["verdict"] == "deny" and denied["result"].startswith("denied: ")
    assert denied["asked"] is True and denied["approved"] is False
    clicked = [e for e in lines if e["line"] == "click 10 10"][0]
    assert clicked["approved"] is True and clicked["result"] == "ok"
    assert result.receipt["confirmations"] == {"asked": 2, "approved": 1}
    assert result.status == "stopped"  # a declined confirmation stops the run


def test_a_line_a_takeover_skipped_is_on_the_receipt():
    brain, _, _, _ = make(
        ['type "the quarterly numbers"\n', 'done "typed"\n'],
        decider=FakeDecider({"risk": 4, "step_done": 0.9}, delay_s=0.2),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
    )

    async def go():
        task = asyncio.create_task(brain.run("write the numbers"))
        await asyncio.sleep(0.05)
        brain.interrupt("user input")
        return await task

    result = asyncio.run(go())
    skipped = [e for e in result.receipt["lines"] if e["result"] == "skipped: interrupted"]
    assert skipped and skipped[0]["line"].startswith("type ")
    assert "quarterly" not in str(result.receipt)
    assert all(t.extra.get("skipped") != "interrupted" for t in result.timings)  # still not timed


def test_a_failed_model_call_has_a_receipt(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", FAKE_KEY)
    brain, provider, _, _ = make(["click 10 10\n"])

    async def broken(*a, **k):
        raise RuntimeError(f"401 Unauthorized for {FAKE_KEY}")
        yield ""  # pragma: no cover

    provider.stream = broken
    result = asyncio.run(brain.run(f"use key {FAKE_KEY}"))
    assert result.status == "error"
    assert result.receipt["reason"].startswith("Task failed: RuntimeError: 401 Unauthorized")
    assert FAKE_KEY not in str(result.receipt)


def test_a_long_run_keeps_the_first_lines_and_counts_the_rest():
    timings = [ActionTiming(turn=1, index=i, command=f"click {i} {i}") for i in range(MAX_LINES + 5)]
    r = build_receipt(
        RunResult("max_turns", turns=1, timings=timings), request="r", mode="drive", planner="p", done_threshold=None
    )
    assert len(r["lines"]) == MAX_LINES and r["lines_left_out"] == 5
    assert "5 more lines" in receipt_text(r)


def test_the_terminal_receipt_reads_plainly():
    timings = [ActionTiming(turn=1, index=0, command="press return", extra={"verdict": "allow", "approved": True})]
    r = build_receipt(
        RunResult("done", summary="sent", turns=1, timings=timings, verified_p=0.91),
        request="send it",
        mode="background",
        planner="fake",
        done_threshold=0.5,
        evidence=["To: Anna Lee matches the task's Anna"],
    )
    text = receipt_text(r)
    assert text.splitlines()[0] == "receipt: done: Done: sent"
    assert "turn 1: press return -> ok (you approved)" in text
    assert "done check: p=0.91 (threshold 0.5)" in text
    assert "evidence: To: Anna Lee matches the task's Anna" in text


# ------------------------------------------------------- task.updated ending


def session_run(result):
    async def run():
        session = Session(Config())
        session.emit = AsyncMock()
        task = session.tasks.add("open my mail", activate=True)
        session.task_service.current = task.id

        async def fake_run(_):
            return result

        try:
            await session.plan(SimpleNamespace(run=fake_run, cfg=SimpleNamespace(guide=False), said=[]), task)
            updates = [c.kwargs for c in session.emit.await_args_list if c.args == ("task.updated",)]
            return updates[-1], session
        finally:
            await session.close()

    return asyncio.run(run())


def test_task_updated_carries_each_ending():
    for result, state in [
        (RunResult("done", summary="opened Mail"), "done"),
        (RunResult("asked", summary="Which Anna?"), "done"),
        (RunResult("timeout"), "stopped"),
        (RunResult("max_turns", turns=3), "stopped"),
        (RunResult("error", error="boom"), "stopped"),
    ]:
        update, _ = session_run(result)
        assert update["state"] == state
        assert update["ending"] == {"status": result.status, "reason": ending_reason(result)}


def test_an_unverified_task_keeps_its_claim_as_the_note_and_the_reason_as_the_ending():
    result = RunResult("unverified", summary="opened Mail", error="model said done but step_done p=0.20 < 0.5")
    update, _ = session_run(result)
    assert update["notes"] == ["opened Mail"]
    assert update["ending"]["status"] == "unverified"
    assert update["ending"]["reason"].startswith("Task ended without verification")


def test_a_running_or_reactivated_task_has_no_ending():
    from skydive.gateway.tasks import TaskService

    ts = TaskService()
    t = ts.begin("open my mail")
    assert "ending" not in ts.describe(t)
    ts.fail(t.id, "Task exceeded its time limit", status="timeout")
    ts.end(t.id)
    assert ts.describe(ts.store.get(t.id))["ending"] == {"status": "timeout", "reason": "Task exceeded its time limit"}
    t = ts.begin("", key=t.id)
    assert "ending" not in ts.describe(t)


def test_stop_and_dismiss_are_endings_too():
    from skydive.gateway.tasks import TaskService

    ts = TaskService()
    t = ts.begin("open my mail")
    ts.stop_current()
    assert ts.describe(ts.store.get(t.id))["ending"] == {"status": "stopped", "reason": "Stopped by you"}
    queued = ts.store.add("later")
    ts.close(queued.id, dismissed=True)
    assert ts.describe(ts.store.get(queued.id))["ending"]["reason"] == "Dismissed by you"


def test_a_client_with_the_receipts_capability_gets_each_receipt():
    """T10.2: the receipt follows the task's ending, only to clients that asked."""

    def run(capable):
        async def go():
            session = Session(Config())
            session.capabilities = {"receipts"} if capable else set()
            session.emit = AsyncMock()
            task = session.tasks.add("open my mail", activate=True)
            session.task_service.current = task.id
            result = RunResult("done", summary="opened Mail")
            result.receipt = {"status": "done", "lines": []}

            async def fake_run(_):
                return result

            try:
                await session.plan(SimpleNamespace(run=fake_run, cfg=SimpleNamespace(guide=False), said=[]), task)
                return [c.kwargs for c in session.emit.await_args_list if c.args == ("task.receipt",)], task.id
            finally:
                await session.close()

        return asyncio.run(go())

    sent, task_id = run(capable=True)
    assert sent == [{"task_id": task_id, "receipt": {"status": "done", "lines": []}}]
    assert run(capable=False)[0] == []


NT = "'1Password' is on the never-touch list: SkyDive never acts in it"


@pytest.mark.parametrize(
    ("line", "extra", "words"),
    [
        (
            'open "1Password"',
            {"verdict": "deny", "reason": f"open: {NT}"},
            f'the safety check blocked open "1Password" ({NT})',
        ),
        ("click 10 10", {"verdict": "deny", "reason": NT}, f"the safety check blocked click 10 10 ({NT})"),
        (
            "click 10 10",
            {"verdict": "deny", "reason": "the app policy for 'Mail' denies every input"},
            "the safety check blocked click 10 10 (the app policy for 'Mail' denies every input)",
        ),
        (
            "press #1",
            {"verdict": "deny", "reason": "wrong recipient: the chat shows Bob", "target_mismatch": True},
            "the safety check blocked press #1 (wrong recipient: the chat shows Bob)",
        ),
        (
            'open "Notes"',
            {"error": "off_target_app"},
            'open "Notes" did not run: this session only acts in its target app',
        ),
        (
            "click 10 10",
            {"error": "never_touch: that would reach an app the user marked never touch"},
            "click 10 10 did not run: that would reach an app you marked never touch",
        ),
        ("click 10 10", {"error": "denied: risk 0.9"}, "the safety check blocked click 10 10 (risk 0.9)"),
        ('type "hi"', {"error": "post_failed: CGEvent"}, 'type "[typed text]" did not run (post_failed: CGEvent)'),
        ("press #1", {"verdict": "deny", "reason": "risk 1.00 >= 0.6", "approved": False}, "you declined press #1"),
        (
            "press #1",
            {"verdict": "deny", "reason": "unsure", "not_meant": True},
            "you said press #1 was not the element you meant",
        ),
        ("click 10 10", {"verdict": "deny"}, "the safety check blocked click 10 10"),
    ],
)
def test_a_refusal_that_stops_the_task_says_why_in_plain_words(line, extra, words):
    """Never the generic "command failed or denied" (the ending a never-touch
    app, the app policy or a wrong recipient used to get)."""
    cmd = SimpleNamespace(as_written=line, verb=line.split()[0])
    assert stop_reason(cmd, extra) == words
    result = RunResult(status="stopped", summary=stop_reason(cmd, extra), turns=1, commands=1)
    assert ending_reason(result) == f"Task stopped: {words}"


def test_a_long_client_error_is_cut_in_the_stop_reason():
    cmd = SimpleNamespace(as_written="click 1 1", verb="click")
    assert len(stop_reason(cmd, {"error": "x" * 1000})) < 200
