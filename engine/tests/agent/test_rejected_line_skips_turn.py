"""A line the parser rejects ends what that turn may do.

Before, a rejected line was skipped and the lines after it still ran: with
`click 99999 1` rejected, the `type` and `press return` that followed went to
whatever had focus, and the turn's `done` was accepted. Now the rest of the
turn is skipped (a `release` still runs, so nothing stays held), and the turn
can neither finish nor ask: the planner gets the rejection and plans again.

Adapted from the tests of upstream PR #289 by @Theskr142.
"""

import asyncio

import pytest
from test_brain import _clicks, make


@pytest.mark.parametrize("target", ["click 99999 1", "focus #42", 'type "cut off'])
@pytest.mark.parametrize("chunk", [3, 1000])  # across chunks and in a single chunk
def test_rejected_target_skips_typing_return_and_done_until_a_new_plan(target, chunk):
    scripts = [f'{target}\ntype "wrong field"\npress return\ndone "wrong"', 'done "corrected"\n']
    brain, provider, backend, _ = make(scripts)
    provider.chunk = chunk
    result = asyncio.run(brain.run("fill the field"))
    assert backend.posted == []
    assert result.status == "done" and result.summary == "corrected"
    assert result.turns == 2 and result.commands == 1
    assert "rejected" in provider.calls[1]["messages"][1].content


def test_rejection_preserves_earlier_actions_and_allows_release():
    scripts = [
        'hold shift\nclick 99999 1\npress return\nrelease shift\ndone "wrong"\nrelease all\n',
        'release shift\ntype "corrected"\ndone "ok"\n',
    ]
    brain, provider, backend, _ = make(scripts, dry_run=False, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("fill the field"))
    assert result.status == "done" and result.summary == "ok" and result.turns == 2
    # The release in the rejected reply still runs; the corrected plan's
    # release then has nothing to let go.
    first = [t.command for t in result.timings if t.turn == 1]
    assert first in (["hold shift"], ["hold shift", "release shift"])
    assert [t.command for t in result.timings if t.turn == 2] == ["release shift", 'type "corrected"', 'done "ok"']
    assert [(e.kind, e.key) for e in backend.posted] == [("key_down", "shift"), ("key_up", "shift"), ("unicode", None)]
    assert backend.posted[-1].text == "corrected"
    assert brain.executor.held.describe() == "none"
    assert "rejected" in provider.calls[1]["messages"][1].content


@pytest.mark.parametrize("guide", [False, True])
def test_narration_before_a_rejected_target_is_not_a_finished_answer(guide):
    scripts = ['say "Looking now"\npoint 99999 1\n', 'say "Here it is"\npoint 5 5\ndone "found"\n']
    brain, provider, *_ = make(scripts, guide=guide)
    result = asyncio.run(brain.run("show me the field"))
    assert result.status == "done" and result.summary == "found" and result.turns == 2
    assert "rejected" in provider.calls[1]["messages"][1].content


def test_valid_prefix_of_a_rejected_plan_still_counts_for_repeat_detection():
    script = 'click 5 5\nclick 99999 1\ntype "wrong"\ndone "wrong"\n'
    brain, _, backend, _ = make([script] * 5, dry_run=False, max_turns=5, app_response_timeout_s=0.01)
    result = asyncio.run(brain.run("fill the field"))
    assert result.status == "stuck" and result.turns == 3
    assert _clicks(backend) == 2
    assert not any(e.kind == "unicode" for e in backend.posted)
