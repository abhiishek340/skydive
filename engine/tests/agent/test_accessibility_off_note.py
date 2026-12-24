"""A Mac client without Accessibility declares no `ax.elements`: it can read no
button, field or focus, so the brain plans on pixels and asks before every
Return. Each planned task then says why, once, in its notes (the app shows
them), so a lost permission is never silent. Windows and Linux clients read
elements another way, and never get the sentence."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from brain_host import as_brain_host

from skydive.gateway.session import ACCESSIBILITY_OFF_NOTE, Session
from skydive.system.config import Config
from skydive.system.types import Frame

CLIENT = object()  # a socket the session never writes to (emit is mocked)


@asynccontextmanager
async def session(capabilities, platform=None, target_app=None, ws=CLIENT):
    s = Session(Config(provider="fake", decider="fake"), ws=ws)
    s.emit = AsyncMock()
    hello = dict(mode="dry-run", modes=["dry-run"], capabilities=list(capabilities), capture="screen")
    if platform:
        hello["platform"] = platform
    if target_app:
        hello.update(target_app=target_app, capture="app")
    s._read_capabilities(hello)
    s.ring.push(Frame(b"\xff\xd8jpeg", 64, 40, s.clock.now()))
    try:
        yield s
    finally:
        await s.close()


async def first_notes(s, text="find white socks"):
    view = await s.start(text, mode="dry-run", user=True)
    if s.job:
        s.job.cancel()
    return s.tasks.notes(view["task_id"])


def test_the_sentence_is_one_plain_sentence():
    assert ACCESSIBILITY_OFF_NOTE.count(".") == 1 and ACCESSIBILITY_OFF_NOTE.endswith(".")
    assert "System Settings" in ACCESSIBILITY_OFF_NOTE and "Accessibility" in ACCESSIBILITY_OFF_NOTE


@pytest.mark.parametrize("target_app", [None, "Google Chrome"])
@pytest.mark.parametrize("platform", [None, "macos"])
def test_a_mac_client_without_elements_gets_the_note_at_task_start(platform, target_app, monkeypatch):
    as_brain_host(monkeypatch, "macos")  # no platform named: the brain's own OS

    async def run():
        async with session(["never_touch", "receipts"], platform=platform, target_app=target_app) as s:
            assert s.accessibility_note() == ACCESSIBILITY_OFF_NOTE
            assert (await first_notes(s))[:1] == [ACCESSIBILITY_OFF_NOTE]

    asyncio.run(run())


@pytest.mark.parametrize("caps", [["ax.elements"], ["ax.elements", "ax.elements.screen", "secure_rects"]])
def test_a_mac_client_with_elements_gets_none(caps, monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with session(caps) as s:
            assert s.accessibility_note() is None
            assert ACCESSIBILITY_OFF_NOTE not in await first_notes(s)

    asyncio.run(run())


@pytest.mark.parametrize("platform", ["windows", "linux"])
def test_windows_and_linux_clients_never_get_it(platform, monkeypatch):
    as_brain_host(monkeypatch, platform)

    async def run():
        async with session([], platform=platform) as s:
            assert s.accessibility_note() is None
            assert ACCESSIBILITY_OFF_NOTE not in await first_notes(s)

    asyncio.run(run())


def test_a_local_session_never_gets_it():
    async def run():
        async with session([], ws=None) as s:
            assert s.accessibility_note() is None

    asyncio.run(run())


def test_an_instant_command_gets_no_note(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with session([]) as s:
            view = await s.start("scroll down", mode="dry-run", user=True)
            assert ACCESSIBILITY_OFF_NOTE not in s.tasks.notes(view["task_id"])

    asyncio.run(run())
