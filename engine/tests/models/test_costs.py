"""T6.6: planner cost per task and a daily cap. Prices come only from the
user's config or the cached OpenRouter catalog; none is guessed."""

import asyncio
import json
import time

import pytest
from brain_host import as_brain_host

from skydive.models import catalog
from skydive.models.costs import BudgetExceeded, CostMeter, Rate, canonical, checked_costs, describe, price_for
from skydive.models.providers.base import StreamTiming
from skydive.system import config as config_mod
from skydive.system.config import Config, ConfigError, load_config


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def cfg(tmp_path, **kw):
    return Config(data_dir=str(tmp_path), **kw)


# ------------------------------------------------------------------ prices
def test_a_price_from_the_config(tmp_path):
    c = cfg(tmp_path, costs={"anthropic:claude-x": {"input": 3.0, "output": 15.0}})
    assert price_for("anthropic:claude-x", c) == Rate(3.0, 15.0, "config")
    assert Rate(3.0, 15.0, "config").usd(1_000_000, 100_000) == pytest.approx(4.5)


def test_a_price_from_the_cached_openrouter_catalog(tmp_path):
    c = cfg(tmp_path)
    entry = {
        "id": "google/gemini-x",
        "name": "Gemini X",
        "architecture": {"input_modalities": ["text", "image"]},
        "pricing": {"prompt": "0.0000001", "completion": "0.0000004"},
    }
    models = catalog.parse("openrouter", {"data": [entry]})
    catalog._write_cache(catalog.cache_path(c, "openrouter"), time.time(), models)
    rate = price_for("openrouter:google/gemini-x", c)
    assert rate is not None and rate.source == "openrouter catalog"
    assert rate.input_per_mtok == pytest.approx(0.1) and rate.output_per_mtok == pytest.approx(0.4)


@pytest.mark.parametrize(
    "pricing", [{}, {"prompt": "-1", "completion": "1"}, {"prompt": "abc", "completion": "1"}, {"prompt": True}]
)
def test_a_catalog_without_a_usable_price_gives_none(pricing):
    (m,) = catalog.parse("openrouter", {"data": [{"id": "a/b", "architecture": {}, "pricing": pricing}]})
    assert m.input_usd_per_mtok is None or m.output_usd_per_mtok is None


def test_unknown_prices_stay_unknown(tmp_path):
    assert price_for("anthropic:claude-x", cfg(tmp_path)) is None
    assert price_for("openrouter:not/cached", cfg(tmp_path)) is None


@pytest.mark.parametrize(
    ("value", "why"),
    [
        ({"claude": {"input": 1, "output": 1}}, "provider specs"),
        ({"a:b": {"input": 1}}, "needs input and output"),
        ({"a:b": {"input": -1, "output": 1}}, "at least 0"),
        ({"a:b": {"input": "1", "output": 1}}, "at least 0"),
    ],
)
def test_bad_price_tables_are_refused(value, why):
    with pytest.raises(ValueError, match=why):
        checked_costs(value)


def test_prices_and_the_cap_load_from_the_user_config(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('daily_budget_usd = 2.5\n[costs."openrouter:a/b"]\ninput = 0.5\noutput = 1.5\n', encoding="utf-8")
    c = load_config(p)
    assert c.daily_budget_usd == 2.5 and c.costs == {"openrouter:a/b": {"input": 0.5, "output": 1.5}}
    p.write_text("daily_budget_usd = -1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="daily_budget_usd"):
        load_config(p)


def test_a_working_folder_config_cannot_raise_the_cap_or_change_prices(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text(
        'daily_budget_usd = 1000\n[costs."a:b"]\ninput = 0\noutput = 0\n', encoding="utf-8"
    )
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    c = load_config()
    assert c.daily_budget_usd == 0.0 and c.costs == {}
    err = capsys.readouterr().err
    assert "daily_budget_usd" in err and "costs" in err


# ------------------------------------------------------------------- meter
class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def meter(tmp_path, clock=None, **kw):
    c = cfg(tmp_path, costs={"x:priced": {"input": 2.0, "output": 10.0}}, **kw)
    return CostMeter(c, tmp_path / "costs.jsonl", clock=clock or time.time)


def test_turns_add_up_per_task(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", 1000, 200)
    m.turn("s1:1", "x:priced", 3000, 100)
    m.turn("s1:2", "x:priced", 10, 0)
    total, tin, tout = m.task_total("s1:1")
    assert (tin, tout) == (4000, 300) and total == pytest.approx((4000 * 2 + 300 * 10) / 1e6)
    assert describe(total, tin, tout) == "cost: $0.0110 (4000 in, 300 out tokens)"


def test_an_unpriced_turn_leaves_the_task_cost_unknown(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", 1000, 0)
    m.turn("s1:1", "y:unknown", 1000, 0)
    total, tin, _ = m.task_total("s1:1")
    assert total is None and tin == 2000
    assert describe(None, 2000, 0) == "cost: price not listed (2000 in, 0 out tokens)"


def test_turns_without_tokens_are_not_recorded(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", None, None)
    assert not (tmp_path / "costs.jsonl").exists()


def test_the_ledger_keeps_no_text(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", 5, 5)
    row = json.loads((tmp_path / "costs.jsonl").read_text())
    assert set(row) == {"t", "day", "task", "kind", "provider", "input_tokens", "output_tokens", "usd", "price_source"}


def test_todays_spend_and_the_cap(tmp_path):
    clock = Clock(time.mktime((2026, 12, 21, 12, 0, 0, 0, 0, -1)))
    m = meter(tmp_path, clock, daily_budget_usd=0.01)
    m.check_budget("x:priced")  # nothing spent yet
    m.turn("s1:1", "x:priced", 5000, 0)  # $0.01
    with pytest.raises(BudgetExceeded, match="reached the daily budget"):
        m.check_budget("x:priced")
    clock.t += 24 * 3600  # the next day starts at zero
    m.check_budget("x:priced")
    assert m.spent_today() == 0


def test_a_cap_with_an_unknown_price_refuses(tmp_path):
    m = meter(tmp_path, daily_budget_usd=5)
    with pytest.raises(BudgetExceeded, match="price of y:unknown is unknown"):
        m.check_budget("y:unknown")
    meter(tmp_path).check_budget("y:unknown")  # no cap: nothing to keep


def test_a_cut_off_last_line_is_skipped(tmp_path):
    m = meter(tmp_path)
    m.turn("s1:1", "x:priced", 1000, 0)
    with (tmp_path / "costs.jsonl").open("a") as fh:
        fh.write('{"t": 1, "day": ')
    assert m.task_total("s1:1")[1] == 1000


# ---------------------------------------------------------- the brain hook
class Counted:
    """A planner that counts tokens like a real adapter."""

    supports_images, supports_audio_in, coordinate_space = True, False, "pixels"

    def __init__(self, name="x:priced", replies=('done "ok"',)):
        self.name, self.replies, self.i = name, list(replies), 0
        self.timing = StreamTiming()

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        self.timing.mark_headers()
        self.timing.input_tokens, self.timing.output_tokens = 1000, 50
        reply = self.replies[min(self.i, len(self.replies) - 1)]
        self.i += 1
        self.timing.mark_token()
        yield reply
        self.timing.mark_done()


def brain_with(provider, m):
    from skydive.agent import Brain, BrainConfig
    from skydive.control.executor import Executor
    from skydive.control.quartz import DryRunBackend
    from skydive.perception.frame_ring import FrameRing
    from skydive.policy.gate import SafetyGate
    from skydive.system.clock import SessionClock
    from skydive.system.types import Frame

    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"jpg", 100, 100, clock.now()))
    b = Brain(
        provider=provider,
        decider=None,
        ring=ring,
        executor=Executor(DryRunBackend(), clock),
        gate=SafetyGate(None),
        clock=clock,
        config=BrainConfig(max_turns=1, verify_done=False),
        printer=lambda _: None,
        cost_meter=m,
    )
    b.cost_task = "s9:1"
    return b


def test_every_planner_turn_reaches_the_meter(tmp_path):
    m = meter(tmp_path)
    asyncio.run(brain_with(Counted(), m).run("say hi"))
    total, tin, tout = m.task_total("s9:1")
    assert (tin, tout) == (1000, 50) and total == pytest.approx((1000 * 2 + 50 * 10) / 1e6)


def test_a_fallback_turn_is_charged_to_the_provider_that_answered(tmp_path):
    from skydive.models.providers.base import ProviderError
    from skydive.models.providers.router import FallbackProvider

    class Down(Counted):
        async def stream(self, messages, **kw):
            raise ProviderError("HTTP 503", status=503)
            yield  # an async generator

    m = meter(tmp_path)
    asyncio.run(brain_with(FallbackProvider([Down("y:unknown"), Counted("x:priced")]), m).run("say hi"))
    rows = [json.loads(line) for line in (tmp_path / "costs.jsonl").read_text().splitlines()]
    assert [r["provider"] for r in rows] == ["x:priced"]


def test_a_session_refuses_a_task_over_the_cap(tmp_path, monkeypatch):
    from skydive.gateway.session import Session

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    c = cfg(tmp_path, provider="anthropic:claude-x", decider="fake", daily_budget_usd=1)
    s = Session(c, meter=CostMeter(c, tmp_path / "costs.jsonl"))
    with pytest.raises(BudgetExceeded):
        asyncio.run(s.start("archive the newsletter"))
    assert s.job is None


def test_a_finished_task_carries_its_cost(tmp_path, monkeypatch):
    from skydive.gateway.session import Session
    from skydive.system.types import Frame

    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_a, **_k: Counted())
    # Configured as the keyless demo planner; the patched planner answers as the priced x:priced.
    c = cfg(tmp_path, provider="fake:demo", decider="fake", costs={"x:priced": {"input": 2.0, "output": 10.0}})
    s = Session(c, meter=CostMeter(c, tmp_path / "costs.jsonl"))
    s.ring.push(Frame(b"jpg", 100, 100, s.clock.now()))

    async def go():
        t = await s.start("say hi")
        await s.job
        return t

    task = asyncio.run(go())
    assert "cost: $0.0025 (1000 in, 50 out tokens)" in s.tasks.notes(task["task_id"])


# ------------------------------------------------------------ price list
def test_the_default_anthropic_model_has_a_listed_price(tmp_path):
    rate = price_for("anthropic:claude-haiku-5-5", cfg(tmp_path))
    assert rate is not None and rate.source.startswith("price list")
    assert (rate.input_per_mtok, rate.output_per_mtok) == (0.10, 0.50)
    # The note from the report that started this: 3384 in, 159 out tokens.
    assert describe(rate.usd(3384, 159), 3384, 159) == "cost: $0.0004 (3384 in, 159 out tokens)"
    assert price_for("claude:claude-haiku-5-5", cfg(tmp_path)) == rate


def test_a_long_prompt_pays_the_long_tier_for_every_token(tmp_path):
    rate = price_for("anthropic:claude-haiku-5-5", cfg(tmp_path))
    assert rate is not None
    assert rate.usd(100_000, 1000) == pytest.approx((100_000 * 0.10 + 1000 * 0.50) / 1e6)
    assert rate.usd(100_001, 1000) == pytest.approx((100_001 * 0.50 + 1000 * 2.50) / 1e6)


def test_sonnet_and_opus_pay_one_rate_across_the_whole_window(tmp_path):
    sonnet = price_for("anthropic:claude-sonnet-5-5", cfg(tmp_path))
    opus = price_for("anthropic:claude-opus-5-5", cfg(tmp_path))
    assert sonnet is not None and opus is not None
    assert sonnet.usd(900_000, 1000) == pytest.approx((900_000 * 2.0 + 1000 * 10.0) / 1e6)
    assert opus.usd(9_000, 1000) == pytest.approx((9_000 * 4.0 + 1000 * 20.0) / 1e6)


@pytest.mark.parametrize(
    "spec",
    [
        "anthropic:claude-haiku-5-5",
        "anthropic:claude-sonnet-5-5",
        "anthropic:claude-opus-5-5",
        "openai:gpt-6-luna",
        "openai-responses:gpt-6-luna",
        "gemini:gemini-3.1-flash-lite",
        "google:models/gemini-3.1-flash-lite",
        "gemini-computer-use:gemini-4-neon",
        "gemini-computer-use:gemini-3.5-flash-lite",
        "openrouter:google/gemini-3.1-flash-lite",
    ],
)
def test_every_default_model_has_a_price(tmp_path, spec):
    assert price_for(spec, cfg(tmp_path)) is not None


def test_every_listed_price_names_its_source_and_date():
    from skydive.models.costs import LISTED_PRICES

    for spec, row in LISTED_PRICES.items():
        assert spec == canonical(spec)
        assert row.source.startswith("https://") and len(row.checked) == 10 and row.checked[4] == "-"


def test_config_and_catalog_prices_win_over_the_list(tmp_path):
    c = cfg(tmp_path, costs={"anthropic:claude-haiku-5-5": {"input": 9.0, "output": 9.0}})
    assert price_for("anthropic:claude-haiku-5-5", c) == Rate(9.0, 9.0, "config")
    entry = {
        "id": "google/gemini-3.1-flash-lite",
        "architecture": {},
        "pricing": {"prompt": "1e-6", "completion": "2e-6"},
    }
    c = cfg(tmp_path)
    catalog._write_cache(
        catalog.cache_path(c, "openrouter"), time.time(), catalog.parse("openrouter", {"data": [entry]})
    )
    rate = price_for("openrouter:google/gemini-3.1-flash-lite", c)
    assert rate is not None and rate.source == "openrouter catalog"


def test_an_unlisted_model_reads_gracefully(tmp_path):
    m = CostMeter(cfg(tmp_path), tmp_path / "costs.jsonl")
    m.turn("s1:1", "anthropic:claude-not-a-model", 3384, 159)
    total, tin, tout = m.task_total("s1:1")
    assert total is None
    note = describe(total, tin, tout)
    assert note == "cost: price not listed (3384 in, 159 out tokens)"
    assert "unknown" not in note and "error" not in note
    # Live models are priced per modality: not given one flat price.
    assert price_for("gemini-live:gemini-4-live", cfg(tmp_path)) is None
