"""Critical user journeys over the real wire, the parts the Rust client core
cannot drive (native/core/tests/journeys.rs has the rest): History receipts,
confirmations as History records them, and Live mode with the fake live
backend. The brain is the real Hub on a loopback port with the session
handshake; the client speaks spec/skydive-protocol.v1.json and every frame,
both ways, is validated against it (support/protocol_client.py). The scripted
planner and the scripted live model need no network and no key.
"""

from __future__ import annotations

import array
import asyncio
import math

import pytest
from protocol_client import brain, session

from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config

# The fixture app's accessibility tree (a search field, a Search button, results).
FIXTURE = [
    dict(role="AXStaticText", value="Fixture", x=907, y=526, w=54, h=20),
    dict(role="AXTextField", placeholder="Search", id="search-field", x=907, y=558, w=259, h=20),
    dict(role="AXButton", label="Search", id="search-button", x=1172, y=558, w=57, h=20),
    dict(role="AXStaticText", id="result-label", value="Results for Jev", x=907, y=590, w=120, h=15),
    dict(role="AXButton", title="Jev result 1", id="result-1", x=907, y=612, w=90, h=16),
    dict(role="AXButton", title="Jev result 2", id="result-2", x=907, y=632, w=90, h=16),
    dict(role="AXButton", title="Jev result 3", id="result-3", x=907, y=652, w=90, h=16),
]


@pytest.fixture
def script(tmp_path, monkeypatch):
    """Point the scripted planner at a reply file (one reply per turn, `---` between)."""

    def write(text: str) -> None:
        path = tmp_path / "script.txt"
        path.write_text(text, encoding="utf-8")
        monkeypatch.setenv("SKYDIVE_FAKE_SCRIPT_FILE", str(path))

    return write


def config(tmp_path, **kw) -> Config:
    return Config(
        **{"provider": "fake:scripted", "decider": "fake", "stt": "fake:search", "data_dir": str(tmp_path), **kw}
    )


async def receipt(c, task_id) -> dict:
    """The task's receipt for History. It comes after the task.updated that
    ends the task (spec TaskReceipt), so `ended` never reads past it."""
    return (await c.until("task.receipt", task_id=task_id))["receipt"]


async def ended(c, title: str) -> dict:
    """Read until the task titled `title` is done or stopped; returns it."""
    while True:
        t = await c.until("task.updated", title=title)
        if t["state"] in ("done", "stopped"):
            return t


# ------------------------------------------------------------------ receipts


def test_typed_request_ends_done_and_history_gets_a_receipt(tmp_path, script):
    """Typed request -> planned lines -> each acknowledged -> done, then a
    receipt for History that says what ran, with the typed text masked."""
    script('click 640 400\ntype "my private note"\ndone "typed the note"\n')

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(url, token, capabilities=["receipts"]) as c:
                await c.send("input.text.append", text="fill in my note")
                await c.until("task.updated", title="fill in my note", state="active")
                t = await ended(c, "fill in my note")
                got = await receipt(c, t["task_id"])
                await c.until("computer.label.updated", label="Listening")
                return c, t, got

    c, t, got = asyncio.run(run())
    # A dry run says nothing was done, and what it planned.
    assert t["state"] == "done" and t["ending"] == {
        "status": "done",
        "reason": "Dry Run, nothing was done (planned: typed the note). Choose Background or Drive to act.",
    }
    assert [a["line"] for a in c.acked if not a["line"].startswith("done ")] == [
        "click 640 400",
        'type "my private note"',
    ]
    assert all(a["mode"] == "dry-run" for a in c.acked)
    assert got["request"] == "fill in my note" and got["mode"] == "dry-run"
    assert got["status"] == "done" and got["planner"] == "fake:scripted"
    assert got["commands"] >= 2
    lines = [line["line"] for line in got["lines"]]
    assert "click 640 400" in lines
    assert "my private note" not in str(got), "History never keeps what was typed"
    assert got["confirmations"] == {"asked": 0, "approved": 0}
    labels = [d["label"] for d in c.seen("computer.label.updated")]
    assert labels[-1] == "Listening" and "Thinking" in labels


@pytest.mark.parametrize(
    ("lines", "state"),
    [('click 640 400\ndone "clicked"\n', "done"), ('open "1Password"\ndone "opened"\n', "stopped")],
)
def test_the_receipt_is_sent_after_the_task_updated_that_ends_the_task(tmp_path, script, lines, state):
    """spec TaskReceipt: "sent after its task.updated". History attaches the
    receipt to a record that already shows how the task ended (done or
    stopped), and nothing about that task follows the receipt."""
    script(lines)
    title = "check the screen"

    async def run():
        async with brain(config(tmp_path, never_touch=["1Password"])) as (_, url, token):
            async with session(
                url, token, mode="background", capabilities=["receipts"], create={"target_app": "FixtureApp"}
            ) as c:
                await c.send("input.text.append", text=title)
                t = await ended(c, title)
                await c.until("task.receipt", task_id=t["task_id"])
                await c.until("computer.label.updated", label="Listening")
                return c, t

    c, t = asyncio.run(run())
    assert t["state"] == state, t
    mine = [
        (i, e["type"], e["data"])
        for i, e in enumerate(c.events)
        if e["type"] in ("task.updated", "task.receipt") and e["data"].get("task_id") == t["task_id"]
    ]
    kinds = [k for _, k, _ in mine]
    assert kinds.count("task.receipt") == 1 and kinds[-1] == "task.receipt", kinds
    last_update = mine[-2][2]
    assert last_update["state"] == state and last_update["ending"]["status"] == mine[-1][2]["receipt"]["status"]


@pytest.mark.parametrize("approve", [False, True])
def test_a_risky_press_asks_and_history_records_the_answer(tmp_path, script, approve):
    """In Private mode on a target app, pressing Send asks first. No: the
    press never reaches the client and the task stops. Yes: it runs. The
    receipt counts the question and the answer."""
    script('press #1\n---\ndone "sent"\n')
    send = dict(n=1, role="AXButton", title="Send", id="send-button", x=600, y=300, w=80, h=30)

    async def run():
        cfg = config(tmp_path)
        async with brain(cfg) as (_, url, token):
            async with session(
                url,
                token,
                mode="background",
                capabilities=["receipts", "ax.elements"],
                approve=approve,
                create={"target_app": "FixtureApp"},
            ) as c:
                await c.send("ax.elements", table="t1", frame_seq=c.seq, frame=list(c.size), elements=[send])
                await asyncio.sleep(0.05)
                await c.send("input.text.append", text="send the message")
                t = await ended(c, "send the message")
                return c, t, await receipt(c, t["task_id"])

    c, t, got = asyncio.run(run())
    assert len(c.asked) >= 1 and 'button "Send"' in c.asked[0]["summary"]
    presses = [a for a in c.acked if a["line"] == "press #1"]
    assert got["confirmations"]["asked"] >= 1
    if approve:
        assert t["state"] == "done", t
        assert len(presses) == 1 and presses[0]["mode"] == "background"
        assert presses[0]["element"] == {"table": "t1", "n": 1}
        assert got["confirmations"]["approved"] >= 1 and got["status"] == "done"
    else:
        assert t["state"] == "stopped" and t["ending"]["status"] != "done", t
        assert presses == [], "a no is a no: nothing went to the app"
        assert got["confirmations"]["approved"] == 0
        asked = [line for line in got["lines"] if line.get("asked")]
        assert asked and asked[0]["approved"] is False and asked[0]["result"].startswith("denied"), asked


def test_a_request_sent_before_the_first_element_table_waits_for_it(tmp_path, script):
    """A request sent right after the session opens, before the client's
    first element table (it comes ~100-200 ms later): the first turn waits
    for the table, so `press #1` reaches the client instead of being refused
    ("no element table this turn"), and the click is recorded as a press on
    the button, so the routine offered replays without the model."""
    script('press #1\n---\nclick 640 415\n---\ndone "searched"\n')
    search = dict(n=1, role="AXButton", title="Search", id="search-button", x=600, y=400, w=80, h=30)

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(
                url,
                token,
                mode="background",
                capabilities=["ax.elements", "routines"],
                approve=True,
                create={"target_app": "FixtureApp"},
            ) as c:
                await c.send("input.text.append", text="search")
                await asyncio.sleep(0.15)
                await c.send("ax.elements", table="t1", frame_seq=c.seq, frame=list(c.size), elements=[search])
                return c, await ended(c, "search")

    c, t = asyncio.run(run())
    assert t["state"] == "done", t
    assert [a["line"] for a in c.acked][:1] == ["press #1"], c.acked
    assert t["routine"]["steps"] == [dict(action="press", role="AXButton", label="Search")] * 2, t


def test_type_on_a_button_never_reaches_the_client_and_the_planner_recovers(tmp_path, script, monkeypatch):
    """Table numbering shifted and the model wrote `type #2` for the Search
    button: the brain refuses it (a space would press the button) and tells
    the planner why, and the next turn types into the field instead."""
    script('type #2 "Jev results"\n---\ntype #1 "Jev"\n---\ndone "typed"\n')
    els = [dict(FIXTURE[1], n=1), dict(FIXTURE[2], n=2)]
    prompts = []
    real = FakeProvider.stream

    def stream(self, messages, **kw):
        prompts.append(str(messages))
        return real(self, messages, **kw)

    monkeypatch.setattr(FakeProvider, "stream", stream)

    async def run():
        async with brain(config(tmp_path)) as (_, url, token):
            async with session(
                url,
                token,
                mode="background",
                capabilities=["ax.elements"],
                approve=True,
                create={"target_app": "FixtureApp"},
            ) as c:
                await c.send("ax.elements", table="t1", frame_seq=c.seq, frame=list(c.size), elements=els)
                await c.send("input.text.append", text="search for Jev")
                return c, await ended(c, "search for Jev")

    c, t = asyncio.run(run())
    assert t["state"] == "done", t
    typed = [a["line"] for a in c.acked if a["line"].startswith("type")]
    assert typed == ['type #1 "Jev"'], c.acked
    assert any("#2 is a button, not a text field" in p for p in prompts[1:]), prompts


# ---------------------------------------------------------------------- Live


def tone(seconds: float, rate: int = 24000) -> bytes:
    n = int(seconds * rate)
    return array.array("h", (int(0.3 * 32767 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(n))).tobytes()


def silence(seconds: float, rate: int = 24000) -> bytes:
    return b"\0" * (int(seconds * rate) * 2)


LIVE_SCRIPT = [
    # Utterance 1: "search for Jev".
    [
        ("find", {"target": "search field"}),
        ("act", {"lines": ['click @"search field"', 'type "Jev"', "press enter"]}),
    ],
    # Utterance 2: "open the second result, then check it opened".
    [
        ("act", {"lines": ['click @"second result"']}),
        ("check", {"question": "Is the second result opened?"}),
    ],
]


def test_live_mode_acts_finds_and_checks_with_the_fake_live_backend(tmp_path, monkeypatch):
    """Live on: the user speaks twice; the live model's find, act and check
    tools run through the real resolver (the client's accessibility tree),
    the safety gate and the client; Esc twice ends Live."""
    import skydive.live.fake as fake_live

    monkeypatch.setattr(fake_live, "FIXTURE_SCRIPT", LIVE_SCRIPT)

    async def run():
        cfg = config(tmp_path, grounder="", live_provider="fake:fixture")
        async with brain(cfg) as (hub, url, token):
            async with session(url, token, capabilities=["ax.query", "live"], elements=FIXTURE) as c:
                await c.send("live.start")
                state = await c.until("live.state", on=True)
                backend = next(iter(hub.sessions)).live.backend
                # Two utterances, each followed by a pause, sent like a mic in 40 ms chunks.
                for chunk in (tone(0.5), silence(0.5), tone(0.5), silence(0.5)):
                    for i in range(0, len(chunk), 1920):
                        await c.audio(chunk[i : i + 1920])
                    await asyncio.sleep(0.02)
                async with asyncio.timeout(15):
                    while len(backend.results) < 4:
                        try:
                            await c.next(0.1)
                        except TimeoutError:
                            pass
                results = list(backend.results)
                await c.send("computer.input.nack", scope="escape", cmd_ids=[], released=[])
                off = await c.until("live.state", on=False)
                return c, state, off, results

    c, state, off, results = asyncio.run(run())
    assert state["provider"] == "fake:fixture" and state["audio_rate"] == 24000
    assert off == {"on": False, "provider": "fake:fixture"}
    heard = [d["text"] for d in c.seen("live.transcript") if d["role"] == "user"]
    assert heard[:2] == ["(utterance 1)", "(utterance 2)"]
    # What the live model got back from each tool.
    names = [name for name, _ in results]
    assert sorted(names) == ["act", "act", "check", "find"], results
    # The check went out with the second act, in the same turn: it answers
    # only once that act has run (it used to answer first, from the old screen).
    assert names.index("check") > max(i for i, n in enumerate(names) if n == "act"), results
    found = next(r for n, r in results if n == "find")
    act1, act2 = (r for n, r in results if n == "act")
    checked = next(r for n, r in results if n == "check")
    assert found["found"] and found["via"] == "ax", found
    assert act1["ok"] and act1["done"][0].startswith("click 1036 568"), act1  # the search field's centre
    assert act2["ok"] and act2["done"][0].startswith("click 952 640"), act2  # the second result's centre
    assert checked["ok"] and checked["answer"] in ("yes", "no"), checked
    # What the client saw: the resolved lines, in dry-run, each acknowledged.
    lines = [a["line"] for a in c.acked]
    assert lines[:4] == ["click 1036 568", 'type "Jev"', "press enter", "click 952 640"], lines
    assert all(a["mode"] == "dry-run" for a in c.acked)
