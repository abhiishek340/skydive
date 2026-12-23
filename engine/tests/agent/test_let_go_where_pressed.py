"""Review findings 5 and 6 on #73: the mouse button is let go where
it went down, not over whatever a drag ended on.

5. MCP act, Live act and Insert (`raw`) never let go of a held button, and
   the caller then went back to Listening.
6. After a 3 s stall on the move back, the server sent the move but not the
   release. The clients' own stops (Esc twice, takeover, closing) are tested
   in Swift (ClientTests) and Rust (session_fake.rs).

The fake planner and a fake decider scoring every action low; no real model.
"""

import asyncio
import json

from test_elements import client, payload
from test_gate_round3 import DELETE, LOW, REPORT
from test_server import send

from skydive.models.providers.fake import FakeProvider

DRAG = ["move 10 72", "hold mouse", "move 70 74"]  # from Report 01 onto Delete selected


def fast_let_go(monkeypatch):
    monkeypatch.setattr("skydive.agent.dispatcher.LET_GO_TIMEOUT_S", 0.3)


async def _recv(ws, wait):
    try:
        return json.loads(await asyncio.wait_for(ws.recv(), wait))
    except TimeoutError:
        return None


async def _drive(ws, ran, until, ack):
    """Answer the client's side: run (record) each command, acknowledge it
    unless `ack(line, ran)` says no, until `until()`, then drain."""
    async with asyncio.timeout(10):
        while not until():
            event = await _recv(ws, 0.1)
            if event and event["type"] == "computer.commands":
                for c in event["data"]["cmds"]:
                    ran.append(c["line"])
                    if ack(c["line"], ran):
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
        while event := await _recv(ws, 0.3):
            if event["type"] == "computer.commands":
                ran.extend(c["line"] for c in event["data"]["cmds"])


async def act(monkeypatch, lines, ack=lambda line, ran: True):
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 1.0}))
    ran = []
    async with client(decider="fake") as (ws, s):
        await send(ws, "ax.elements", **payload(REPORT, DELETE))
        await asyncio.sleep(0.05)
        work = asyncio.create_task(s.call("act", lines=lines))
        await _drive(ws, ran, work.done, ack)
        await work
    return ran


def not_the_move_back(line, ran):
    return not (line == "move 10 72" and ran.count(line) == 2)


# ------------------------------------------------ 5: a direct batch lets go
def test_an_act_batch_that_holds_the_mouse_lets_go_where_it_went_down(monkeypatch):
    ran = asyncio.run(act(monkeypatch, DRAG))
    assert ran == DRAG + ["move 10 72", "release mouse"], ran


def test_an_act_batch_that_releases_itself_sends_nothing_more(monkeypatch):
    lines = DRAG[:2] + ["move 20 72", "release mouse"]
    assert asyncio.run(act(monkeypatch, lines)) == lines


# ------------------------------------------------ 6: a stalled move back still gets its release
def test_a_stalled_move_back_is_followed_by_the_release(monkeypatch):
    fast_let_go(monkeypatch)
    ran = asyncio.run(act(monkeypatch, DRAG, ack=not_the_move_back))
    # The client runs lines in order: the button goes up after the move back.
    assert ran == DRAG + ["move 10 72", "release mouse"], ran


def test_a_stopped_task_with_a_stalled_move_back_still_sends_the_release(monkeypatch):
    fast_let_go(monkeypatch)
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 0.0}))
    planner = FakeProvider(script=["\n".join(DRAG) + "\nwait 5000\n"])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def go():
        ran = []
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(REPORT, DELETE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="Tidy up.")
            stopping = []

            def ack(line, ran):
                if line == "move 70 74" and not stopping:
                    stopping.append(asyncio.create_task(s.stop()))  # Stop while the button is down
                return not_the_move_back(line, ran)

            await _drive(ws, ran, lambda: bool(stopping) and stopping[0].done(), ack)
        return ran

    ran = asyncio.run(go())
    assert ran[:3] == DRAG
    assert ran[3:] == ["move 10 72", "release mouse"], ran


# ------------------------------------------------ a stop cuts a running wait short
def test_a_stop_during_a_wait_cancels_it_so_the_release_runs_at_once(monkeypatch):
    """Stop while the client runs a long `wait` with the button down: the
    client ran the brain's move back and release only after the wait, so the
    brain gave up after LET_GO_TIMEOUT_S (3 s) and the button stayed down
    until then. Now the brain cancels the wait (computer.commands.cancel)
    before it moves back, and a client that honours it runs the release at
    once. Here the client acknowledges the wait only when it is cancelled."""
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 0.0}))
    planner = FakeProvider(script=["\n".join(DRAG) + "\nwait 5000\n"])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def go():
        seen, stopping, took = [], [], []
        loop = asyncio.get_running_loop()
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(REPORT, DELETE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="Tidy up.")
            waiting = None
            async with asyncio.timeout(10):
                while not (stopping and stopping[0].done()):
                    event = await _recv(ws, 0.1)
                    if not event:
                        continue
                    if event["type"] == "computer.commands.cancel":
                        seen.append(("cancel", event["data"]["cmd_ids"]))
                        if waiting and waiting["cmd_id"] in event["data"]["cmd_ids"]:
                            r = dict(cmd_id=waiting["cmd_id"], at=1, ok=False, error="bad_command: cancelled")
                            await send(ws, "computer.command.results", results=[r])
                            waiting = None
                    elif event["type"] == "computer.commands":
                        for c in event["data"]["cmds"]:
                            seen.append(c["line"])
                            if waiting is not None:
                                continue  # queued behind the wait, as on a real client
                            if c["line"].startswith("wait"):
                                waiting = c
                                took.append(loop.time())
                                stopping.append(asyncio.create_task(s.stop()))
                                stopping[0].add_done_callback(lambda _t: took.append(loop.time()))
                                continue
                            r = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                            await send(ws, "computer.command.results", results=[r])
        return seen, took[1] - took[0]

    seen, took = asyncio.run(go())
    wait_id = seen.index("wait 5000")
    assert seen[: wait_id + 1] == DRAG + ["wait 5000"], seen
    cancel, *rest = seen[wait_id + 1 :]
    assert cancel[0] == "cancel" and len(cancel[1]) == 1, seen
    assert rest == ["move 10 72", "release mouse"], seen  # where the button went down
    assert took < 1.0, took  # not the 3 s let-go timeout


def test_a_stop_cancels_only_a_wait(monkeypatch):
    """A line that posts input is never cut short: no cancel for the drag's
    `move` when the stop comes while it runs."""
    fast_let_go(monkeypatch)
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": LOW, "step_done": 0.0}))
    planner = FakeProvider(script=["\n".join(DRAG) + "\nwait 5000\n"])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)

    async def go():
        kinds = []
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(REPORT, DELETE))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="Tidy up.")
            stopping = []
            async with asyncio.timeout(10):
                while not (stopping and stopping[0].done()):
                    event = await _recv(ws, 0.1)
                    if not event:
                        continue
                    kinds.append(event["type"])
                    if event["type"] != "computer.commands":
                        continue
                    for c in event["data"]["cmds"]:
                        if c["line"] == "move 70 74" and not stopping:
                            stopping.append(asyncio.create_task(s.stop()))  # not acknowledged
                            continue
                        r = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                        await send(ws, "computer.command.results", results=[r])
        return kinds

    assert "computer.commands.cancel" not in asyncio.run(go())
