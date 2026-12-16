"""A control client (MCP, brain_ctl) cannot weaken the safety decider or redirect the screen.

S-04 in docs/audit/SECURITY_AUDIT.md: `skydive_run_task(decider="fake")` used to reach
get_decider() directly, and the fake decider scores every action 0. Based on upstream #479.
"""

import asyncio

import pytest
from test_firstrun import _session

from skydive.system.config import Config
from skydive.models.deciders.fake import FakeDecider
from skydive.gateway import session as session_mod
from skydive.gateway.wire import DryRunOnly


def _record(monkeypatch):
    deciders, providers = [], []
    real_provider = session_mod.get_provider

    def fake_get_decider(spec, cfg=None):
        deciders.append(spec)
        return FakeDecider({})

    def recording_get_provider(spec, cfg=None):
        providers.append(spec)
        return real_provider(spec, cfg)

    monkeypatch.setattr(session_mod, "get_decider", fake_get_decider)
    monkeypatch.setattr(session_mod, "get_provider", recording_get_provider)
    return deciders, providers


async def _run(cfg, **args):
    async with _session(cfg, "dry-run") as (_, s):
        await s.call("run_task", text="summarize this window", **args)
        await s.stop(False)


@pytest.mark.parametrize("weaker", ["fake", "local", "none", "heuristic"])
def test_control_client_cannot_pick_a_weaker_decider(monkeypatch, weaker, capsys):
    deciders, _ = _record(monkeypatch)
    asyncio.run(_run(Config(provider="fake:demo", decider="nemotron"), decider=weaker))
    assert deciders, "the task built no decider"
    assert all(spec == "nemotron" for spec in deciders), deciders
    assert "ignored decider override" in capsys.readouterr().err


def test_control_client_cannot_pick_any_other_decider(monkeypatch):
    """Not only weaker ones: the decider is the user's choice, full stop."""
    deciders, _ = _record(monkeypatch)
    asyncio.run(_run(Config(provider="fake:demo", decider="local"), decider="structured:openrouter:x/y"))
    assert deciders and all(spec == "local" for spec in deciders), deciders


def test_naming_the_configured_decider_is_quietly_accepted(monkeypatch, capsys):
    deciders, _ = _record(monkeypatch)
    asyncio.run(_run(Config(provider="fake:demo", decider="nemotron"), decider="nemotron"))
    assert deciders and all(spec == "nemotron" for spec in deciders)
    assert "ignored decider override" not in capsys.readouterr().err


def test_control_client_cannot_send_the_screen_to_another_model(monkeypatch, capsys):
    """A non-scripted provider override is dropped, so no key for it is even asked for."""
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    _, providers = _record(monkeypatch)
    asyncio.run(_run(Config(provider="fake:demo", decider="local"), provider="openrouter:some/model"))
    assert providers and all(spec == "fake:demo" for spec in providers), providers
    assert "ignored provider override" in capsys.readouterr().err


def test_scripted_provider_override_is_still_refused_outside_dry_run():
    async def run():
        async with _session(Config(provider="openrouter:some/model", decider="local"), "background") as (_, s):
            with pytest.raises(DryRunOnly):
                await s.call("run_task", text="hi", provider="fake:demo", decider="fake")
            assert s.job is None

    asyncio.run(run())
