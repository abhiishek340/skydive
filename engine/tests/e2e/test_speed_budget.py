"""Speed and staying power over the real wire, as regression benchmarks.

The brain is the real Hub on a loopback port, the planner is scripted (no
model, no network) and the client is the protocol client (every frame checked
against the spec). Measured on an M-series Mac, December 2026, the brain's own
share of each step is a few milliseconds:

  typed request -> first command (dry run)        ~3 ms median
  acknowledgement -> next turn's command          ~2 ms (dry run), ~12 ms (Background, the screen changed)
  the same, Background, the screen never changes  ~305 ms (confirmed via accessibility), ~2 ms (a lone
                                                  modifier), 1.5 s (posted events: the full wait)
  the gate with the offline decider               ~0.2 ms per line
  500 tasks in one session                        ~40 KiB of Python memory growth after the first 100

The limits below are many times those numbers, so a slow CI runner never
fails them; they catch a step that starts waiting for a timeout (such as the
1.5 s app-response wait) or a session that keeps something per task forever.
"""

from __future__ import annotations

import asyncio
import gc
import statistics
import time
import tracemalloc

import pytest
from brain_host import as_brain_host
from protocol_client import brain, session

from skydive.control.grammar import parse_line
from skydive.gateway.tasks import TaskService
from skydive.models.deciders.local import LocalDecider
from skydive.policy.gate import SafetyGate
from skydive.storage.tasks import HISTORY_KEEP, HISTORY_TRIM
from skydive.system.config import Config

THREE_TURNS = 'click 640 400\n---\nclick 600 300\n---\ndone "ok"\n'
COLORS = ["white", "black", "red", "blue", "green", "yellow"]


@pytest.fixture
def script(tmp_path, monkeypatch):
    def write(text: str) -> None:
        path = tmp_path / "script.txt"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setenv("SKYDIVE_FAKE_SCRIPT_FILE", str(path))

    return write


def config(tmp_path, **kw) -> Config:
    return Config(
        **{"provider": "fake:scripted", "decider": "local", "stt": "fake:search", "data_dir": str(tmp_path), **kw}
    )


async def run_task(c, title: str, *, change: bool = False) -> tuple[float, list[float]]:
    """Send `title` and read until it ends. Returns (ms from the text to the
    first command, [ms from each acknowledgement to the next command]).
    `change`: after each acknowledgement the client sends a frame that differs
    from the last, as a screen that reacted to the input."""
    t0 = time.perf_counter()
    await c.send("input.text.append", text=title)
    first, gaps, acked = None, [], None
    while True:
        ev = await c.next()
        now = time.perf_counter()
        if ev["type"] == "computer.commands":  # c.next acknowledged it already
            if first is None:
                first = (now - t0) * 1000
            elif acked is not None:
                gaps.append((now - acked) * 1000)
            acked = time.perf_counter()
            if change:
                await c.frame(COLORS[c.seq % len(COLORS)])
        elif (
            ev["type"] == "task.updated" and ev["data"]["title"] == title and ev["data"]["state"] in ("done", "stopped")
        ):
            break
    await c.until("computer.label.updated", label="Listening")
    assert first is not None, "the task sent no command"
    return first, gaps


def test_dry_run_turns_start_within_milliseconds_of_the_request_and_the_ack(tmp_path, script):
    """A typed request reaches its first command, and each acknowledgement
    the next turn's command, in a few ms of the brain's time (~3 and ~2 ms)."""
    script(THREE_TURNS)

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(url, token) as c:
                return [await run_task(c, f"do thing {i}") for i in range(8)]

    runs = asyncio.run(run())
    firsts = [f for f, _ in runs]
    gaps = [g for _, gs in runs for g in gs]
    assert len(gaps) == 16, gaps
    assert statistics.median(firsts) < 150, firsts
    assert statistics.median(gaps) < 150, gaps


def test_a_screen_that_reacts_starts_the_next_turn_at_once(tmp_path, script):
    """Background: the brain waits for the screen to react to a click before
    the next turn (app_response_timeout_s, 1.5 s, when it never does). A frame
    that changed right after the acknowledgement ends that wait: the next
    command follows in ~12 ms, far under the timeout."""
    script(THREE_TURNS)

    async def run():
        async with brain(config(tmp_path)) as (hub, url, token):
            async with session(url, token, mode="background", approve=True, create={"target_app": "FixtureApp"}) as c:
                return hub.cfg.app_response_timeout_s, [
                    await run_task(c, f"do thing {i}", change=True) for i in range(5)
                ]

    timeout_s, runs = asyncio.run(run())
    gaps = [g for _, gs in runs for g in gs]
    assert len(gaps) == 10, gaps
    assert statistics.median(gaps) < min(400, timeout_s * 1000 / 3), gaps


def test_a_recent_picture_costs_a_client_that_takes_one_on_request_no_wait(tmp_path, script):
    """A client with `frame.request` whose pictures are recent (a screen
    that streams) is never asked for one: model turns, and an instant
    command (the direct path MCP act, Live act and Insert share), start as
    fast as for a client without it."""
    script(THREE_TURNS)

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(url, token, capabilities=["frame.request"], captures=True) as c:
                runs = [await run_task(c, f"do thing {i}") for i in range(4)]
                instant = [(await run_task(c, "scroll down"))[0] for _ in range(4)]
                return runs, instant, c.seen("media.frame.request")

    runs, instant, asked = asyncio.run(run())
    gaps = [g for _, gs in runs for g in gs]
    assert not asked, asked
    assert len(gaps) == 8, gaps
    assert statistics.median(f for f, _ in runs) < 150, runs
    assert statistics.median(gaps) < 150, gaps
    assert statistics.median(instant) < 150, instant


def background_gaps(tmp_path, tasks: int, **opts) -> tuple[float, list[float]]:
    """Background, the screen never changes: (app_response_timeout_s, ms
    from each acknowledgement to the next turn's command)."""

    async def run():
        async with brain(config(tmp_path)) as (hub, url, token):
            async with session(
                url, token, mode="background", approve=True, create={"target_app": "FixtureApp"}, **opts
            ) as c:
                return hub.cfg.app_response_timeout_s, [await run_task(c, f"do thing {i}") for i in range(tasks)]

    timeout_s, runs = asyncio.run(run())
    return timeout_s, [g for _, gs in runs for g in gs]


def test_a_click_confirmed_by_accessibility_starts_the_next_turn_without_the_full_wait(tmp_path, script):
    """Background: the client pressed the button through accessibility
    (observed via ax-press) and the screen shows no change. The app took the
    press, so the screen gets ax_response_timeout_s (0.3 s) to show it, not
    the 1.5 s app-response wait: ~305 ms a step, where it was ~1.5 s."""
    script(THREE_TURNS)
    timeout_s, gaps = background_gaps(tmp_path, 3, observed={"via": "ax-press", "role": "AXButton"})
    assert len(gaps) == 6, gaps
    assert statistics.median(gaps) < timeout_s * 1000 / 2, gaps


def test_a_lone_modifier_starts_the_next_turn_at_once(tmp_path, script):
    """A press of modifiers alone cannot change the screen: no wait at all
    (~2 ms), where each step paid the 1.5 s app-response wait."""
    script('press shift\n---\npress cmd+shift\n---\ndone "ok"\n')
    timeout_s, gaps = background_gaps(tmp_path, 3, observed={"via": "pid-events"})
    assert len(gaps) == 6, gaps
    assert statistics.median(gaps) < min(150, timeout_s * 1000 / 5), gaps


def test_an_unconfirmed_click_with_no_visible_change_still_waits_once(tmp_path, script):
    """Posted events (via pid-events) and no change on screen: the screen is
    the only sign the click landed, so the brain still waits the full
    app-response timeout after each click, but not again before the done
    check (it used to: 4.5 s for this task, now 3 s)."""
    script(THREE_TURNS)
    t0 = time.perf_counter()
    timeout_s, gaps = background_gaps(tmp_path, 1, observed={"via": "pid-events"})
    took = time.perf_counter() - t0
    # 90%: Windows' clock ticks every ~16 ms (CI measured 1497.9 ms for 1.5 s); the short wait is 0.3 s.
    assert len(gaps) == 2 and min(gaps) >= 0.9 * timeout_s * 1000, gaps
    assert took < 3 * timeout_s, took


def test_the_gate_decides_in_well_under_a_frame_with_the_offline_decider(monkeypatch):
    """The gate with the offline decider (no key configured) takes ~0.2 ms a
    line: never the reason a step feels slow."""
    as_brain_host(monkeypatch, "macos")
    gate = SafetyGate(LocalDecider(), platform="macos", confirmations=False)
    lines = [
        "click 640 400",
        'type "hello world"',
        "press cmd+t",
        "scroll 640 400 0 -3",
        "press enter",
        'open "Safari"',
    ]

    async def run():
        out = []
        for line in lines:
            cmd = parse_line(line, width=1280, height=800)
            for _ in range(30):
                t0 = time.perf_counter()
                await gate.assess(cmd, None, "Task: search for flights to Lisbon")
                out.append((time.perf_counter() - t0) * 1000)
        return out

    ms = asyncio.run(run())
    assert statistics.median(ms) < 20, statistics.median(ms)


def test_a_long_session_keeps_no_python_memory_per_task(tmp_path, script):
    """150 tasks in one session. Past the first 100 (the task list's keep of
    50 finished tasks is full, the caches are warm), what the brain holds stays flat:
    ~100 bytes a task when measured (~40 KiB over 450 tasks), where a frame
    or a run's timings kept per task would be kilobytes."""
    script('click 640 400\ntype "hello there"\n---\ndone "ok"\n')

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(url, token) as c:
                held = []
                for i in range(150):
                    await run_task(c, f"task number {i}")
                    c.events.clear()  # the client's own log, not the brain's
                    c.acked.clear()
                    if i == 49:
                        tracemalloc.start()
                    if i in (99, 149):
                        gc.collect()
                        held.append(tracemalloc.get_traced_memory()[0])
                tracemalloc.stop()
                return held[1] - held[0]

    grown = asyncio.run(run())
    print(f"\nlong session: {grown} bytes more held after 50 more tasks")
    assert grown < 250_000, f"{grown} bytes more held after 50 more tasks"


def test_the_task_store_history_log_is_bounded():
    """The store logs a line for every task added, activated, done or
    forgotten, and nothing reads it back: a session that runs for days keeps
    only the newest HISTORY_KEEP lines instead of all of them."""

    async def run(service: TaskService) -> None:
        class Sink:
            async def emit(self, kind: str, **data: object) -> None:
                pass

        for i in range(HISTORY_KEEP):  # three or four lines each
            t = service.begin(f"task {i}", user=True)
            service.ended(t.id, "done", "ok")
            service.end(t.id)
            await service.publish(Sink())

    service = TaskService()
    asyncio.run(run(service))
    db = service.store.db
    rows = db.execute("SELECT COUNT(*) FROM history").fetchone()[0]
    newest = db.execute("SELECT MAX(id) FROM history").fetchone()[0]
    assert newest > 2 * HISTORY_KEEP, newest  # it was trimmed
    assert rows <= HISTORY_KEEP + HISTORY_TRIM, rows
    oldest = db.execute("SELECT MIN(id) FROM history").fetchone()[0]
    assert oldest > newest - HISTORY_KEEP - HISTORY_TRIM, (oldest, newest)  # the newest lines are the ones kept
    # The tasks and their notes were already bounded (KEEP_FINISHED).
    assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] <= service.keep_finished + 1
