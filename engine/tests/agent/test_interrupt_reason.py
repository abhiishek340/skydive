"""B-P7: the engine's own interrupts are not reported as the user's.

The stale-plan watch ("needs_replan") and a client rejection ("command
rejected") interrupt the turn and give the model their own reason. The loop
then also told the model "The user interrupted" and waited for the user to
be idle, though the user had done nothing.
"""

import asyncio

import pytest
from test_brain import make

USER_SAID = "The user interrupted"


def run(reason, user_idle):
    brain, provider, _, _ = make(['type "a"\nwait 50\n', 'done "ok"\n'], early_done_threshold=None)
    brain.user_idle = user_idle
    stream = provider.stream

    async def interrupting(*a, **kw):
        async for chunk in stream(*a, **kw):
            yield chunk
            if len(provider.calls) == 1 and "\n" in chunk:
                brain.interrupt(reason)

    provider.stream = interrupting
    result = asyncio.run(asyncio.wait_for(brain.run("type a"), 5))
    return result, provider.calls[1]["messages"][1].content


@pytest.mark.parametrize("reason", ["user input", "user key", "user mouse"])
def test_a_user_interrupt_is_reported_as_the_users(reason):
    result, second = run(reason, user_idle=lambda: 2.0)
    assert result.status == "done" and USER_SAID in second


@pytest.mark.parametrize("reason", ["needs_replan", "command rejected"])
def test_the_engines_own_interrupt_is_not_the_users_and_does_not_wait_for_idle(reason):
    # The user keeps typing: a user interrupt would wait for idle forever.
    result, second = run(reason, user_idle=lambda: 0.0)
    assert result.status == "done" and USER_SAID not in second
