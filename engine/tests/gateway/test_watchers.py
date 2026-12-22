"""Watchers: "tell me when ..." (T11.4, upstream #141)."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from skydive.gateway.session import Session
from skydive.gateway.watchers import MAX_WATCHES, watch_condition
from skydive.models.deciders.base import Answer
from skydive.system.config import Config
from skydive.system.types import Frame


@pytest.mark.parametrize(
    "text, condition",
    [
        ("tell me when the export finishes", "the export finishes"),
        ("Let me know once the build is green.", "the build is green"),
        ("please notify me if Anna replies", "Anna replies"),
        ("watch for the download to complete", "the download to complete"),
        ("tell me when the export finishes and then click Open", None),  # a watch never acts
        ("tell me a joke", None),
        ("open the export", None),
    ],
)
def test_what_counts_as_a_watch(text, condition):
    assert watch_condition(text) == condition


class Eyes:
    """A decider that sees the screen: no after `seen_at` frames, then yes."""

    name = "eyes"

    def __init__(self, seen_at=3):
        self.seen_at = seen_at
        self.calls = 0

    async def decide(self, questions, *, text="", images=(), state=None):
        self.calls += 1
        p = 0.95 if self.calls >= self.seen_at else 0.1
        return [Answer(q.name, q.kind, probability=p) for q in questions]


def session(decider, **cfg):
    s = Session(Config(watch_checks_per_minute=60, **cfg))
    s.capabilities = {"watchers"}
    s.emit = AsyncMock()
    s.watchers.decider = lambda: decider
    return s


def emitted(s, kind):
    return [c.kwargs for c in s.emit.await_args_list if c.args == (kind,)]


def push(s, n):
    """n changed frames, one at a time."""

    async def go():
        for _ in range(n):
            s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
            await asyncio.sleep(1.05)  # one check a second at 60 a minute

    return go()


def test_it_tells_once_when_the_condition_shows_and_never_acts():
    eyes = Eyes(seen_at=2)
    s = session(eyes)
    s.start_instant = lambda *a, **k: pytest.fail("a watch never acts")

    async def go():
        try:
            view = await s.start("tell me when the export finishes", user=True)
            assert view["state"] == "watching"
            assert not s.turn_busy()  # a watch does not hold the turn
            await push(s, 3)
        finally:
            await s.close()

    asyncio.run(go())
    updates = emitted(s, "watch.updated")
    assert [u["state"] for u in updates] == ["watching", "seen"]
    assert emitted(s, "say") == [{"text": "It happened: the export finishes"}]
    assert eyes.calls == 2  # it stopped asking once seen


def test_an_unchanged_screen_is_not_asked_about_again():
    eyes = Eyes(seen_at=99)
    s = session(eyes)

    async def go():
        try:
            s.ring.push(Frame(b"\xff\xd8jpeg", 640, 400, s.clock.now()))
            await s.start("tell me when the export finishes", user=True)
            await asyncio.sleep(2.5)  # no new frame: one check only
        finally:
            await s.close()

    asyncio.run(go())
    assert eyes.calls == 1


def test_watches_expire_and_can_be_cancelled():
    s = session(Eyes(seen_at=99), watch_minutes=0.0005)  # 30 ms

    async def go():
        try:
            await s.start("tell me when the export finishes", user=True)
            await asyncio.sleep(1.2)
            second = await s.start("tell me when Anna replies", user=True)
            await s._on_watch_cancel({"watch_id": second["watch_id"]}, "watch.cancel")
        finally:
            await s.close()

    asyncio.run(go())
    states = [u["state"] for u in emitted(s, "watch.updated")]
    assert "expired" in states and "cancelled" in states


def test_at_most_three_and_only_with_a_model_that_sees_the_screen():
    s = session(Eyes())

    async def go():
        try:
            for i in range(MAX_WATCHES):
                await s.start(f"tell me when thing {i} happens", user=True)
            with pytest.raises(ValueError, match="already running"):
                await s.start("tell me when one more happens", user=True)
        finally:
            await s.close()

    asyncio.run(go())

    blind = Session(Config())
    blind.watchers.decider = lambda: None  # what an offline or text-only checker gives

    async def refused():
        try:
            with pytest.raises(ValueError, match="can see the screen"):
                await blind.start("tell me when the export finishes", user=True)
        finally:
            await blind.close()

    asyncio.run(refused())


def test_the_offline_checker_cannot_watch():
    s = Session(Config(decider="local"))
    assert s.watchers.decider() is None
