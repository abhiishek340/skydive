"""A click that waited is not lost to a page that never stops moving.

The owner's task "find white socks on Amazon and add to cart" (Background,
Google Chrome) used all six turns on one line: the model planned
`click 600 226` on the search bar, the gate asked, the user said yes after
1.5-3 s, and the macOS client refused it as `stale_target` (its frame was
older than 1.5 s and the page had changed near the point since: Amazon's
carousel never stops). The rest of the batch was skipped, the model planned
the same click, and so on. The repeat detector never tripped: the screen
moved every turn.

Now a pixel line whose target looks the same in the newest frame goes out
once with that frame (before it is sent when the client would refuse it,
and after a `stale_target`); a line whose target changed does not, and the
model hears where; the gate judges a rebased line again; and the same line
failing the same way stops the run on the third turn.

No TCP, model or OS input: real WebSocket frames, a scripted planner and a
fake client that answers as the macOS app does.
"""

from __future__ import annotations

import asyncio
import json
from io import BytesIO

from brain_host import as_brain_host
from PIL import Image, ImageDraw
from test_server import ack, client, send, until

from skydive.gateway.session import HEADER
from skydive.models.deciders.fake import FakeDecider
from skydive.models.providers.fake import FakeProvider

W, H = 640, 400
SEARCH = (200, 35)  # the search bar's centre, where every turn clicks
CLICK = f"click {SEARCH[0]} {SEARCH[1]}"
BATCH = [CLICK, 'type "white socks"', "press return"]
# Everything below the header may change: the client's changed rectangle says so.
BELOW_HEADER = [0, 60, W, H - 60]


def page(carousel: str = "red", search: str = "lightgray", dropdown: bool = False) -> bytes:
    """A shop page: a search bar at the top, a carousel far below it that
    changes colour on its own, and (`dropdown`) a list opened under the bar."""
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((40, 20, 420, 50), fill=search, outline="black")
    d.rectangle((60, 250, 600, 380), fill=carousel)
    if dropdown:
        d.rectangle((40, 50, 420, 160), fill="navy")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=70)
    return buf.getvalue()


async def show(ws, s, seq: int, picture: bytes, changed=BELOW_HEADER, lag: float | None = None) -> None:
    """The client sends frame `seq` and its metadata, as the macOS app does;
    with `lag`, it says its pixels were captured that many seconds before."""
    ts = 10.0 + seq / 100
    await ws.send(HEADER.pack(1, ts, seq) + picture)
    extra = {} if lag is None else {"captured": ts - lag}
    await send(ws, "media.frame.meta", seq=seq, display=7, changed_rect=changed, **extra)
    async with asyncio.timeout(3):
        while (f := s.ring.newest()) is None or f.seq != seq or "changed_rect" not in f.meta:
            await asyncio.sleep(0.01)


def age(s, seq: int, by: float = 2.0) -> None:
    """Frame `seq` was captured `by` seconds earlier: older than the client's 1.5 s."""
    next(f for f in s.ring.latest(64) if f.seq == seq).t -= by


async def refuse(ws, c, error="stale_target") -> None:
    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=False, error=error)])


class Planner(FakeProvider):
    """Writes turns[i] on its i-th turn (the last one again after that) and
    keeps what each turn was told."""

    def __init__(self, turns):
        super().__init__()
        self.turns, self.seen = turns, []

    async def stream(self, messages, *a, **kw):
        self.seen.append(messages[-1].content)
        for line in self.turns[min(len(self.seen), len(self.turns)) - 1]:
            yield line + "\n"


class Risk(FakeDecider):
    """A decider that sees the screen. `click_risk` gives the risk score of
    each click it is asked about, in order (the last one again after that);
    every other line scores 0. Every action is part of the task."""

    def __init__(self, click_risk=(0,)):
        super().__init__()
        self.click_risk = list(click_risk)
        self.clicks = 0

    async def decide(self, questions, *, text="", images=(), state=None):
        answers = await super().decide(questions, text=text, images=images, state=state)
        risky = text.startswith(f"Proposed action: {CLICK}")
        if risky:
            score = self.click_risk[min(self.clicks, len(self.click_risk) - 1)]
            self.clicks += 1
        for a in answers:
            if a.name == "aligned":
                a.probability = 1.0
            elif a.kind == "predicate":
                # Not done before the planner says so; its done claim checks out.
                a.probability = 0.0 if "everything the task asks for is complete" in text else 1.0
            elif a.kind != "choice":
                a.score = float(score if risky else 0)
        return answers


def setup(monkeypatch, turns, decider=None):
    as_brain_host(monkeypatch, "macos")
    planner = Planner(turns)
    decider = decider or Risk()
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda *_: decider)
    # A stand-in planner: no real key, but a task's start checks that one is set.
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    return planner, decider


async def start(ws, s, text="find white socks on Amazon and add to cart"):
    s.cfg.provider = "openrouter:test/planner"
    s.cfg.coordinate_space = "pixels"
    await show(ws, s, 18, page("red"))
    await send(ws, "input.text.append", text=text)


async def finish_batch(ws, lines=BATCH[1:]):
    """The rest of the batch runs: typing with a space and Return into a
    field the brain cannot name ask first (the user says yes)."""
    for line in lines:
        while True:
            kind, data = await wait_any(ws, ("computer.commands", "confirm.request"))
            if kind == "confirm.request":
                await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
                continue
            c = data["cmds"][0]
            assert c["line"] == line
            await ack(ws, c)
            break


def test_a_refused_click_whose_target_did_not_change_goes_out_again_on_the_newest_frame(monkeypatch):
    planner, decider = setup(monkeypatch, [BATCH, ['done "added"']])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == CLICK and first["frame_seq"] == 18
            # The carousel moved meanwhile: the client refuses the click.
            await show(ws, s, 19, page("blue"))
            await refuse(ws, first)
            again = (await until(ws, "computer.commands"))["cmds"][0]
            assert again["line"] == CLICK and again["frame_seq"] == 19 and again["cmd_id"] == first["cmd_id"]
            await ack(ws, again)
            await finish_batch(ws)  # the rest of the batch was not skipped
            done = (await until(ws, "computer.commands"))["cmds"][0]
            assert done["line"] == 'done "added"'
            await ack(ws, done)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert len(planner.seen) == 2
    assert "changed around" not in planner.seen[1] and "stale_target" not in planner.seen[1]
    assert decider.clicks == 2  # the gate judged the click again on the newer frame


def test_a_refused_click_whose_target_changed_is_not_sent_and_the_model_looks_again(monkeypatch):
    planner, _ = setup(monkeypatch, [BATCH, ['done "searched"']])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            # A suggestion list opened under the search bar.
            await show(ws, s, 19, page("blue", dropdown=True), changed=[0, 0, W, H])
            await refuse(ws, first)
            # No resend: the next line is the next turn's, planned on the new picture.
            nxt = (await until(ws, "computer.commands"))["cmds"][0]
            assert nxt["line"] == 'done "searched"' and nxt["frame_seq"] == 19
            await ack(ws, nxt)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    told = planner.seen[1]
    assert f"{CLICK} did not run: the screen changed around (200,35) before the click; look again." in told


def test_a_click_that_waited_for_a_yes_goes_out_on_the_newest_frame_without_a_refusal(monkeypatch):
    """The owner's case: the gate asks, the user says yes after 2 s, and the
    carousel moved meanwhile. The click goes out with the newest frame the
    first time, and the same judgement there keeps the yes: one question."""
    planner, decider = setup(monkeypatch, [BATCH, ['done "added"']], Risk(click_risk=(4,)))
    asked = []

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            q = await until(ws, "confirm.request")
            asked.append(q["summary"])
            await show(ws, s, 19, page("green"))
            age(s, 18)
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == CLICK and c["frame_seq"] == 19
            await ack(ws, c)
            await finish_batch(ws)
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert len(asked) == 1 and asked[0].startswith(CLICK)
    assert decider.clicks == 2


def test_a_click_that_waited_on_a_still_screen_goes_out_as_planned(monkeypatch):
    """Heartbeats only (nothing changed): the client would not refuse it,
    so it goes out on its own frame, with no second check."""
    _, decider = setup(monkeypatch, [BATCH, ['done "added"']], Risk(click_risk=(4,)))

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            q = await until(ws, "confirm.request")
            await show(ws, s, 19, page("red"), changed=[])
            age(s, 18)
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == CLICK and c["frame_seq"] == 18
            await ack(ws, c)
            await finish_batch(ws)
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert decider.clicks == 1


def test_a_click_that_waited_is_not_sent_when_its_target_changed(monkeypatch):
    planner, _ = setup(monkeypatch, [BATCH, ['done "searched"']], Risk(click_risk=(4,)))

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            q = await until(ws, "confirm.request")
            await show(ws, s, 19, page("green", search="yellow"), changed=[0, 0, W, H])
            age(s, 18)
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=True)
            nxt = (await until(ws, "computer.commands"))["cmds"][0]
            assert nxt["line"] == 'done "searched"' and nxt["frame_seq"] == 19
            await ack(ws, nxt)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert "the screen changed around (200,35) before the click; look again" in planner.seen[1]


def test_a_rebased_click_the_gate_judges_differently_asks_again(monkeypatch):
    """Allowed on the planned frame, risky on the newer one: it asks before
    it goes out again, and a no keeps it from going out at all."""
    for approve in (True, False):
        setup(monkeypatch, [BATCH, ['done "added"']], Risk(click_risk=(0, 4)))

        async def run(approve=approve):
            async with client("background", platform="macos") as (ws, s):
                await start(ws, s)
                first = (await until(ws, "computer.commands"))["cmds"][0]
                await show(ws, s, 19, page("blue"))
                await refuse(ws, first)
                q = await until(ws, "confirm.request")
                assert q["cmd_id"] == first["cmd_id"] and q["summary"].startswith(CLICK)
                await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=approve)
                if not approve:
                    ended = await until(ws, "task.updated", state="stopped")
                    return ended
                again = (await until(ws, "computer.commands"))["cmds"][0]
                assert again["line"] == CLICK and again["frame_seq"] == 19
                await ack(ws, again)
                await finish_batch(ws)
                await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
                return await until(ws, "task.updated", state="done")

        ended = asyncio.run(run())
        if not approve:
            assert "declined" in str(ended).lower()


def test_after_a_stale_target_the_next_turn_plans_on_a_fresh_picture(monkeypatch):
    """B-M11 applies here too: the newest frame after the refusal repeats a
    picture taken 5 s before (a heartbeat), so before the model plans again
    the brain asks the client for a new one and plans on that."""
    planner, _ = setup(monkeypatch, [BATCH, ['done "searched"']])
    requests = []

    async def run():
        async with client("background", platform="macos", capabilities=["frame.request"]) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.coordinate_space = "pixels"
            await show(ws, s, 18, page("red"), lag=0.0)
            await send(ws, "input.text.append", text="find white socks on Amazon and add to cart")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            await show(ws, s, 19, page("blue", dropdown=True), changed=[0, 0, W, H], lag=5.0)
            await refuse(ws, first)
            requests.append(await until(ws, "media.frame.request"))
            await show(ws, s, 20, page("blue", dropdown=True), changed=[0, 0, W, H], lag=0.0)
            # The brain compares pictures and plans again first: a slow runner
            # (CI's Windows) took longer than until's 3 s.
            async with asyncio.timeout(10):
                while True:
                    event = json.loads(await ws.recv())
                    if event["type"] == "computer.commands":
                        nxt = event["data"]["cmds"][0]
                        break
            assert nxt["line"] == 'done "searched"' and nxt["frame_seq"] == 20
            await ack(ws, nxt)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert requests and "changed around (200,35)" in planner.seen[1]


def test_a_click_is_never_rebased_across_a_frame_size_change(monkeypatch):
    planner, _ = setup(monkeypatch, [BATCH, ['done "x"']])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            buf = BytesIO()
            Image.new("RGB", (W // 2, H // 2), "white").save(buf, "JPEG")
            await show(ws, s, 19, buf.getvalue())
            await refuse(ws, first)
            nxt = (await until(ws, "computer.commands"))["cmds"][0]
            assert nxt["line"] == 'done "x"'
            await ack(ws, nxt)
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
    assert "changed around (200,35)" in planner.seen[1]


def test_the_same_click_failing_the_same_way_stops_on_the_third_turn(monkeypatch):
    """The loop itself: every turn plans the same click and the client
    refuses it because the screen around it really changed. Two tries, a
    plain warning with another way to reach the control, then the third copy
    is skipped and the run ends stuck, in plain words, long before 15 turns."""
    planner, _ = setup(monkeypatch, [BATCH])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            sent = 0
            colours = iter(["yellow", "orange", "pink", "cyan"])
            while True:
                event = await wait_any(ws, ("computer.commands", "error"))
                if event[0] == "error":
                    return event[1], sent
                c = event[1]["cmds"][0]
                assert c["line"] == CLICK
                sent += 1
                await show(ws, s, 18 + sent, page("blue", search=next(colours)), changed=[0, 0, W, H])
                await refuse(ws, c)

    error, sent = asyncio.run(run())
    assert sent == 2 and len(planner.seen) == 3
    assert error["code"] == "stuck"
    assert error["message"] == f"The same step kept failing: {CLICK} (the screen changed first)"
    warning = planner.seen[2]
    assert f"{CLICK} failed the same way twice (the screen changed first)" in warning
    assert "#N" in warning and "keyboard" in warning


async def wait_any(ws, kinds):
    import json

    async with asyncio.timeout(5):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] in kinds:
                return event["type"], event["data"]


def test_a_refused_scroll_goes_out_on_the_newest_frame_even_where_the_page_changed(monkeypatch):
    # Seen live on Wikipedia: `scroll 640 600 0 600` failed as stale_target on
    # a page still changing, and the planner gave up on scrolling. A scroll
    # moves an area, not one control: it goes out again on the newest frame.
    planner, _ = setup(monkeypatch, [["scroll 200 35 0 600"], ['done "scrolled"']])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"] == "scroll 200 35 0 600"
            await show(ws, s, 19, page("blue", dropdown=True), changed=[0, 0, W, H])
            await refuse(ws, first)
            again = (await until(ws, "computer.commands"))["cmds"][0]
            assert again["line"] == "scroll 200 35 0 600" and again["frame_seq"] == 19
            await ack(ws, again)
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())


def test_an_inspect_the_client_could_not_outline_does_not_cut_the_turn(monkeypatch):
    # Seen live: `inspect 230 140 820 690` came back stale_target on a page
    # still changing, and the rest of the turn was skipped. The zoom was cut
    # in the brain already: the turn goes on.
    planner, _ = setup(monkeypatch, [["inspect 10 10 100 100", CLICK], ['done "ok"']])

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await start(ws, s)
            first = (await until(ws, "computer.commands"))["cmds"][0]
            assert first["line"].startswith("inspect")
            await refuse(ws, first)
            nxt = (await until(ws, "computer.commands"))["cmds"][0]
            assert nxt["line"] == CLICK  # same turn: not interrupted
            await ack(ws, nxt)
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", state="done")

    asyncio.run(run())
