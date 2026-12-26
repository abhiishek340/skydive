"""A note typed with blank lines asks once for its Return, not once per line break.

Seen live (2026-12-26, the film's trust take): `type "\\n\\nPack light ..."` into
a mail body was split into Return, Return, text. The Return scored 0.75, the
user said "Yes" to the first, and the second asked again 10 ms later and timed
out. An approval now covers the same key from the same typed line, while only
pieces of that line ran since. A refusal, another line, a key that can move
focus, or a new turn asks again.
"""

import asyncio

from skydive.control.grammar import LineParser
from skydive.models.deciders.fake import FakeDecider
from skydive.policy.gate import SafetyGate


class ReturnRisky(FakeDecider):
    """Scores a Return 0.75 (above the 0.6 threshold) and everything else 0."""

    async def decide(self, questions, *, text="", images=(), state=None):
        self.answers = {"risk": 0.75 if "Proposed action: press return" in text else 0.0}
        return await super().decide(questions, text=text, images=images, state=state)


def pieces(*lines):
    p = LineParser(split_enter=True)
    out = []
    for line in lines:
        out.extend(p.feed(line + "\n"))
    return out


async def _run(cmds, answer=True):
    asked = []

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        return answer

    g = SafetyGate(ReturnRisky(), live=True, confirm=confirm, confirmations=True, platform="macos")
    verdicts = [await g.finalize(c, await g.assess(c, None, "")) for c in cmds]
    return asked, verdicts


def run(cmds, answer=True):
    return asyncio.run(_run(cmds, answer))


def test_blank_lines_ask_once():
    cmds = pieces('type "\\n\\nPack light, we\'re going to Lisbon."')
    assert [c.raw for c in cmds][:2] == ["press return", "press return"]
    asked, verdicts = run(cmds)
    assert asked.count("press return") == 1
    returns = [v for c, v in zip(cmds, verdicts) if c.raw == "press return"]
    assert [v.action for v in returns] == ["allow", "allow"]
    assert "same typed line" in returns[1].reason


def test_a_refusal_is_not_carried():
    asked, verdicts = run(pieces('type "\\n\\nnote"'), answer=False)
    assert asked.count("press return") == 2
    assert all(v.action == "deny" for v in verdicts if v.reason.startswith("risk"))


def test_another_line_asks_again():
    asked, _ = run(pieces('type "one\\ntwo"', 'type "three\\nfour"'))
    assert asked.count("press return") == 2


def test_a_tab_between_asks_again():
    # The Tab may move focus to another element: the next Return lands elsewhere.
    asked, _ = run(pieces('type "a\\nb\\tc\\nd"'))
    assert asked.count("press return") == 2


def test_a_new_turn_asks_again():
    first = pieces('type "\\nx"')
    second = pieces('type "\\nx"')  # the same line in the next turn starts its own count
    asked, _ = run(first + second)
    assert asked.count("press return") == 2
