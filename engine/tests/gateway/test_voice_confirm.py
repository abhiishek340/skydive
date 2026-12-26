"""Answer a confirmation by voice (T9.5, upstream #148)."""

import asyncio
import math
import struct
from unittest.mock import AsyncMock

import pytest

from skydive.control.grammar import parse_line
from skydive.gateway.session import Session
from skydive.gateway.wire import WireGate, voice_answer_ok
from skydive.policy.gate import Verdict
from skydive.system.config import Config
from skydive.voice.utterance import yes_or_no


@pytest.mark.parametrize(
    "text, answer",
    [
        ("Yes.", True),
        ("yes please", True),
        ("Okay", True),
        ("send it", True),
        ("Sí", True),
        ("hey skydive, yes", True),
        ("no", False),
        ("No, cancel it.", False),
        ("cancela", False),
        ("Actually, wait.", False),  # seen in the film's script: a hold is a no
        ("No, wait.", False),
        ("Hold on.", False),
        ("Um, yes.", True),
        ("Actually, send it.", True),
        ("actually", None),  # a hesitation alone answers nothing
        ("yes no", None),  # both at once: no answer
        ("open mail", None),
        ("yes and also open my calendar please", None),  # long: a request, not an answer
        ("stop", None),  # stop is handled before (it stops the task)
        ("", None),
    ],
)
def test_spoken_answers(text, answer):
    assert yes_or_no(text) is answer


def test_payments_and_credentials_are_click_only():
    assert voice_answer_ok(True, ["send"])
    assert not voice_answer_ok(True, ["pay"])
    assert not voice_answer_ok(True, ["send", "credentials"])
    assert not voice_answer_ok(False, ["send"])


def session(capable=True, **cfg):
    s = Session(Config(**cfg))
    s.mode = "background"
    s.capabilities = {"voice_confirm"} if capable else set()
    s.emit = AsyncMock()
    s.cmd_id = "c_000000000001"
    return s


def emitted(s, kind):
    return [c.kwargs for c in s.emit.await_args_list if c.args == (kind,)]


def ask(s, categories=("send",), then=None):
    gate = WireGate(s, None)
    line = parse_line("press return", width=100, height=100)
    verdict = Verdict("confirm", "send: keys return send", categories=tuple(categories))

    async def go():
        task = asyncio.create_task(gate.ask(line, verdict))
        for _ in range(100):
            if s.open_confirm is not None and s.open_confirm.key in s.pending:
                break
            await asyncio.sleep(0)
        handled = [await s.answer_by_voice(t) for t in then or []]
        if not task.done():
            await asyncio.sleep(0)
        if not task.done():
            s.resolve(s.open_confirm.key, "click")  # the user clicks instead
        return await task, handled

    try:
        return asyncio.run(go())
    finally:
        asyncio.run(s.close())


def test_yes_approves_and_the_client_closes_its_prompt():
    s = session()
    approved, handled = ask(s, then=["yes"])
    assert approved is True and handled == [True]
    request = emitted(s, "confirm.request")[0]
    assert request["voice"] is True and request["summary"].endswith("— say yes or no")
    closed = emitted(s, "confirm.closed")[0]
    assert closed == {"confirm_id": request["confirm_id"], "approved": True, "by": "voice"}
    assert s.open_confirm is None


def test_no_declines():
    s = session()
    approved, _ = ask(s, then=["no"])
    assert approved is False
    assert emitted(s, "confirm.closed")[0]["approved"] is False


def test_unclear_speech_answers_nothing_and_starts_nothing():
    s = session()
    approved, handled = ask(s, then=["open my mail"])
    assert handled == [True]  # taken as no answer, not as a new request
    assert emitted(s, "confirm.closed") == []
    assert emitted(s, "error")[0]["code"] == "confirm_voice"
    assert approved == "click" or approved is False  # the click decided


def test_a_payment_never_takes_a_spoken_yes():
    s = session()
    approved, handled = ask(s, categories=("pay",), then=["yes"])
    assert handled == [True] and emitted(s, "confirm.closed") == []
    assert emitted(s, "confirm.request")[0]["voice"] is False
    assert emitted(s, "error")[0]["code"] == "confirm_click"
    assert "say yes or no" not in emitted(s, "confirm.request")[0]["summary"]


def test_the_off_switch():
    s = session(voice_confirm=False)
    ask(s, then=["yes"])
    assert emitted(s, "confirm.request")[0]["voice"] is False and emitted(s, "confirm.closed") == []


def test_a_client_that_cannot_close_its_prompt_gets_no_voice_field_and_no_spoken_answer():
    s = session(capable=False)
    ask(s, then=["yes"])
    assert "voice" not in emitted(s, "confirm.request")[0]
    assert emitted(s, "confirm.closed") == []


def test_without_an_open_confirmation_a_transcript_is_a_request():
    s = session()
    assert asyncio.run(s.answer_by_voice("yes")) is False
    asyncio.run(s.close())


def test_push_to_talk_answers_the_open_confirmation_instead_of_starting_a_task():
    rate = 24_000
    tone = struct.pack(f"<{rate}h", *(int(8000 * math.sin(2 * math.pi * 300 * i / rate)) for i in range(rate)))
    s = session(stt="fake:yes")
    s.start = AsyncMock()
    gate = WireGate(s, None)
    line = parse_line("press return", width=100, height=100)

    async def go():
        task = asyncio.create_task(gate.ask(line, Verdict("confirm", "send", categories=("send",))))
        for _ in range(100):
            if s.open_confirm is not None:
                break
            await asyncio.sleep(0)
        await s.voice.listen(tone)
        return await asyncio.wait_for(task, 2)

    try:
        assert asyncio.run(go()) is True
    finally:
        asyncio.run(s.close())
    s.start.assert_not_called()
