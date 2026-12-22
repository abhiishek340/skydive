"""The Realtime planner records response.done usage for the cost meter.

openai_realtime.py ignored `response.usage` on response.done, so its turns
reached the meter with no tokens and were never metered. The event shape is
the one live/openai.py already reads (response.usage.input_tokens and
output_tokens).
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from skydive.models.providers.base import Message, ProviderError
from skydive.models.providers.openai_realtime import OpenAIRealtime

MSGS = [Message("system", "sys"), Message("user", "do it")]


def run(*events):
    ws = AsyncMock()
    ws.recv.side_effect = [json.dumps(e) for e in events]
    p = OpenAIRealtime(api_key="fake-test-key")

    async def go():
        return "".join([c async for c in p.stream(MSGS, max_tokens=8)])

    with patch("skydive.models.providers.openai_realtime.connect") as connect:
        connect.return_value.__aenter__.return_value = ws
        asyncio.run(go())
    return p


def done(status="completed", usage=None):
    response: dict = {"status": status}
    if usage is not None:
        response["usage"] = usage
    return {"type": "response.done", "response": response}


def test_response_done_usage_reaches_the_timing():
    p = run(
        {"type": "response.output_text.delta", "delta": "done"}, done(usage={"input_tokens": 1200, "output_tokens": 34})
    )
    assert (p.timing.input_tokens, p.timing.output_tokens) == (1200, 34)


def test_a_cut_off_turn_is_metered_too():
    p = run(done("incomplete", {"input_tokens": 50, "output_tokens": 8}))
    assert p.timing.truncated and (p.timing.input_tokens, p.timing.output_tokens) == (50, 8)


def test_a_failed_turn_keeps_its_usage():
    ws = AsyncMock()
    ws.recv.side_effect = [json.dumps(done("failed", {"input_tokens": 9, "output_tokens": 0}))]
    p = OpenAIRealtime(api_key="fake-test-key")

    async def go():
        return [c async for c in p.stream(MSGS)]

    with patch("skydive.models.providers.openai_realtime.connect") as connect:
        connect.return_value.__aenter__.return_value = ws
        with pytest.raises(ProviderError):
            asyncio.run(go())
    assert p.timing.input_tokens == 9


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": "12", "output_tokens": True}, "bad"])
def test_missing_or_bad_usage_records_nothing(usage):
    p = run(done(usage=usage))
    assert p.timing.input_tokens is None and p.timing.output_tokens is None
