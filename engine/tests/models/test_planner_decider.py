"""D-012: with only the planner's key set (an Anthropic key, say), the
default safety checker falls back to the planner's own model, so Drive works
and the after-task screen check answers. Before: the default decider
(openai:gpt-6-luna) had no key, the brain used the offline 'local' checker,
Drive was refused and every Background task ended unverified.

No network: provider objects are built, never called."""

import pytest

from skydive.interfaces.commands.serve import serve_notes
from skydive.models.deciders import get_decider
from skydive.policy.gate import decider_sees_screen
from skydive.system.config import DEFAULT_DECIDER, DEFAULT_KEY_ENVS, Config
from skydive.system.keys import usable_decider

HAIKU = "anthropic:claude-haiku-5-5"


@pytest.fixture(autouse=True)
def _no_keys(monkeypatch):
    for names in DEFAULT_KEY_ENVS.values():
        for name in names:
            monkeypatch.delenv(name, raising=False)


def test_the_default_decider_without_its_key_uses_the_planners_model(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = Config(provider=HAIKU)
    assert cfg.decider == DEFAULT_DECIDER
    spec = usable_decider(cfg)
    assert spec == f"structured:{HAIKU}"
    decider = get_decider(spec, cfg)
    assert decider_sees_screen(decider)  # Drive is no longer refused (D-012)
    assert decider.provider.name == HAIKU  # the structured decider reports its tokens under this name


def test_the_default_decider_with_its_key_is_kept(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    assert usable_decider(Config(provider=HAIKU)) == DEFAULT_DECIDER


@pytest.mark.parametrize("decider", ["structured:openrouter:google/gemini-3.1-flash-lite", "jev", "local"])
def test_an_explicitly_chosen_decider_is_never_swapped_for_the_planner(monkeypatch, decider):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = Config(provider=HAIKU, decider=decider)
    assert usable_decider(cfg) == "local"
    assert usable_decider(Config(provider=HAIKU), decider) == "local"  # passed in, not the default


def test_a_planner_without_its_key_falls_back_to_local():
    assert usable_decider(Config(provider=HAIKU)) == "local"


@pytest.mark.parametrize("planner", ["fake:demo", "fake:scripted", "ollama:llava", "chatgpt:", "codex:"])
def test_a_planner_that_needs_no_key_is_not_used_as_the_checker(planner):
    # Scripted fakes replay lines, local servers may run a text-only model,
    # and the ChatGPT plan signs in by itself: none is the keyed vision model
    # this fallback is for.
    assert usable_decider(Config(provider=planner)) == "local"


def test_a_planner_that_takes_no_images_falls_back_to_local(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    class TextOnly:
        name = HAIKU
        supports_images = False

    monkeypatch.setattr("skydive.models.providers.get_provider", lambda spec, cfg=None: TextOnly())
    assert usable_decider(Config(provider=HAIKU)) == "local"


def test_an_unknown_planner_falls_back_to_local():
    assert usable_decider(Config(provider="opnai:gpt-x")) == "local"


def test_serve_says_the_checker_is_the_planners_model(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    cfg = Config(provider=HAIKU, stt="whisper-local")
    notes = serve_notes(cfg)
    assert cfg.decider == f"structured:{HAIKU}"
    assert notes[0] == (f"safety checker: using structured:{HAIKU} (the planner's model): {DEFAULT_DECIDER} has no key")
    assert not any("offline" in n for n in notes)


def test_serve_still_uses_local_without_a_usable_planner():
    cfg = Config(provider="fake:demo", stt="whisper-local")
    notes = serve_notes(cfg)
    assert cfg.decider == "local" and "offline 'local' checker" in notes[0]


def test_doctor_says_which_checker_runs(monkeypatch):
    from skydive.interfaces.commands.doctor import doctor_notes

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    note = doctor_notes(Config(provider=HAIKU))[0]
    assert f"structured:{HAIKU}" in note and "offline" not in note
    assert "offline 'local' checker" in doctor_notes(Config(provider="fake:demo"))[0]
