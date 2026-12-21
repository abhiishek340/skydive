"""A takeover or a stop while a line waits for its safety check: the line
never runs, and no obsolete confirmation opens.

The dispatcher checked for a takeover only before the gate. The gate can
take a while (a remote decider, then a confirmation the user answers), and
a line that was still waiting when the user took over ran afterwards
anyway, against a screen the user had already changed.

Based on upstream PR #327 by @Theskr142 (idea only: that PR builds on
upstream code SkyDive does not have).
"""

import asyncio

from test_brain import make

from skydive.models.deciders.fake import FakeDecider

LINE = 'type "the quarterly numbers"\n'


def run(brain, during=None, after_s=0.05):
    async def go():
        task = asyncio.create_task(brain.run("write the numbers"))
        if during is not None:
            await asyncio.sleep(after_s)
            during()
        return await task

    return asyncio.run(go())


def risky_brain(**cfg):
    # A slow decider that calls the line risky: the gate asks the user.
    brain, provider, backend, _ = make(
        [LINE + 'done "typed"\n', 'done "typed"\n'],
        decider=FakeDecider({"risk": 4, "step_done": 0.9}, delay_s=0.2),
        dry_run=False,
        app_response_timeout_s=0.01,
        early_done_threshold=None,
        **cfg,
    )
    asked = []

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        return True

    brain.gate.confirm = confirm
    brain.gate.live = True  # the gate asks only when it acts for real
    return brain, provider, backend, asked


def test_a_takeover_during_the_check_skips_the_line_and_its_prompt():
    brain, _, backend, asked = risky_brain()
    run(brain, during=brain.interrupt)
    assert asked == []
    assert not any(e.kind == "unicode" for e in backend.posted)
    assert any("skipped: interrupted" in c for c in brain.confirmed)


def test_a_stop_while_the_prompt_is_open_skips_the_line():
    brain, _, backend, asked = risky_brain()

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        brain.killswitch.trigger("Esc twice")  # the user stops while the prompt is open
        return True

    brain.gate.confirm = confirm
    result = run(brain)
    assert asked == [LINE.strip()]
    assert not any(e.kind == "unicode" for e in backend.posted)
    assert result.status == "stopped"


def test_without_a_takeover_the_approved_line_runs_once():
    brain, _, backend, asked = risky_brain()
    result = run(brain)
    assert asked == [LINE.strip()]
    assert "".join(e.text for e in backend.posted if e.kind == "unicode") == "the quarterly numbers"
    assert result.status == "done"


def test_over_the_wire_the_check_closes_as_interrupted_and_nothing_is_sent(monkeypatch):
    """The brain's own interrupt (a rejected earlier line, for example) while
    a line waits for its check: the client's pending check is closed (outcome
    block, reason interrupted) and the line never reaches it as a command.
    A user takeover over the wire stops the whole job instead."""
    import json

    from test_server import client, send, until

    from skydive.gateway.session import Session
    from skydive.models.providers.fake import FakeProvider

    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: FakeProvider(script=[LINE]))
    monkeypatch.setattr(
        "skydive.gateway.session.get_decider", lambda *_: FakeDecider({"risk": 0, "step_done": 0.9}, delay_s=0.3)
    )
    brains = []
    make_brain = Session.brain

    def brain(self, *a, **kw):
        b = make_brain(self, *a, **kw)
        brains.append(b)
        return b

    monkeypatch.setattr(Session, "brain", brain)

    async def go():
        async with client() as (ws, s):
            await send(ws, "input.text.append", text="write the numbers")
            started = await until(ws, "computer.safety.started")
            brains[-1].interrupt("command rejected")
            finished = await until(ws, "computer.safety.finished", cmd_id=started["cmd_id"])
            assert finished["outcome"] == "block" and finished["reason"] == "interrupted"
            sent = []  # the next turn plans again and may send its own line, under a new id
            try:
                async with asyncio.timeout(0.5):
                    while True:
                        event = json.loads(await ws.recv())
                        if event["type"] == "computer.commands":
                            sent += [c["cmd_id"] for c in event["data"]["cmds"]]
            except TimeoutError:
                pass
            assert started["cmd_id"] not in sent

    asyncio.run(go())
