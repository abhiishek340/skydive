"""A price under a vendor alias counts on both sides of the daily cap.

check_budget priced the spec as typed ("claude:x") while the ledger priced
the provider's own name ("anthropic:x"). With [costs."claude:x"] the cap
check passed but every turn was recorded as unpriced, so today's spend never
reached the cap. Both sides now use one canonical spec.
"""

from __future__ import annotations

import pytest
from brain_host import as_brain_host

from skydive.models.costs import BudgetExceeded, CostMeter, Rate, canonical, checked_costs, price_for
from skydive.models.providers import get_provider
from skydive.system.config import Config, load_config


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


@pytest.mark.parametrize(
    ("spec", "name"),
    [
        ("claude:claude-x", "anthropic:claude-x"),
        ("Claude: claude-x", "anthropic:claude-x"),
        ("google:gemini-x", "gemini:gemini-x"),
        ("gemini:models/gemini-x", "gemini:gemini-x"),
        ("google:models/gemini-x", "gemini:gemini-x"),
        ("openai-responses:gpt-x", "openai:gpt-x"),
        ("codex:", "chatgpt:default"),
        ("chatgpt:", "chatgpt:default"),
        ("codex:default", "chatgpt:default"),
        ("codex:gpt-x", "chatgpt:gpt-x"),
        ("openrouter:a/models/b", "openrouter:a/models/b"),
        ("anthropic:claude-x", "anthropic:claude-x"),
    ],
)
def test_canonical_spec_is_the_providers_own_name(spec, name):
    assert canonical(spec) == name


@pytest.mark.parametrize(
    "spec", ["claude:claude-x", "google:models/gemini-x", "codex:", "openai-responses:gpt-x", "anthropic:claude-x"]
)
def test_canonical_matches_the_name_the_provider_reports(spec):
    assert canonical(spec) == get_provider(spec, Config()).name


@pytest.mark.parametrize(("key", "spec"), [("claude:x", "anthropic:x"), ("anthropic:x", "claude:x")])
def test_a_price_under_an_alias_counts_for_the_other_name(tmp_path, key, spec):
    c = Config(data_dir=str(tmp_path), costs={key: {"input": 1.0, "output": 2.0}})
    assert price_for(spec, c) == Rate(1.0, 2.0, "config")


def test_daily_cap_counts_spend_priced_under_an_alias(tmp_path):
    c = Config(
        data_dir=str(tmp_path), daily_budget_usd=0.01, costs=checked_costs({"claude:x": {"input": 10.0, "output": 0.0}})
    )
    m = CostMeter(c, tmp_path / "costs.jsonl")
    m.check_budget("claude:x")  # nothing spent yet
    m.turn("s:1", "anthropic:x", 2000, 0)  # the provider reports its own name
    assert m.spent_today() == pytest.approx(0.02)
    with pytest.raises(BudgetExceeded, match="reached the daily budget"):
        m.check_budget("claude:x")


def test_price_table_keys_are_canonical_and_aliases_cannot_disagree():
    assert checked_costs({"google:models/g": {"input": 1, "output": 2}}) == {"gemini:g": {"input": 1.0, "output": 2.0}}
    with pytest.raises(ValueError, match="twice"):
        checked_costs({"claude:x": {"input": 1, "output": 1}, "anthropic:x": {"input": 2, "output": 2}})


def test_user_config_alias_key_prices_the_provider_name(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('daily_budget_usd = 5\n[costs."claude:x"]\ninput = 3\noutput = 15\n', encoding="utf-8")
    c = load_config(p)
    assert price_for("anthropic:x", c) == Rate(3.0, 15.0, "config")
