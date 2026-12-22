"""Live mode runs a turn's tool calls side by side. A `check` the model sends
with an `act` in the same turn ("click the second result", then "is it
opened?") used to answer from the screen before the click ran. It now waits
for the acts already running. Offline: local session, fake live backend."""

import asyncio

from test_live import local_session


def test_a_check_sent_with_an_act_sees_the_screen_after_it():
    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        order: list[str] = []
        real_act = s.live_act

        async def slow_act(lines):
            await asyncio.sleep(0.2)  # the click and its acknowledgement take a moment
            out = await real_act(lines)
            order.append("act")
            return out

        s.live_act = slow_act

        async def check():
            result = await agent.tool_check("Is the second result opened?")
            order.append("check")
            return result

        # As the agent starts a turn's calls: one task each, in the model's order.
        act = asyncio.create_task(agent.tool_act(['click @"second result"']))
        checked = asyncio.create_task(check())
        acted, _ = await asyncio.gather(act, checked)
        await s.live_stop()
        return order, acted

    order, acted = asyncio.run(run())
    assert acted["ok"], acted
    assert order == ["act", "check"]
