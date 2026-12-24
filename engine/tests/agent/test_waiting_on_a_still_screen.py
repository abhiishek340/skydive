"""Waiting turn after turn on a screen that does not change is noticed. Seen
live on Google Flights: after one click the model wrote `wait 5000` for five
turns while Chrome's element list stayed the same; the results were already
there. After two wait-only turns with no change it is told, once, that
nothing is loading and to act on what is shown."""

import asyncio

from test_brain import make

HINT = "nothing is loading"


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
    asyncio.run(brain.run("find the cheapest flight"))
    return prompts(provider)


def test_two_wait_only_turns_on_a_still_screen_get_one_hint():
    seen = run(["wait 10", "wait 10", "wait 10", "wait 10", 'done "x"'])
    assert [HINT in p for p in seen] == [False, False, True, False, False], seen


def test_an_action_between_waits_starts_the_count_again():
    seen = run(["wait 10", "click 10 10", "wait 10", "click 20 20", 'done "x"'])
    assert not any(HINT in p for p in seen)
