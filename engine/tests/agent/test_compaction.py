"""Long tasks stay inside the model's context window (T8.6, upstream #136)."""

import asyncio
import time

import pytest
from test_brain import DISPLAY, make

from skydive.agent import BrainConfig
from skydive.agent.compaction import (
    CONFIRMED_SHOWN,
    MAX_EARLIER_NOTES,
    Budget,
    earlier_notes,
    estimate_tokens,
    progress_line,
)
from skydive.agent.prompts import build_context
from skydive.models import catalog
from skydive.system.config import Config, ConfigError, load_config
from skydive.system.types import Frame


def test_the_estimate_counts_text_and_images():
    assert estimate_tokens(400) == 100
    assert estimate_tokens(0, [Frame(b"", 1500, 500, 0.0)]) == 1000
    assert estimate_tokens(1, [Frame(b"", 10, 10, 0.0)] * 2) == 1 + 2


def test_older_steps_fold_into_one_progress_line():
    older = [
        'open "Mail" (ok)',
        'type "my secret reply" (ok)',
        "click 10 10 (denied: risk 0.80 >= 0.6 (not confirmed))",
        'type "another secret" (error: field gone)',
        "press return (skipped: interrupted)",
        'open "Mail" (ok)',
    ]
    line = progress_line(older)
    assert line.startswith("Earlier steps (1-6, summarized): 3 ran, 1 denied, 1 skipped, 1 failed")
    assert 'opened "Mail"' in line and line.count('"Mail"') == 1
    assert "last problem: press return (skipped: interrupted)" in line
    assert "secret" not in progress_line(older[:4])  # typed text is masked
    assert progress_line([]) == ""


def test_older_notes_are_kept_newest_first_and_capped():
    notes = [f"note {i}" for i in range(9)]
    line = earlier_notes(notes)
    assert line == "Earlier notes (newest first): note 3 | note 2 | note 1 | note 0"
    assert earlier_notes(notes[:5]) == ""
    long = ["x" * 400 for _ in range(8)]
    capped = earlier_notes(long)
    assert len(capped) < MAX_EARLIER_NOTES + 100 and "older not shown" in capped


def test_the_context_summarizes_instead_of_forgetting():
    frame = Frame(b"", 1280, 831, 0.0, display=DISPLAY)
    confirmed = [f"click {i} {i} (ok)" for i in range(30)]
    notes = [f"fact {i}" for i in range(8)]
    text = build_context(
        task="t",
        frame=frame,
        turn=9,
        max_turns=40,
        held="none",
        confirmed=confirmed,
        feedback=[],
        notes=notes,
        tasks_summary="#1 [active] t",
    )
    assert "Earlier steps (1-18, summarized): 18 ran" in text
    assert "click 17 17 (ok)" not in text.split("Confirmed commands: ")[1]
    assert "click 18 18 (ok)" in text and "click 29 29 (ok)" in text
    assert "fact 0" in text and "fact 7" in text  # every note survives
    assert "#1 [active] t" in text  # and the task list
    short = build_context(
        task="t", frame=frame, turn=1, max_turns=40, held="none", confirmed=confirmed[:5], feedback=[]
    )
    assert "Earlier steps" not in short


def test_the_budget_sheds_in_order_and_stops():
    b = Budget(frames=3, element_budget=80)
    steps = []
    while (b := b.shrunk()) is not None:
        steps.append(b.steps[-1])
        last = b
    assert steps == [
        "history frames dropped",
        "element rows cut to 40",
        "element rows cut to 20",
        "fewer confirmed lines and feedback",
    ]
    assert (last.frames, last.element_budget, last.confirmed, last.feedback) == (1, 20, CONFIRMED_SHOWN // 2, 3)
    assert Budget(frames=1, element_budget=0).shrunk().element_budget == 40


def brain_with_frames(window, **cfg):
    brain, provider, _, _ = make(['done "ok"\n'], frames_per_turn=3, context_tokens=window, **cfg)
    for i in range(2):
        brain.ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, brain.clock.now() + i + 1, display=DISPLAY))
    brain.events = []
    orig = brain._log

    def log(type_, **fields):
        brain.events.append({"type": type_, **fields})
        orig(type_, **fields)

    brain._log = log
    return brain, provider


def test_past_the_threshold_the_prompt_sheds_frames_and_logs_it():
    brain, provider = brain_with_frames(None)
    asyncio.run(brain.run("t"))
    assert provider.calls[0]["images"] == 3
    turn = [e for e in brain.events if e["type"] == "turn"][0]
    assert turn["context_window"] is None and turn["compacted"] == [] and turn["prompt_estimate"] > 3 * 1400

    brain, provider = brain_with_frames(6000)
    asyncio.run(brain.run("t"))
    assert provider.calls[0]["images"] == 1
    turn = [e for e in brain.events if e["type"] == "turn"][0]
    assert turn["compacted"][0] == "history frames dropped" and turn["context_window"] == 6000
    steps = [e for e in brain.events if e["type"] == "compaction"]
    assert steps and steps[0]["estimate"] > 0.7 * 6000


def test_the_adapters_window_counts_when_the_config_names_none():
    brain, provider = brain_with_frames(None)
    brain.caps = brain.caps.__class__(**{**brain.caps.__dict__, "context_tokens": 6000})
    asyncio.run(brain.run("t"))
    assert provider.calls[0]["images"] == 1


def test_the_window_comes_from_the_config_or_the_cached_catalog(tmp_path):
    cfg = Config(data_dir=str(tmp_path), provider="openrouter:vendor/model-a")
    assert BrainConfig.for_mode(cfg, "drive").context_tokens is None  # no cache: unknown, nothing fetched
    models = [catalog.Model("vendor/model-a", "A", True, True, context=128_000)]
    catalog._write_cache(catalog.cache_path(cfg, "openrouter"), time.time(), models)
    assert catalog.context_for("openrouter:vendor/model-a", cfg) == 128_000
    assert catalog.context_for("openrouter:vendor/other", cfg) is None
    assert catalog.context_for("openai:gpt", cfg) is None
    assert BrainConfig.for_mode(cfg, "drive").context_tokens == 128_000
    cfg.context_tokens = 32_000
    assert BrainConfig.for_mode(cfg, "drive").context_tokens == 32_000


@pytest.mark.parametrize("line", ["compact_at = 0", "compact_at = 1.5", "context_tokens = -1"])
def test_the_settings_are_checked(tmp_path, line):
    path = tmp_path / "c.toml"
    path.write_text(line + "\n")
    with pytest.raises(ConfigError):
        load_config(path)


def test_the_calibration_is_the_reported_size_over_the_estimate_clamped():
    from skydive.agent.compaction import MAX_RATIO, MIN_RATIO, calibration

    assert calibration(500, 1000) == 0.5
    assert calibration(1, 1000) == MIN_RATIO and calibration(10**9, 1000) == MAX_RATIO
    assert calibration(None, 1000) is None and calibration(0, 1000) is None
    assert calibration(True, 1000) is None and calibration(500, 0) is None


def test_a_reported_size_calibrates_the_next_turns_estimate():
    """P-18: the first turn sheds frames on the rough estimate; the provider
    reports a smaller real size, so the second turn keeps all three."""
    brain, provider = brain_with_frames(6000)
    provider.scripts = ["wait 10\n", 'done "ok"\n']
    stream = provider.stream

    async def reporting(*args, **kwargs):
        async for chunk in stream(*args, **kwargs):
            yield chunk
        provider.timing.input_tokens = 900  # what the vendor counted for turn 1's prompt

    provider.stream = reporting
    asyncio.run(brain.run("t"))
    turns = [e for e in brain.events if e["type"] == "turn"]
    assert len(turns) >= 2
    assert turns[0]["compacted"] and provider.calls[0]["images"] == 1
    assert brain.token_ratio[provider.name] < 1
    assert turns[1]["compacted"] == [] and provider.calls[1]["images"] == 3
    assert turns[1]["prompt_calibrated"] < turns[1]["prompt_estimate"]
