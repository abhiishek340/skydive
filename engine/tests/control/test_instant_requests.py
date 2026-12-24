"""What happens to a typed or spoken request: the instant path, the handoff
of a failed open to the model, and how the task ends in each mode.

Fake planners only: no key, no network, no real input."""

import asyncio
import json

import pytest
from test_instant import NoNetwork, ack, client, send, until

from skydive.control import quick_commands as instant
from skydive.control.grammar import Command, parse_line
from skydive.gateway.session import Refused
from skydive.system.config import Config

# ------------------------------------------------------------------ grammar
# Each phrasing and the one line it runs (macOS keys, pointer at 10,10 on a
# 1280 x 800 frame), or None: it goes to the model. A phrasing must never run
# a wrong action; when in doubt it goes to the model.
OPEN = [
    ("open Chrome", 'open "Chrome"'),
    ("Open Chrome.", 'open "Chrome"'),
    ("Open Chrome!", 'open "Chrome"'),
    ("open chrome please", 'open "chrome"'),
    ("Please open Chrome", 'open "Chrome"'),
    ("Could you open Chrome please", 'open "Chrome"'),
    ("can you open chorme", 'open "chorme"'),  # the app finds no such name: the model reads the typo
    # A request put as a question: its one final "?" is punctuation.
    ("Can you open Chrome?", 'open "Chrome"'),
    ("can you open chorme?", 'open "chorme"'),
    ("Could you open Google Chrome?", 'open "Google Chrome"'),
    ("Would you open the Photos app?", 'open "Photos"'),
    ("Will you open Safari?", 'open "Safari"'),
    ("Can you open Safari, please?", 'open "Safari"'),
    ("can you please open Safari?", 'open "Safari"'),
    ("Hey SkyDive, can you open Safari?", 'open "Safari"'),
    ("Can you open Chrome for me?", 'open "Chrome"'),
    ("Can you open google.com?", 'open "https://google.com"'),
    ("please open chrome for me", 'open "chrome"'),
    ("open chrome for me", 'open "chrome"'),
    ("open chrome for me, please", 'open "chrome"'),
    ("Open Google Chrome", 'open "Google Chrome"'),
    ("open the Chrome app", 'open "Chrome"'),
    ("open the google chrome app", 'open "google chrome"'),
    ("open Visual Studio Code", 'open "Visual Studio Code"'),
    ('open "Visual Studio Code"', 'open "Visual Studio Code"'),
    ("open 'Downloads'", 'open "Downloads"'),
    ("open the Downloads folder", 'open "Downloads folder"'),
    ("open my Music folder", 'open "Music folder"'),  # the folder, never the Music app
    ("open the home folder", 'open "home folder"'),
    ("open the Home app", 'open "Home"'),
    ("open ~/Projects folder", 'open "~/Projects"'),
    ("open Notes application", 'open "Notes"'),
    ("Hey SkyDive, open Safari", 'open "Safari"'),
    ("open App Store", 'open "App Store"'),
    ("open 1Password", 'open "1Password"'),
    ("open google.com", 'open "https://google.com"'),
    # "now", "again" and a leading "up" are not part of the name.
    ("open Safari now", 'open "Safari"'),
    ("Open Safari now.", 'open "Safari"'),
    ("open Safari right now", 'open "Safari"'),
    ("open up Safari", 'open "Safari"'),
    ("open up Safari now", 'open "Safari"'),
    ("open safari again", 'open "safari"'),
    ("open Safari again, please", 'open "Safari"'),
    ("can you open up Safari?", 'open "Safari"'),
    ("open up the Downloads folder", 'open "Downloads folder"'),
    ("open google.com now", 'open "https://google.com"'),
    ("Open google.com.", 'open "https://google.com"'),
    ("open GeForce NOW", 'open "GeForce NOW"'),  # in capitals it is the app's name
    ('open "Safari now"', 'open "Safari now"'),  # quoted: the name as written
    # "switch to" an app is an open: it brings a running app forward.
    ("switch to Finder.", 'open "Finder"'),
    ("switch to Finder", 'open "Finder"'),
    ("Switch to Safari, please", 'open "Safari"'),
    ("Can you switch to Safari?", 'open "Safari"'),
    ("switch back to Safari", 'open "Safari"'),
    ("switch to Safari now", 'open "Safari"'),
    ("switch to the Chrome app", 'open "Chrome"'),
    ("switch to Visual Studio Code", 'open "Visual Studio Code"'),
    # To the model: questions without a request, tasks, and loose names.
    ("Open Chrome?", None),  # no "can you": maybe a question about the app
    ("Can you open Chrome??", None),
    ("please, can you open Safari?", None),
    ("can you open it?", None),
    ("open the app", None),
    ("open a file", None),
    ("open it", None),
    ("open, Safari", None),
    ("open Terminal and run ls", None),
    ("can you open Safari and Chrome?", None),
    ("can you open the settings and turn on dark mode?", None),
    ("Can you open settings to wifi?", None),
    ("open 'my folder'", None),  # quoted, but "my folder" reads like a task
    ("launch Safari", None),
    ("abre Safari", None),
    ("open now", None),
    ("open again", None),
    ("open up", None),
    ("open it again", None),
    ("open up the app", None),
    ("open 'up'", None),
    # "switch to" a folder, tab, window, mode or site is not switching apps.
    ("switch to Downloads", None),  # the client would open the folder
    ("switch to the Downloads folder", None),
    ("switch to Desktop", None),  # maybe a Space, not the folder
    ("switch to home", None),
    ("switch to the Home app", None),  # the client resolves the home folder first
    ("switch to music", None),  # and the Music folder before the Music app
    ("switch to the Music app", None),
    ("switch to ~/Projects", None),
    ("switch to tab 3", None),
    ("switch to the other window", None),
    ("switch to dark mode", None),
    ("switch to full screen", None),
    ("switch to my profile", None),
    ("switch to google.com", None),
    ("switch to it", None),
    ("switch to", None),
    ("switch Safari", None),
    ("switch to Safari and open a new tab", None),
    ("switch to Safari?", None),
]
SCROLL = [
    ("scroll down", "scroll 10 10 0 360"),
    ("Scroll down.", "scroll 10 10 0 360"),
    ("Scroll down!", "scroll 10 10 0 360"),
    ("can you scroll down?", "scroll 10 10 0 360"),
    ("Can you scroll down please", "scroll 10 10 0 360"),
    ("please scroll down for me", "scroll 10 10 0 360"),
    ("scroll down, please.", "scroll 10 10 0 360"),
    ("scroll down a little", "scroll 10 10 0 120"),
    ("scroll up a lot", "scroll 10 10 0 -960"),
    ("would you scroll up 3?", "scroll 10 10 0 -360"),
    ("scroll up 30", "scroll 10 10 0 -3600"),
    ("Could you scroll down a page?", "scroll 10 10 0 680"),
    ("move down a page", "scroll 10 10 0 680"),
    ("page down please", "scroll 10 10 0 680"),
    ("scroll down 10 pages", "scroll 10 10 0 6800"),
    ("Scroll down?", None),
    ("scroll down 0", None),
    ("scroll down 31", None),
    ("can you scroll down 999?", None),
    ("scroll down 11 pages", None),
    ("scroll to the bottom", None),
    ("scroll left", None),
    ("go down", None),
]
KEYS = [
    ("next tab", "press control+tab"),
    ("Next tab, please", "press control+tab"),
    ("switch to the next tab", "press control+tab"),
    ("Can you go to the next tab?", "press control+tab"),
    ("previous tab", "press control+shift+tab"),
    ("prev tab", "press control+shift+tab"),
    ("new tab", "press cmd+t"),
    ("can you open new tab?", "press cmd+t"),
    ("zoom in please", "press cmd+="),
    ("zoom out", "press cmd+-"),
    ("press enter", "press return"),
    ("Press the enter key", "press return"),
    ("Can you press enter?", "press return"),
    ("please press enter", "press return"),
    ("press command shift t", "press cmd+shift+t"),
    ("press esc", "press escape"),
    ("go back please", "press cmd+["),
    ("Can you go back?", "press cmd+["),
    ("refresh the page", "press cmd+r"),
    ("¡recarga!", "press cmd+r"),
    ("nueva pestaña", "press cmd+t"),
    ("select all", "press cmd+a"),
    ("Select All.", "press cmd+a"),
    ("select everything", "press cmd+a"),
    ("Can you select all?", "press cmd+a"),
    ("select all, please", "press cmd+a"),
    ("seleccionar todo", "press cmd+a"),
    ("selecciona todo", "press cmd+a"),
    ("last tab", None),
    ("close this tab", None),
    # Cmd+W / Ctrl+W closes a tab in a browser, not its window: no one chord.
    ("close this window", None),
    ("Close this window.", None),
    ("close the window", None),
    # Cmd+Shift+3 writes a file to the Desktop: the model decides.
    ("Take a screenshot.", None),
    ("take a screenshot", None),
    ("screenshot", None),
    ("select all?", None),
    ("select all text", None),
    ("select all and delete", None),
    ("select all 'undo'", None),
    ("next tab?", None),
    ("zoom in a bit", None),
    ("press the space bar", None),
    ("press enter twice", None),
    ("hit enter", None),
    ("press cmd+a then delete", None),
    ("forward", None),
    ("¿Puedes volver atrás?", None),
]
CLICK_TYPE_UNDO = [
    ("click", "click 10 10"),
    ("Click.", "click 10 10"),
    ("click there please", "click 10 10"),
    ("can you click?", "click 10 10"),
    ("double-click", "double 10 10"),
    ("right click", "click 10 10 right"),
    ("click the button", None),
    ("click on it", None),
    ("left click", None),
    ("triple click", None),
    ("type hello", 'type "hello"'),
    ("please type hello", 'type "hello"'),
    ("type 'don't tell: x'", 'type "don\'t tell: x"'),
    ("type don't tell", 'type "don\'t tell"'),
    ('Can you type "hello?"', 'type "hello?"'),
    ("type ‘single’", 'type "single"'),  # curly quotes are quotes, not text
    ("type ‘don’t tell: x’", 'type "don\'t tell: x"'),
    ("type hello?", None),
    ("can you type hello?", None),  # the "?" may be part of the text
    ("can you type 'hello'?", None),
    ("type hello for me", None),
    ("type hello, world", None),
    ("type a reply to Anna", None),
    ("undo", "press cmd+z"),
    ("undo that, please", "press cmd+z"),
    ("could you undo that?", "press cmd+z"),
    ("take that back", "press cmd+z"),
    ("deshacer eso", "press cmd+z"),
    ("undo everything", None),
    ("redo", None),
]


@pytest.mark.parametrize("text, line", OPEN + SCROLL + KEYS + CLICK_TYPE_UNDO)
def test_each_phrasing_runs_its_one_line_or_goes_to_the_model(text, line):
    intent = instant.match(text, platform="macos")
    if line is None:
        assert intent is None, intent
        return
    assert intent is not None, text
    lines = instant.plan(intent, 1280, 800, (10, 10))
    assert lines == [line]
    assert isinstance(parse_line(lines[0], width=1280, height=800), Command)


@pytest.mark.parametrize("platform", ["windows", "linux"])
@pytest.mark.parametrize(
    "text, line",
    [
        ("select all", "press control+a"),
        ("seleccionar todo", "press control+a"),
        ("switch to Finder", 'open "Finder"'),
        ("open Safari now", 'open "Safari"'),
        ("close this window", None),
        ("take a screenshot", None),
    ],
)
def test_select_all_switch_and_close_off_macos(text, line, platform):
    intent = instant.match(text, platform=platform)
    if line is None:
        assert intent is None, intent
        return
    assert intent is not None, text
    assert instant.plan(intent, 1280, 800, (10, 10)) == [line]


@pytest.mark.parametrize(
    "text, line",
    [
        ("again", "scroll 10 10 0 360"),
        ("Again!", "scroll 10 10 0 360"),
        ("again please", "scroll 10 10 0 360"),
        ("a bit more please", "scroll 10 10 0 180"),
        ("keep scrolling", "scroll 10 10 0 360"),
        ("can you scroll more?", "scroll 10 10 0 360"),
        ("another one", "scroll 10 10 0 360"),
        ("do it again", None),
        ("again?", None),
    ],
)
def test_repeat_phrasings_after_a_scroll(text, line):
    intent = instant.match(text, last_scroll=(100.0, 0, 360), now=101.0, platform="macos")
    if line is None:
        assert intent is None
    else:
        assert instant.plan(intent, 1280, 800, (10, 10)) == [line]
    assert instant.match(text, platform="macos") is None  # no scroll just before: nothing to repeat


# ------------------------------------------------------------- session wire
class Scripted:
    """A stand-in planner that writes fixed lines."""

    name = "fake:test"
    timing = None

    def __init__(self, reply):
        self.reply = reply

    async def stream(self, *a, **kw):
        yield self.reply


def planner(monkeypatch, reply='done "ok"\n', key=True):
    built = []

    def provider(*args, **kwargs):
        built.append(args[0])
        return Scripted(reply)

    monkeypatch.setattr("skydive.gateway.session.get_provider", provider)
    if key:
        monkeypatch.setenv("OPENAI_API_KEY", "test-key")  # a stand-in: start() checks that one is set
    else:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return built


async def ack_all(ws, s):
    """Acknowledge every command, and approve every confirmation, until the
    running job ends."""
    async with asyncio.timeout(5):
        while not (s.job and s.job.done()):
            try:
                event = json.loads(await asyncio.wait_for(ws.recv(), 0.3))
            except TimeoutError:
                continue
            if event["type"] == "computer.commands":
                for c in event["data"]["cmds"]:
                    await ack(ws, c)
            elif event["type"] == "confirm.request":
                await send(ws, "confirm.reply", confirm_id=event["data"]["confirm_id"], approved=True)
        await s.job


def record_receipts(s):
    """The receipts the session sends, as they are sent."""
    receipts, emit = [], s.emit

    async def recording(kind, **data):
        if kind == "task.receipt":
            receipts.append(data["receipt"])
        await emit(kind, **data)

    s.emit = recording
    return receipts


def last_ending(s):
    return list(s.task_service.endings.values())[-1]


def in_guide(s):
    s.modes = set(s.modes) | {"guide"}
    s.mode = s.session_mode = "guide"


@pytest.mark.parametrize("mode", ["dry-run", "background", "drive"])
@pytest.mark.parametrize("text", ["open Safari", "scroll down", "next tab", "type 'don't tell: x'"])
def test_an_instant_ending_never_claims_a_dry_run_acted(monkeypatch, mode, text):
    """In Dry Run an instant command ends with the dry-run words, never "Done"."""
    NoNetwork(monkeypatch)

    async def run():
        async with client(mode, decider="fake") as (ws, s):
            await send(ws, "input.text.append", text=text)
            await ack_all(ws, s)
            return last_ending(s), s.tasks.notes(1)

    end, said = asyncio.run(run())
    assert end["status"] == "done"
    if mode == "dry-run":
        assert end["reason"].startswith("Dry Run, nothing was done (planned: ")
        assert end["reason"].endswith("Choose Background or Drive to act.")
    else:
        assert end["reason"] == "Done"
    # Typed text is masked in the ending and the History note alike.
    for words in [end["reason"], *said]:
        assert "tell" not in words, words


ACTS = 'open "Google Chrome"\ndone "Opened Google Chrome"\n'
ANSWERS = 'say "It is 4 pm"\ndone "Told the time"\n'


@pytest.mark.parametrize("mode", ["dry-run", "background", "drive", "guide"])
@pytest.mark.parametrize("reply", [ACTS, ANSWERS], ids=["acts", "answers"])
def test_planned_endings_in_every_mode(monkeypatch, mode, reply):
    """Before: a Guide run that planned `open` (refused: Guide never acts)
    ended "Opened Google Chrome"."""
    planner(monkeypatch, reply)

    async def run():
        async with client("dry-run" if mode == "guide" else mode, decider="fake") as (ws, s):
            s.capabilities = set(s.capabilities) | {"receipts"}
            receipts = record_receipts(s)
            if mode == "guide":
                in_guide(s)
            await send(ws, "input.text.append", text="launch the browser")
            await ack_all(ws, s)
            await asyncio.sleep(0.05)
            return last_ending(s), s.tasks.notes(1), receipts

    end, said, receipts = asyncio.run(run())
    assert end["status"] == "done"
    receipt = receipts[0]
    assert receipt["mode"] == mode
    if reply == ANSWERS:
        assert end["reason"] == "Told the time"
    elif mode in ("dry-run", "guide"):
        label = "Guide mode" if mode == "guide" else "Dry Run"
        assert (
            end["reason"]
            == f"{label}, nothing was done (planned: Opened Google Chrome). Choose Background or Drive to act."
        )
        assert receipt["reason"] == end["reason"]
        assert "Opened Google Chrome" not in said  # the History note does not claim it either
    else:
        assert end["reason"] == "Opened Google Chrome"


def test_an_unverified_dry_run_never_claims_the_summary(monkeypatch):
    """A dry run whose done check fails (the screen never changes) ends
    unverified: its note must not read as if the action happened."""
    planner(monkeypatch, ACTS)
    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", '{"step_done": 0.05}')

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="launch the browser")
            await ack_all(ws, s)
            return last_ending(s), s.tasks.notes(1)

    end, said = asyncio.run(run())
    assert end["status"] == "unverified"
    assert "Opened Google Chrome" not in said, said


@pytest.mark.parametrize("text", ["can you open chorme", "Can you open Chrome?"])
def test_a_failed_open_goes_to_the_model_when_one_is_ready(monkeypatch, text):
    built = planner(monkeypatch)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text=text)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"].startswith("open ")
            await ack(ws, c, ok=False, error="open_not_found")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack_all(ws, s)
            # One task: the model's turn ran the request's own task.
            (only,) = s.task_service.endings.values()
            assert only["status"] == "done" and "asking the model" not in only["reason"]

    asyncio.run(run())
    assert built == ["openai:gpt-6-luna"]


def test_with_no_key_a_failed_open_fails_as_before(monkeypatch):
    built = planner(monkeypatch, key=False)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="can you open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c, ok=False, error="open_not_found")
            err = await until(ws, "error", code="instant")
            assert err["message"] == "“can you open chorme” did not run: no app or folder by that name"
            await s.job
            await asyncio.sleep(0.05)
            assert not s.turn_busy() and len(s.task_service.endings) == 1
            assert last_ending(s)["status"] == "error"

    asyncio.run(run())
    assert built == []


def test_a_scripted_provider_never_takes_a_failed_open(monkeypatch):
    built = planner(monkeypatch)

    async def run():
        async with client("dry-run", provider="fake:demo", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]
            await s.job
            await asyncio.sleep(0.05)
            assert len(s.task_service.endings) == 1 and not s.turn_busy()

    asyncio.run(run())
    assert built == []


def test_other_open_failures_are_not_handed_over(monkeypatch):
    built = planner(monkeypatch)

    async def run():
        async with client("background", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="open Safari")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c, ok=False, error="off_target_app")
            assert "outside the shared app" in (await until(ws, "error", code="instant"))["message"]
            await s.job
            await asyncio.sleep(0.05)
            assert len(s.task_service.endings) == 1

    asyncio.run(run())
    assert built == []


def test_a_request_queued_behind_the_open_runs_after_the_models_turn(monkeypatch):
    built = planner(monkeypatch, 'say "Opening Chrome"\ndone "ok"\n')

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="can you open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "input.text.append", text="scroll down")  # waits: the turn is busy
            async with asyncio.timeout(3):
                while not s.queue:
                    await asyncio.sleep(0.01)
            await ack(ws, c, ok=False, error="open_not_found")
            await until(ws, "computer.label.updated", label="Thinking")
            order = []
            async with asyncio.timeout(5):
                while not any(line.startswith("scroll") for line in order):
                    event = await until(ws, "computer.commands")
                    for cmd in event["cmds"]:
                        order.append(cmd["line"])
                        await ack(ws, cmd)
            await s.job
            assert order[0].startswith("say ") and order[-1] == "scroll 64 48 0 360", order
            titles = [s.tasks.get(i).title for i in s.task_service.endings]
            assert titles == ["can you open chorme", "scroll down"], titles

    asyncio.run(run())
    assert built == ["openai:gpt-6-luna"]


def test_esc_as_the_open_hands_over_stops_it(monkeypatch):
    """Before: Esc after the failed open, before the model's turn began,
    was lost: the model still started the request."""
    built = planner(monkeypatch)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="can you open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            instant_job = s.job
            await ack(ws, c, ok=False, error="open_not_found")
            await instant_job
            await s.stop()  # Esc before the handoff's turn
            await asyncio.sleep(0.2)
            assert s.job is instant_job and not s.turn_busy()
            assert last_ending(s) == {"status": "stopped", "reason": "Stopped by you"}

    asyncio.run(run())
    assert built == []


def test_esc_during_the_instant_open_never_hands_over(monkeypatch):
    built = planner(monkeypatch)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="can you open chorme")
            await until(ws, "computer.commands")
            await s.stop()  # before the app answers
            await asyncio.sleep(0.2)
            assert not s.turn_busy()
            assert last_ending(s)["status"] == "stopped"

    asyncio.run(run())
    assert built == []


def test_guide_mode_refuses_an_instant_open_and_never_hands_over(monkeypatch):
    built = planner(monkeypatch)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            in_guide(s)
            await send(ws, "input.text.append", text="Can you open Chrome?")
            err = await until(ws, "error", code="instant")
            assert "Guide mode never acts" in err["message"]
            await s.job
            await asyncio.sleep(0.05)
            assert len(s.task_service.endings) == 1 and not s.acted

    asyncio.run(run())
    assert built == []


def test_a_planned_runs_receipt_and_note_mask_typed_text(monkeypatch):
    planner(monkeypatch, "type 'don't tell: x'\npress return\ndone \"Typed it\"\n")

    async def run():
        async with client("background", decider="fake") as (ws, s):
            s.capabilities = set(s.capabilities) | {"receipts"}
            receipts = record_receipts(s)
            await send(ws, "input.text.append", text="type 'don't tell: x' in the box")
            await ack_all(ws, s)
            await asyncio.sleep(0.05)
            return s.tasks.notes(1), last_ending(s), receipts

    said, end, receipts = asyncio.run(run())
    receipt = receipts[0]
    assert receipt["request"] == 'type "[typed text]" in the box'
    assert [entry["line"] for entry in receipt["lines"]][:2] == ['type "[typed text]"', "press return"]
    for words in [str(receipt), *said, end["reason"]]:
        assert "tell" not in words, words


def test_a_blocked_instant_type_ending_masks_its_text(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="type 'sudo rm -rf ~'")
            err = await until(ws, "error", code="instant")
            await s.job
            return err["message"], last_ending(s), s.tasks.notes(1)

    message, end, said = asyncio.run(run())
    assert "did not run" in message
    for words in [end["reason"], *said]:
        assert "rm -rf" not in words, words


def task_updates(s):
    """Every task.updated the session sends, as it is sent."""
    updates, emit = [], s.emit

    async def recording(kind, **data):
        if kind == "task.updated":
            updates.append(data)
        await emit(kind, **data)

    s.emit = recording
    return updates


@pytest.mark.parametrize(
    ("reply", "status", "reason"),
    [
        (ACTS, "done", "Opened Google Chrome"),
        ('say "There is no app called chorme"\n', "asked", "There is no app called chorme"),
    ],
    ids=["done", "asked"],
)
def test_a_handed_over_open_ends_with_the_models_result(monkeypatch, reply, status, reason):
    """Before: the request's task ended "done" with the hand-off note ("No
    app or folder by that name: asking the model") and the model's result went
    to a second task with the same title. Now the request is one task, still
    running while the model works, and it ends with the model's result."""
    built = planner(monkeypatch, reply)

    async def run():
        async with client("background", decider="fake") as (ws, s):
            updates = task_updates(s)
            await send(ws, "input.text.append", text="can you open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, c, ok=False, error="open_not_found")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack_all(ws, s)
            await asyncio.sleep(0.05)
            return s.task_service.endings, updates, [t.title for t in s.tasks.list()]

    endings, updates, titles = asyncio.run(run())
    assert built == ["openai:gpt-6-luna"]
    assert titles == ["can you open chorme"]  # one task, not two
    assert list(endings.values()) == [{"status": status, "reason": reason}]
    # It never showed as finished in between, with the hand-off note as its ending.
    assert [u.get("ending") for u in updates if u["state"] in ("done", "stopped")] == [
        {"status": status, "reason": reason}
    ]
    assert any("asking the model" in n for n in updates[-1]["notes"])  # the note stays, as a note


def _refusals():
    from skydive.policy.gate import DeciderRequired

    return [
        (
            Refused("Busy with a task: stop it first"),
            "instant",
            "“can you open chorme” did not run: Busy with a task: stop it first",
        ),
        (DeciderRequired(), "decider_required", DeciderRequired.MESSAGE),  # plain, never wrapped
    ]


@pytest.mark.parametrize(("exc", "code", "message"), _refusals(), ids=["busy", "decider_required"])
def test_a_handed_over_open_the_model_cannot_start_ends_with_why(monkeypatch, exc, code, message):
    """The model's task could not start (another request took the turn, no
    screen checker in Drive...): the request ends with that reason, never
    "done" with the hand-off note."""
    planner(monkeypatch)

    async def run():
        async with client("background", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="can you open chorme")
            c = (await until(ws, "computer.commands"))["cmds"][0]

            async def refuse(*a, **kw):
                raise exc

            s.start = refuse
            await ack(ws, c, ok=False, error="open_not_found")
            err = await until(ws, "error", code=code)
            await asyncio.sleep(0.05)
            return err, s.task_service.endings, s.turn_busy(), s.task_service.current

    err, endings, busy, current = asyncio.run(run())
    assert err["message"] == message
    assert list(endings.values()) == [{"status": "error", "reason": message}]
    assert not busy and current is None


@pytest.mark.parametrize("text", ["Can you open youtube.com?", "scroll down"])
def test_drive_without_a_screen_checker_says_so_plainly(monkeypatch, text):
    """Before: an instant command in Drive with no safety model that sees the
    screen ended "Unexpected error (DeciderRequired: ...)"."""
    from skydive.policy.gate import DeciderRequired

    NoNetwork(monkeypatch)

    async def run():
        async with client("drive", decider="local") as (ws, s):
            await send(ws, "input.text.append", text=text)
            err = await until(ws, "error")
            await s.job
            return err, last_ending(s)

    err, end = asyncio.run(run())
    assert err == {"code": "decider_required", "message": DeciderRequired.MESSAGE}
    assert end == {"status": "error", "reason": DeciderRequired.MESSAGE}
    assert "Unexpected" not in DeciderRequired.MESSAGE and "OpenAI" not in DeciderRequired.MESSAGE
    assert "Settings > Agent" in DeciderRequired.MESSAGE  # the Mac app's tab (SettingsTabs.swift)


def test_an_instant_commands_safety_checks_are_charged_to_its_task(monkeypatch, tmp_path):
    """With a model as the safety checker (the planner's own, D-012), the
    checks an instant command makes are model calls: they reach the cost
    ledger, charged to the task, like a planned task's (P-06). Before: they
    ran outside any metered run and were never counted."""
    from skydive.models.costs import CostMeter, report
    from skydive.models.deciders.fake import FakeDecider

    NoNetwork(monkeypatch)

    class Billed(FakeDecider):
        name = "structured:x:priced"

        async def decide(self, questions, **kw):
            report("x:priced", 300, 20, kind="decider")
            return await super().decide(questions, **kw)

    monkeypatch.setattr("skydive.gateway.session.get_decider", lambda spec, cfg=None: Billed({"risk": 0}))

    async def run():
        async with client("background", decider="fake") as (ws, s):
            s.meter = CostMeter(Config(costs={"x:priced": {"input": 2.0, "output": 10.0}}), tmp_path / "c.jsonl")
            await send(ws, "input.text.append", text="Can you open youtube.com?")
            await ack_all(ws, s)
            return s.id, s.meter.task_total(f"{s.id}:1"), s.tasks.notes(1)

    sid, (usd, tin, tout), notes = asyncio.run(run())
    assert tin > 0 and tout > 0 and usd > 0
    assert any(n.startswith("Cost") or "$" in n for n in notes), notes  # the task says what it cost
