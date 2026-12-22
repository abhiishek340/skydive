"""P-06: decider calls and Live mode reach the cost ledger, each line tagged
with its kind, and Live is checked against the daily cap when it starts."""

import asyncio
import json
import time

import pytest
from brain_host import as_brain_host

from skydive.models.costs import CostMeter, metering, report
from skydive.models.deciders.base import Question
from skydive.models.deciders.structured import StructuredDecider
from skydive.models.providers.base import StreamTiming
from skydive.system.config import Config


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


PRICES = {"x:priced": {"input": 2.0, "output": 10.0}, "fake:fixture": {"input": 1.0, "output": 1.0}}


def meter(tmp_path, **kw):
    c = Config(data_dir=str(tmp_path), costs=PRICES, **kw)
    return CostMeter(c, tmp_path / "costs.jsonl")


def rows(tmp_path):
    path = tmp_path / "costs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class Answering:
    """A provider that answers one predicate question and counts tokens like a real adapter."""

    supports_images, supports_audio_in, coordinate_space = True, False, "pixels"

    def __init__(self, name="x:priced"):
        self.name = name
        self.timing = StreamTiming()

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        self.timing.input_tokens, self.timing.output_tokens = 300, 20
        yield json.dumps({"answers": [{"name": "risky", "type": "predicate", "probability": 0.1}]})


QUESTION = [Question("risky", "predicate", "Is this risky?")]


def test_planner_lines_say_so_and_old_lines_without_a_kind_still_count(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", 1000, 0)
    with (tmp_path / "costs.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"day": time.strftime("%Y-%m-%d"), "task": "s1:1", "input_tokens": 500, "usd": 0.001}))
        fh.write("\n")
    assert rows(tmp_path)[0]["kind"] == "planner"
    assert m.task_total("s1:1") == (pytest.approx(0.003), 1500, 0)


def test_a_report_outside_a_metered_run_is_not_recorded(tmp_path):
    report("x:priced", 100, 10, kind="decider")
    assert rows(tmp_path) == []


def test_a_structured_decider_is_charged_to_the_task_in_progress(tmp_path):
    m = meter(tmp_path)

    async def go():
        with metering(m, "s1:4"):
            return await StructuredDecider(Answering()).decide(QUESTION, text="click Send")

    answers = asyncio.run(go())
    assert answers[0].probability == pytest.approx(0.1)
    (row,) = rows(tmp_path)
    assert (row["task"], row["kind"], row["provider"]) == ("s1:4", "decider", "x:priced")
    assert (row["input_tokens"], row["output_tokens"]) == (300, 20)
    assert m.task_total("s1:4")[0] == pytest.approx((300 * 2 + 20 * 10) / 1e6)


def test_a_fallback_decider_is_charged_to_the_provider_that_answered(tmp_path):
    from skydive.models.providers.base import ProviderError
    from skydive.models.providers.router import FallbackProvider

    class Down(Answering):
        async def stream(self, messages, **kw):
            raise ProviderError("HTTP 503", status=503)
            yield  # an async generator

    m = meter(tmp_path)

    async def go():
        with metering(m, "s1:5"):
            await StructuredDecider(FallbackProvider([Down("y:unknown"), Answering()])).decide(QUESTION, text="x")

    asyncio.run(go())
    assert [r["provider"] for r in rows(tmp_path)] == ["x:priced"]


def test_concurrent_tasks_are_each_charged_their_own_calls(tmp_path):
    m = meter(tmp_path)

    async def task(key):
        with metering(m, key):
            await asyncio.sleep(0)
            # A call made from a task the run started inherits its context.
            await asyncio.create_task(StructuredDecider(Answering()).decide(QUESTION, text=key))

    async def go():
        await asyncio.gather(task("s1:1"), task("s2:1"))

    asyncio.run(go())
    assert sorted(r["task"] for r in rows(tmp_path)) == ["s1:1", "s2:1"]


def test_a_ledger_that_cannot_be_written_does_not_fail_the_call(tmp_path, capsys):
    m = meter(tmp_path)
    m.path = tmp_path  # a folder: opening it for append fails

    async def go():
        with metering(m, "s1:1"):
            return await StructuredDecider(Answering()).decide(QUESTION, text="x")

    assert asyncio.run(go())[0].probability == pytest.approx(0.1)
    assert "cost ledger write failed" in capsys.readouterr().err


def test_a_brain_run_charges_calls_made_during_it_to_its_task(tmp_path):
    from test_costs import Counted, brain_with

    class Reporting(Counted):
        async def stream(self, messages, **kw):
            report("x:priced", 7, 3, kind="decider")  # as a decider asked mid-turn would
            async for chunk in super().stream(messages, **kw):
                yield chunk

    m = meter(tmp_path)
    asyncio.run(brain_with(Reporting(), m).run("say hi"))
    kinds = sorted((r["task"], r["kind"]) for r in rows(tmp_path))
    assert kinds == [("s9:1", "decider"), ("s9:1", "planner")]
    assert m.task_total("s9:1")[1:] == (1007, 53)
    report("x:priced", 7, 3, kind="decider")  # the run is over: no longer charged
    assert len(rows(tmp_path)) == 2


# ---------------------------------------------------------------- Live mode
def live_session(tmp_path, **kw):
    from skydive.gateway.session import Session
    from skydive.system.types import Frame

    cfg = Config(
        data_dir=str(tmp_path),
        provider="fake:scripted",
        decider="local",
        grounder="",
        live_provider="fake:fixture",
        costs=PRICES,
        **kw,
    )
    s = Session(cfg, meter=CostMeter(cfg, tmp_path / "costs.jsonl"))
    s.ring.push(Frame(b"jpg", 1280, 831, s.clock.now()))
    return s


def test_live_usage_reaches_the_ledger_as_its_own_task(tmp_path):
    from skydive.live.base import LiveEvent, Usage

    async def go():
        s = live_session(tmp_path)
        try:
            await s.live_start()
            await s.live.backend.q.put(
                LiveEvent("usage", usage=Usage(in_text=100, in_audio=50, in_image=30, out_audio=20))
            )
            for _ in range(200):
                if rows(tmp_path):
                    break
                await asyncio.sleep(0.01)
            return s.id
        finally:
            await s.close()

    sid = asyncio.run(go())
    (row,) = rows(tmp_path)
    assert (row["task"], row["kind"], row["provider"]) == (f"{sid}:live", "live", "fake:fixture")
    assert (row["input_tokens"], row["output_tokens"]) == (180, 20)
    assert row["usd"] == pytest.approx(200 / 1e6)


@pytest.mark.parametrize(
    ("costs", "spent", "why"),
    [
        (PRICES, 2.0, "reached the daily budget"),
        ({"x:priced": PRICES["x:priced"]}, 0.0, "price of fake:fixture is unknown"),
    ],
)
def test_live_does_not_start_past_the_cap_or_with_its_price_unknown(tmp_path, costs, spent, why):
    from unittest.mock import AsyncMock

    from skydive.gateway.live_service import LiveStartError

    async def go():
        s = live_session(tmp_path, daily_budget_usd=1)
        s.cfg.costs = costs
        s.emit = AsyncMock()
        if spent:
            s.meter.turn("s0:1", "x:priced", int(spent / 2.0 * 1e6), 0)
        try:
            with pytest.raises(LiveStartError):  # after telling the client why
                await s.live_start()
            assert s.live is None
            states = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.state"]
            return states
        finally:
            await s.close()

    states = asyncio.run(go())
    assert states[-1]["on"] is False and why in states[-1]["error"]
    assert "BudgetExceeded" in states[-1]["error"]


def test_live_starts_under_the_cap_with_its_price_known(tmp_path):
    async def go():
        s = live_session(tmp_path, daily_budget_usd=1)
        try:
            await s.live_start()
            return s.live is not None
        finally:
            await s.close()

    assert asyncio.run(go())
