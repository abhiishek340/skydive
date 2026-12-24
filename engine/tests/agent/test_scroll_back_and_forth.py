"""Scrolling up and down turn after turn is noticed. Seen live in Finder: asked
whether Calculator and TextEdit were in Applications, the model scrolled to
the top, then the bottom, then the top again, for seven turns, keeping no
note of what it had already seen. After four turns of alternating scrolls it
is told, once, to note what it found and answer."""

import asyncio

from test_brain import make

HINT = "scrolled back and forth"


def prompts(provider):
    out = []
    for c in provider.calls:
        content = c["messages"][1].content
        out.append(
            content if isinstance(content, str) else " ".join(b.get("text", "") for b in content if isinstance(b, dict))
        )
    return out


def run(turns):
    brain, provider, _, _ = make([t + "\n" for t in turns], max_turns=len(turns), early_done_threshold=None)
    asyncio.run(brain.run("is Calculator in Applications?"))
    return prompts(provider)


def test_four_turns_of_alternating_scrolls_get_one_hint():
    seen = run(
        [
            "scroll 700 330 0 3000",
            "scroll 700 330 0 -3000",
            "scroll 700 330 0 3000",
            "scroll 700 330 0 -5000",
            "scroll 700 330 0 3000",
            "scroll 700 330 0 -3000",
            'done "x"',
        ]
    )
    with_hint = [i for i, p in enumerate(seen) if HINT in p]
    assert with_hint == [4], with_hint  # the turn after the fourth alternating scroll, and only then


def test_scrolling_one_way_is_progress():
    seen = run(["scroll 700 330 0 500"] * 5 + ['done "x"'])
    assert not any(HINT in p for p in seen)


def test_a_turn_without_a_scroll_breaks_the_streak():
    seen = run(
        [
            "scroll 700 330 0 3000",
            "scroll 700 330 0 -3000",
            "click 10 10",
            "scroll 700 330 0 3000",
            "scroll 700 330 0 -3000",
            'done "x"',
        ]
    )
    assert not any(HINT in p for p in seen)
