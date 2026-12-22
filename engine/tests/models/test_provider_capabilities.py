"""T6.1: every planner adapter reports its capabilities the same way."""

from types import SimpleNamespace

import pytest

from skydive.models.providers import VENDORS, get_provider
from skydive.models.providers.capabilities import ProviderCapabilities, capabilities_of
from skydive.system.config import Config

NO_MODEL = ("fake", "chatgpt", "codex")


def build(vendor):
    return get_provider(vendor if vendor in NO_MODEL else f"{vendor}:test-model", Config())


@pytest.mark.parametrize("vendor", sorted(VENDORS))
def test_every_adapter_reports_capabilities(vendor):
    caps = capabilities_of(build(vendor))
    assert isinstance(caps, ProviderCapabilities)
    assert caps.coordinate_space in ("pixels", "norm1000")
    assert caps.vision  # every planner adapter takes the screenshot


def test_what_adapters_declare():
    assert capabilities_of(build("vercel")).tools
    assert capabilities_of(build("anthropic")).tools
    assert capabilities_of(build("deepseek")).coordinate_space == "norm1000"
    assert capabilities_of(build("gemini")).audio_in
    assert capabilities_of(build("gemini")).tools  # functionCall parts as command lines (P-07)
    assert (
        capabilities_of(get_provider("openrouter:google/gemini-3.1-flash-lite", Config())).coordinate_space
        == "norm1000"
    )


def test_missing_attributes_take_the_safe_reading():
    caps = capabilities_of(SimpleNamespace())
    assert caps == ProviderCapabilities(vision=False, tools=False, coordinate_space="pixels")


@pytest.mark.parametrize(
    ("value", "expected"), [(200_000, 200_000), (0, None), (True, None), ("1M", None), (None, None)]
)
def test_context_tokens_are_never_guessed(value, expected):
    assert capabilities_of(SimpleNamespace(context_tokens=value)).context_tokens == expected


def test_the_brain_reads_them_from_one_place():
    from skydive.agent import Brain
    from skydive.control.executor import Executor
    from skydive.control.quartz import DryRunBackend
    from skydive.perception.frame_ring import FrameRing
    from skydive.policy.gate import SafetyGate
    from skydive.system.clock import SessionClock

    clock = SessionClock()
    provider = build("deepseek")
    brain = Brain(
        provider=provider,
        decider=None,
        ring=FrameRing(),
        executor=Executor(DryRunBackend(), clock),
        gate=SafetyGate(None),
        clock=clock,
    )
    assert brain.caps == capabilities_of(provider) and brain.space == brain.caps.coordinate_space
