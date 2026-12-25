"""One tab per task: a task's second web link carries `same_tab`, so the macOS
client shows it in the tab the first link opened instead of a new one (asked
for after live tests left a tab behind for every page a task visited).

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio

from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client

from skydive.gateway.wire import is_web_link
from skydive.models.deciders.fake import FakeDecider


def run(monkeypatch, turns, mode="background", fail=()):
    as_brain_host(monkeypatch, "macos")
    seen, items = [], []
    planner(monkeypatch, turns, seen)
    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda *_: FakeDecider({"step_done": 0.95}))

    async def request(key, kind, timeout, *, cmds):
        items.append(cmds[0])
        if cmds[0]["line"] in fail:
            return {"ok": False, "error": "open_not_found"}
        return {"ok": True}

    async def go():
        async with client(mode, platform="macos") as (_, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.app_response_timeout_s = 0.01
            monkeypatch.setattr(s, "request", request)
            return await s.brain(planning=True).run("compare two pages")

    result = asyncio.run(go())
    return result, {i["line"]: i.get("same_tab") for i in items if i["line"].startswith("open")}


def test_the_second_link_of_a_task_goes_to_the_first_links_tab(monkeypatch):
    result, tabs = run(
        monkeypatch,
        [
            [
                'open "https://example.com/a"',
                'open "example.org/b"',
                'open "Safari"',
                'open "https://example.net/c"',
                'done "compared"',
            ]
        ],
    )
    assert result.status == "done", result.error
    assert tabs == {
        'open "https://example.com/a"': None,  # the task's first link: a new tab
        'open "example.org/b"': True,
        'open "Safari"': None,  # an app is never a tab
        'open "https://example.net/c"': True,
    }


def test_a_link_that_did_not_open_leaves_no_tab_to_reuse(monkeypatch):
    _, tabs = run(
        monkeypatch,
        [['open "https://example.com/a"'], ['open "https://example.com/b"', 'done "opened"']],
        fail=('open "https://example.com/a"',),
    )
    assert tabs['open "https://example.com/b"'] is None


def test_each_task_starts_with_a_new_tab(monkeypatch):
    # A new brain per task: the first task's link is not the second task's tab.
    _, first = run(monkeypatch, [['open "https://example.com/a"', 'done "opened"']])
    _, second = run(monkeypatch, [['open "https://example.com/b"', 'done "opened"']])
    assert first == {'open "https://example.com/a"': None}
    assert second == {'open "https://example.com/b"': None}


def test_dry_run_never_asks_for_the_same_tab(monkeypatch):
    _, tabs = run(
        monkeypatch,
        [['open "https://example.com/a"', 'open "https://example.com/b"', 'done "opened"']],
        mode="dry-run",
    )
    assert set(tabs.values()) == {None}


def test_what_counts_as_a_web_link():
    assert is_web_link("https://www.amazon.com/s?k=white+socks")
    assert is_web_link(" github.com ")
    assert is_web_link("http://example.com")
    assert not is_web_link("mailto:someone@example.com")
    assert not is_web_link("Safari")
    assert not is_web_link("zoom.us")
    assert not is_web_link("Downloads")
    assert not is_web_link(None)
