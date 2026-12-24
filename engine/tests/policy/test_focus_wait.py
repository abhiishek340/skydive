"""Seen live: Cmd+L, typing a URL and Return in Chrome asked "SkyDive cannot
tell what has focus" every time, because the Return was judged before the
client's focus report came. A Return asked about only for unknown focus now
waits briefly for that report and is judged again."""

import asyncio

from test_gate_round3 import STATE, lag, run
from test_server import send

ADDRESS = dict(role="AXTextField", title="Address and search bar")
SCRIPT = 'press cmd+l\ntype "amazon.com"\npress return\ndone "x"\n'


def test_a_return_right_after_cmd_l_waits_for_the_focus_report(monkeypatch):
    lag(monkeypatch)

    async def report(ws, c, ran):
        if c["line"] == 'type "amazon.com"':
            await asyncio.sleep(0.3)  # the client reads focus after each line it ran
            await send(ws, "client.state", **STATE, ax_focus=dict(ADDRESS, after_cmd=c["cmd_id"]))

    ran, asked = run(monkeypatch, [], [SCRIPT], on_cmd=report, focus=dict(role="AXWindow"), step_done=1.0)
    assert asked == [] and "press return" in ran


def test_with_no_focus_report_the_return_still_asks(monkeypatch):
    lag(monkeypatch)
    monkeypatch.setattr("skydive.gateway.wire.FOCUS_WAIT_S", 0.3)
    ran, asked = run(monkeypatch, [], [SCRIPT], focus=dict(role="AXWindow"), step_done=1.0)
    assert asked and asked[0].startswith("press return") and "press return" not in ran


def test_a_report_of_a_button_still_asks(monkeypatch):
    # The report came, and Return would press a button: the wait never turns
    # a real question into a yes.
    lag(monkeypatch)

    async def report(ws, c, ran):
        if c["line"] == 'type "amazon.com"':
            await asyncio.sleep(0.2)
            await send(
                ws, "client.state", **STATE, ax_focus=dict(role="AXButton", title="Delete", after_cmd=c["cmd_id"])
            )

    ran, asked = run(monkeypatch, [], [SCRIPT], on_cmd=report, focus=dict(role="AXWindow"), step_done=1.0)
    assert asked and asked[0].startswith("press return") and "press return" not in ran


def test_one_early_report_tagged_after_the_typing_counts_as_the_real_client_sends_it(monkeypatch):
    # The macOS client reads focus every 0.5 s and sends a report only when it
    # changed: the read after the typing comes once, about 0.4 s later, before
    # FOCUS_REPORT_LAG_S. Seen live: the Return asked anyway.
    async def report(ws, c, ran):
        if c["line"] == 'type "amazon.com"':
            await asyncio.sleep(0.4)
            await send(ws, "client.state", **STATE, ax_focus=dict(ADDRESS, after_cmd=c["cmd_id"]))

    ran, asked = run(monkeypatch, [], [SCRIPT], on_cmd=report, focus=dict(role="AXWindow"), step_done=1.0)
    assert asked == [] and "press return" in ran
