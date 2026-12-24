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


DOCUMENT = dict(role="AXTextArea", title="Untitled")
LINES = 'press cmd+n\ntype "one two"\npress return\ntype "three four"\ndone "x"\n'


def count_risk_calls(monkeypatch):
    from skydive.models.deciders import fake

    seen: list[str] = []
    decide = fake.FakeDecider.decide

    async def counted(self, questions, *a, text="", **kw):
        if any(q.name == "risk" for q in questions):
            seen.append(text.split("\n", 1)[0])
        return await decide(self, questions, *a, text=text, **kw)

    monkeypatch.setattr(fake.FakeDecider, "decide", counted)
    return seen


def test_lines_typed_into_a_document_wait_and_ask_nothing_more(monkeypatch):
    # Seen live: three lines for a new TextEdit document took 5 s each. Each
    # piece after the first was "focus unknown" (typing counted as moving
    # focus, and the client sends no new report while focus stays put), so it
    # waited for a report and the checker was called a second time. Typing in
    # a text field keeps focus there, a Return in a text area too, and a
    # re-check on a reported text field keeps the first risk score.
    lag(monkeypatch)
    calls = count_risk_calls(monkeypatch)

    async def report(ws, c, ran):
        if c["line"] == "press cmd+n":
            await asyncio.sleep(0.4)  # as the real client: one read, about 0.4 s later
            await send(ws, "client.state", **STATE, ax_focus=dict(DOCUMENT, after_cmd=c["cmd_id"]))

    ran, asked = run(monkeypatch, [], [LINES], on_cmd=report, focus=dict(role="AXWindow"), step_done=1.0)
    assert asked == []
    assert ran[:4] == ["press cmd+n", 'type "one two"', "press return", 'type "three four"']
    for line in ("press return", 'type "one two"', 'type "three four"'):
        assert calls.count(f"Proposed action: {line}") == 1, calls


def test_a_return_on_a_reported_single_line_field_still_waits_for_a_new_report(monkeypatch):
    # A Return in a one-line field submits it, and the page may move focus:
    # the next line is not judged on the field's old report.
    lag(monkeypatch)
    monkeypatch.setattr("skydive.gateway.wire.FOCUS_WAIT_S", 0.3)

    async def report(ws, c, ran):
        if c["line"] == "press cmd+l":
            await asyncio.sleep(0.4)
            await send(ws, "client.state", **STATE, ax_focus=dict(ADDRESS, after_cmd=c["cmd_id"]))

    script = 'press cmd+l\ntype "amazon.com"\npress return\ntype "white socks"\ndone "x"\n'
    ran, asked = run(monkeypatch, [], [script], on_cmd=report, focus=dict(role="AXWindow"), step_done=1.0)
    assert "press return" in ran
    assert asked and asked[0].startswith('type "white socks"')
