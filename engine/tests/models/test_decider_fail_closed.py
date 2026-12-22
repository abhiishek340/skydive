"""Deciders fail closed on an error status or an unusable reply.

structured, openai_decisions and jev raised a plain ValueError or
httpx.HTTPStatusError, so the safety gate's `except Exception` path fell back
to the offline keyword check, which allows a neutral action. Like nemotron,
they now raise MalformedDecision and the gate asks. A server that cannot be
reached stays an ordinary failure, and no message carries the body or URL.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from skydive.control.grammar import parse_line
from skydive.models.deciders.base import MalformedDecision, Question
from skydive.models.deciders.jev import JevDecider
from skydive.models.deciders.openai_decisions import OpenAIDecisions
from skydive.models.deciders.structured import StructuredDecider
from skydive.models.providers.base import ProviderError
from skydive.policy.gate import SafetyGate

Q = Question("done", "predicate", "Is it done?")
SECRET_BODY = "secret-body-text"


@contextmanager
def _http(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with (
        patch("httpx.AsyncClient", return_value=client),
        patch("skydive.models.deciders.openai_decisions.client", return_value=client),
    ):
        try:
            yield
        finally:
            asyncio.run(client.aclose())


def _status(code):
    return lambda _req: httpx.Response(code, text=SECRET_BODY)


def _deciders():
    return [
        JevDecider(api_key="k"),
        JevDecider("typesafe/jev-1", api_key="k", openrouter=True),
        OpenAIDecisions(api_key="k"),
    ]


@pytest.mark.parametrize("code", [400, 401, 429, 500, 503])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_http_error_status_is_malformed(code, index):
    with _http(_status(code)), pytest.raises(MalformedDecision) as err:
        asyncio.run(_deciders()[index].decide([Q]))
    assert str(code) in str(err.value)
    assert SECRET_BODY not in str(err.value) and "://" not in str(err.value)


@pytest.mark.parametrize("payload", [b"not json", b"null", b"{}", b'{"answers": "bad"}', b'{"answers": {}}'])
@pytest.mark.parametrize("index", [0, 1, 2])
def test_unusable_reply_is_malformed(payload, index):
    def handler(_req):
        return httpx.Response(200, content=payload, headers={"content-type": "application/json"})

    with _http(handler), pytest.raises(MalformedDecision):
        asyncio.run(_deciders()[index].decide([Q]))


@pytest.mark.parametrize("index", [0, 1, 2])
def test_unreachable_server_stays_an_ordinary_failure(index):
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    with _http(handler), pytest.raises(httpx.ConnectError):
        asyncio.run(_deciders()[index].decide([Q]))


class _Reply:
    name = "fixture"

    def __init__(self, raw="", error=None):
        self.raw = raw
        self.error = error

    async def stream(self, messages, *, images=(), max_tokens=0):
        if self.error is not None:
            raise self.error
        yield self.raw


@pytest.mark.parametrize("raw", ["", "no json here", '{"answers": []}', '{"answers": [{"name": "done"}]}'])
def test_structured_unusable_reply_is_malformed(raw):
    with pytest.raises(MalformedDecision):
        asyncio.run(StructuredDecider(_Reply(raw)).decide([Q]))


def test_structured_provider_error_status_is_malformed():
    error = ProviderError(f"HTTP 500 from host: {SECRET_BODY}", status=500)
    with pytest.raises(MalformedDecision) as err:
        asyncio.run(StructuredDecider(_Reply(error=error)).decide([Q]))
    assert SECRET_BODY not in str(err.value)


def test_structured_provider_error_without_status_stays_a_failure():
    with pytest.raises(ProviderError) as err:
        asyncio.run(StructuredDecider(_Reply(error=ProviderError("connection reset"))).decide([Q]))
    assert not isinstance(err.value, MalformedDecision)


def test_invalid_questions_stay_a_caller_error():
    bad = Question("pick", "choice", "Which?", options=["only"])
    with pytest.raises(ValueError) as err:
        asyncio.run(StructuredDecider(_Reply("{}")).decide([bad]))
    assert not isinstance(err.value, MalformedDecision)


def _gate_check(decider):
    return asyncio.run(SafetyGate(decider).check(parse_line("click 500 300"), None, "Task: open the weather app"))


@pytest.mark.parametrize("code", [500, 503])
def test_gate_asks_when_decisions_api_answers_an_error_status(code):
    with _http(_status(code)):
        verdict = _gate_check(OpenAIDecisions(api_key="k"))
    assert verdict.action == "confirm"
    assert "malformed reply" in verdict.backend


def test_gate_asks_when_structured_reply_is_unusable():
    verdict = _gate_check(StructuredDecider(_Reply("not json")))
    assert verdict.action == "confirm"
    assert "malformed reply" in verdict.backend
