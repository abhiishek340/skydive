"""Dictation (T9.6, upstream #147): a dictation press types its words into
the focused field as one gated line and never reaches the planner."""

import asyncio
import math
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from skydive.gateway.session import Session
from skydive.system.config import Config
from skydive.system.types import Frame
from skydive.voice.dictation import tidy


@pytest.mark.parametrize(
    "heard, typed",
    [
        ("thanks for the update comma I'll send it tomorrow period", "Thanks for the update, I'll send it tomorrow."),
        ("um so uh can we meet question mark", "So can we meet?"),
        ("first line new line second line", "First line\nSecond line"),
        ("dear Anna comma new paragraph see you soon exclamation mark", "Dear Anna,\n\nSee you soon!"),
        ("say comma is a word", "Comma is a word"),
        ("Already punctuated, fine.", "Already punctuated, fine."),
        ("pi is 3.14 period", "Pi is 3.14."),
        ("umbrella and summer", "Umbrella and summer"),  # fillers are whole words only
        ("", ""),
        # Punctuating recognizers (on-device Whisper wrote the first one) add
        # their own marks around the spoken ones: one mark, not two.
        (
            "Hello, comma, how are you? Question mark new line. I'll see you tomorrow. Period.",
            "Hello, how are you?\nI'll see you tomorrow.",
        ),
        ("Great! Exclamation mark.", "Great!"),
        ("How are you? New line. Fine.", "How are you?\nFine."),
        ("Dear Anna, comma. New paragraph. See you soon! Exclamation point.", "Dear Anna,\n\nSee you soon!"),
    ],
)
def test_tidy(heard, typed):
    assert tidy(heard) == typed


def test_spanish_marks_only_in_spanish():
    assert tidy("hola coma qué tal punto", "es") == "Hola, qué tal."
    assert tidy("Hola, coma, qué tal. Punto.", "es") == "Hola, qué tal."
    assert tidy("hola coma qué tal", "en") == "Hola coma qué tal"


def session(**state):
    s = Session(Config())
    s.emit = AsyncMock()
    s.state.update(state)
    s.start_instant = MagicMock(return_value={})
    return s


def errors(s):
    return [c.kwargs for c in s.emit.await_args_list if c.args == ("error",)]


def dictate(s, text):
    async def go():
        try:
            await s.dictate(text)
        finally:
            await s.close()

    asyncio.run(go())


def test_the_words_go_out_as_one_type_line_titled_dictation():
    s = session()
    dictate(s, "see you at five period")
    title, intent = s.start_instant.call_args.args[:2]
    assert title == "Dictation"  # the words never become a task title or a History entry
    assert intent.kind == "type" and intent.text == "See you at five."
    assert s.start_instant.call_args.kwargs == {"user": True}


def test_a_password_field_is_refused():
    s = session(ax_focus={"role": "AXSecureTextField", "title": "Password"})
    dictate(s, "hunter two")
    s.start_instant.assert_not_called()
    assert "password field" in errors(s)[0]["message"]


def test_nothing_to_type_and_too_long_are_refused():
    s = session()
    dictate(s, "um uh")
    assert errors(s)[0]["message"] == "No words to type"
    s = session()
    dictate(s, "word " * 600)
    assert "Too long" in errors(s)[0]["message"]
    s.start_instant.assert_not_called()


def test_a_running_task_is_not_typed_over():
    s = session()

    async def go():
        s.job = SimpleNamespace(done=lambda: False)  # a planned task is running
        try:
            await s.dictate("hello")
        finally:
            s.job = None
            await s.close()

    asyncio.run(go())
    s.start_instant.assert_not_called()
    assert errors(s)[0]["code"] == "busy"


def tone():
    rate = 24_000
    return struct.pack(f"<{rate}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / rate)) for i in range(rate)))


def test_a_dictation_press_never_starts_a_planned_task():
    s = Session(Config(stt="fake:open my mail and delete everything"))
    s.emit = AsyncMock()
    s.start = AsyncMock()
    s.dictate = AsyncMock()

    async def go():
        try:
            await s.voice.listen(tone(), dictation=True)
        finally:
            await s.close()

    asyncio.run(go())
    s.start.assert_not_called()
    s.dictate.assert_awaited_once()


def test_the_flag_comes_from_input_audio_end():
    s = Session(Config())
    s.voice.end = AsyncMock()

    async def go():
        try:
            await s._on_audio_end({"pointer": {"x": 1, "y": 2}, "dictation": True}, "input.audio.end")
            await s._on_audio_end({"pointer": {"x": 1, "y": 2}}, "input.audio.end")
            await s._on_audio_end({"dictation": "yes"}, "input.audio.end")  # only a real true counts
        finally:
            await s.close()

    asyncio.run(go())
    flags = [c.kwargs["dictation"] for c in s.voice.end.await_args_list]
    assert flags == [True, False, False]


def test_an_instant_runs_note_never_keeps_the_typed_words():
    from skydive.control import quick_commands as instant

    s = Session(Config())
    s.emit = AsyncMock()
    s.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, s.clock.now()))

    class Stub:
        confirmed = ['type "my private message" (ok)']
        timings = [SimpleNamespace(extra={"verdict": "allow"})]
        cfg = SimpleNamespace(guide=False)

        async def raw(self, lines):
            return None

    s.brain = lambda **kw: Stub()

    async def go():
        try:
            view = s.start_instant("Dictation", instant.Intent("type", text="my private message"), user=True)
            await s.job
            return s.tasks.notes(view["task_id"])
        finally:
            await s.close()

    notes = asyncio.run(go())
    assert notes and "my private message" not in " ".join(notes)
