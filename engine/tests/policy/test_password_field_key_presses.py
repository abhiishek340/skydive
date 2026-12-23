"""A password typed one key at a time asks like typed text (S-16).

`press a`, `press shift+b`, `press 1`, `press space` and `hold a` put a
character into the focused field, and Cmd+V pastes the clipboard (which may
hold a password) into it. Into a password field the brain knows of (the
client's focus report, a click inside a client-reported password field)
each asks as typed text does: `type 1 character (into a password field)`,
`paste the clipboard (into a password field)`, never the key. After a yes
the line goes with `secure_ok`. Return, Tab, Escape, arrows, a lone
modifier and other shortcuts (Cmd+A) are not text and stay as they were.

When the brain cannot know (a click then keys before the client reported the
field), the macOS client refuses a key line that types or pastes into a
focused password field without `secure_ok` with `secure_field`, as it does
typed text; the brain asks and sends it again after a yes. The fake client
here refuses the way the macOS one does (an independent copy of its rule).

Keys pressed into a password field are never logged: the run log, the
receipt and every event but the command itself show `press [key]`.

Each case runs the real session over the socket with a fake decider scoring
every action low. No real model.
"""

import asyncio
import json

import pytest
from brain_host import as_brain_host
from test_password_field_every_path import EVERY, INSIDE, PASSWORD, SECURE, drive

from skydive.control.grammar import parse_line
from skydive.models.deciders.fake import FakeDecider
from skydive.policy.audit import AuditLog
from skydive.policy.gate import PASSWORD_FIELD, SafetyGate, keys_into_field, typed_chars
from skydive.system.telemetry import mask_inputs

ONE = "type 1 character (into a password field)"
PASTE = "paste the clipboard (into a password field)"
TYPING = ["press q", "press shift+b", "press 1", "press space", "hold q", "press option+p", "key z"]
NOT_TEXT = ["press return", "press tab", "press escape", "press left", "press shift", "press cmd+a", "hold shift"]


def client_refuses(c: dict) -> str | None:
    """The macOS client with a password field focused (Executor.entersText):
    a type line, or a press or hold of a character key or Space without Cmd
    or Control, or a paste, without `secure_ok`. It holds no keys here."""
    if c.get("secure_ok"):
        return None
    verb, _, arg = c["line"].partition(" ")
    if verb == "type":
        return "secure_field: the focused field is a password field; nothing was typed"
    if verb not in ("press", "hold"):
        return None
    keys = {k.strip().lower() for k in arg.replace(" ", "").split("+")}
    keys = {"cmd" if k == "rightcmd" else "control" if k == "rightcontrol" else k for k in keys}
    chars = {k for k in keys if len(k) == 1 or k == "space"}
    shortcut = bool(keys & {"cmd", "control"})
    if (chars and not shortcut) or (shortcut and "v" in keys):
        return "secure_field: the focused field is a password field; nothing was typed"
    return None


def keyed(out: dict, prefix: str) -> list[dict]:
    return [c for c in out["sent"] if c["line"] == prefix]


# ------------------------------------------------------------------ which keys are text


@pytest.mark.parametrize("line", TYPING)
def test_character_keys_put_text_into_the_field(line):
    assert keys_into_field(parse_line(line))
    assert typed_chars(parse_line(line)) == 1


@pytest.mark.parametrize("line", NOT_TEXT)
def test_return_tab_escape_arrows_modifiers_and_shortcuts_do_not(line):
    assert not keys_into_field(parse_line(line))


def test_paste_counts_and_held_keys_decide():
    assert keys_into_field(parse_line("press cmd+v")) and typed_chars(parse_line("press cmd+v")) == 0
    assert keys_into_field(parse_line("press control+v"))
    assert keys_into_field(parse_line("press rightcmd+v"))
    # `hold cmd` then `press v` pastes; `hold cmd` then `press a` selects all.
    assert keys_into_field(parse_line("press v"), held={"cmd"})
    assert not keys_into_field(parse_line("press a"), held={"cmd"})
    assert keys_into_field(parse_line("press a"), held={"shift"})
    # Two character keys at once type two characters.
    assert typed_chars(parse_line("press a+b")) == 2


@pytest.mark.parametrize("line", [*TYPING, "press cmd+v"])
def test_the_floor_asks_for_keys_into_a_password_field(line):
    assert SafetyGate.floor(parse_line(line), targets=[SECURE]) == PASSWORD_FIELD


@pytest.mark.parametrize("line", ["press tab", "press return", "press cmd+a", "press shift"])
def test_the_floor_does_not_call_other_keys_typing(line):
    assert SafetyGate.floor(parse_line(line), targets=[SECURE]) != PASSWORD_FIELD


# ------------------------------------------------------------------ a known password field


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_a_key_into_a_reported_password_field_asks(monkeypatch, path, mode):
    out: dict = {}
    ran, asked = asyncio.run(drive(monkeypatch, mode, path, ["press q"], focus=SECURE, out=out))
    assert asked == [ONE], asked
    assert ran == [] and keyed(out, "press q") == [], (ran, out["sent"])


@pytest.mark.parametrize("line", TYPING)
def test_every_typing_key_asks_with_a_focus_report(monkeypatch, line):
    ran, asked = asyncio.run(drive(monkeypatch, "background", "mcp", [line], focus=SECURE))
    assert asked == [ONE] and ran == [], (ran, asked)


def test_a_paste_into_a_password_field_asks(monkeypatch):
    """Cmd+V pastes the clipboard, which may hold a password (copied from a
    password manager): into a password field it is credential entry like
    typing it, so it asks. The clipboard is never shown."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", ["press cmd+v"], focus=SECURE, approve=True, out=out)
    )
    assert asked == [PASTE], asked
    assert [c.get("secure_ok") for c in keyed(out, "press cmd+v")] == [True]


@pytest.mark.parametrize(("hold", "key"), [("rightshift", "a"), ("rightoption", "p"), ("rightcmd", "v")])
def test_a_right_hand_modifier_held_keeps_the_password_field_focused(monkeypatch, hold, key):
    """A right-hand modifier is the modifier (`rightshift` is Shift): holding
    or letting go of it moves no focus, so a reported password field stays
    the focused element and the key typed or pasted into it asks. Read as a
    key that may move focus, it made the report stale and the key went
    unasked, without `secure_ok`, to a client that may not check."""
    out: dict = {}
    lines = [f"hold {hold}", f"press {key}", f"release {hold}"]
    ran, asked = asyncio.run(drive(monkeypatch, "background", "mcp", lines, focus=SECURE, approve=True, out=out))
    assert len(asked) == 1 and "(into a password field)" in asked[0], asked
    assert [c.get("secure_ok") for c in keyed(out, f"press {key}")] == [True]
    assert ran == lines, ran


@pytest.mark.parametrize("hold", ["cmd", "rightcmd"])
def test_a_paste_under_a_held_cmd_says_it_pastes(monkeypatch, hold):
    """`hold cmd` then `press v` pastes the clipboard as Cmd+V does. The
    question says so: "type 1 character" would ask about one key while the
    whole clipboard, which may hold a password, goes into the field."""
    out: dict = {}
    lines = [f"hold {hold}", "press v", f"release {hold}"]
    ran, asked = asyncio.run(drive(monkeypatch, "background", "mcp", lines, focus=SECURE, approve=True, out=out))
    assert asked == [PASTE + f" (held: {hold})"], asked
    assert ran == lines, ran


@pytest.mark.parametrize("line", NOT_TEXT)
def test_other_keys_into_a_password_field_never_ask_as_typing(monkeypatch, line):
    out: dict = {}
    ran, asked = asyncio.run(drive(monkeypatch, "background", "mcp", [line], focus=SECURE, approve=True, out=out))
    assert not any("password field" in a or "character" in a for a in asked), asked
    assert all("secure_ok" not in c for c in out["sent"]), out["sent"]


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_a_click_inside_a_reported_password_field_then_a_key_asks(monkeypatch, path, mode):
    ran, asked = asyncio.run(drive(monkeypatch, mode, path, [INSIDE, "press q"], meta={"secure_rects": [PASSWORD]}))
    assert asked == [ONE], asked
    assert ran == [INSIDE], ran


def test_after_a_yes_the_key_goes_once_with_secure_ok(monkeypatch):
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            ["press q"],
            focus=SECURE,
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [ONE] and ran == ["press q"], (ran, asked)
    assert [c.get("secure_ok") for c in keyed(out, "press q")] == [True]


def test_ordinary_keys_never_carry_secure_ok(monkeypatch):
    out: dict = {}
    lines = ["press q", "press shift+b", "press tab"]
    asyncio.run(
        drive(monkeypatch, "background", "mcp", lines, focus=dict(role="AXSearchField", title="Search"), out=out)
    )
    assert [c["line"] for c in out["sent"]] == lines
    assert all("secure_ok" not in c for c in out["sent"]), out["sent"]


def test_an_ordinary_field_does_not_ask_for_keys(monkeypatch):
    # Not Space: after a key the focus report is old, and Space on an
    # element the brain cannot name asks (it may press a button).
    lines = [line for line in TYPING if line != "press space"]
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", lines, focus=dict(role="AXSearchField", title="Search"))
    )
    assert asked == [] and ran == lines, (ran, asked)


# ------------------------------------------------------------------ adversarial sequences


def test_a_mixed_sequence_asks_for_each_character_and_not_for_tab(monkeypatch):
    """`press p`, `press a`, `press Tab` after a click inside a reported
    password field: each character asks and goes once, with secure_ok, after
    a yes (a typed key keeps focus in the field, as typed text does); Tab
    neither asks nor carries the flag."""
    out: dict = {}
    lines = [INSIDE, "press p", "press a", "press tab"]
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            lines,
            meta={"secure_rects": [PASSWORD]},
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [ONE, ONE], asked
    assert ran == lines, ran
    assert [(c["line"], c.get("secure_ok")) for c in out["sent"]] == [
        (INSIDE, None),
        ("press p", True),
        ("press a", True),
        ("press tab", None),
    ]


def test_a_mixed_sequence_with_only_a_focus_report_never_types_unasked(monkeypatch):
    """After a key the client's focus report is old (as after typed text), so
    the next key reaches the client unmarked; it refuses, and the brain
    asks. Every key that typed went with secure_ok."""
    out: dict = {}
    lines = ["press p", "press a", "press tab"]
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            lines,
            focus=SECURE,
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [ONE, ONE], asked
    assert ran == lines, ran
    # The client types nothing unmarked: a key it typed was sent with secure_ok.
    assert [c.get("secure_ok") for c in keyed(out, "press p")] == [True]
    assert [c.get("secure_ok") for c in keyed(out, "press a")] == [None, True]
    assert [c.get("secure_ok") for c in keyed(out, "press tab")] == [None]


def test_a_mixed_sequence_stops_at_the_first_no(monkeypatch):
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", ["press p", "press a", "press tab"], focus=SECURE, out=out)
    )
    assert asked == [ONE] and ran == [], (ran, asked)
    assert not any(c["line"] in ("press p", "press a") for c in out["sent"]), out["sent"]


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_keys_into_a_field_the_brain_learns_of_only_by_the_refusal_ask(monkeypatch, path, mode):
    """No focus report and no password-field rectangle: the client refuses
    the key, the brain asks; after a no nothing is sent again."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, mode, path, [INSIDE, "press q"], secure=True, refusal=client_refuses, out=out)
    )
    assert asked == [ONE], asked
    assert ran == [INSIDE], ran
    assert [c.get("secure_ok") for c in keyed(out, "press q")] == [None]  # refused once, never resent


@pytest.mark.parametrize(("path", "mode"), [(p, m) for p, m in EVERY if p != "insert"])
def test_after_the_refusal_and_a_yes_the_key_goes_again_with_secure_ok(monkeypatch, path, mode):
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            mode,
            path,
            [INSIDE, "press q", "press tab"],
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [ONE], asked
    assert ran == [INSIDE, "press q", "press tab"], ran
    assert [c.get("secure_ok") for c in keyed(out, "press q")] == [None, True]
    assert [c.get("secure_ok") for c in keyed(out, "press tab")] == [None]
    assert keyed(out, "press q")[-1]["action"]["asked"] is True


def test_after_the_refusal_the_next_key_asks_before_it_is_sent(monkeypatch):
    """Once refused, the brain plans focus as a password field: the next
    key asks first and goes once, with secure_ok."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            [INSIDE, "press p", "press a"],
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [ONE, ONE], asked
    assert [c.get("secure_ok") for c in keyed(out, "press p")] == [None, True]
    assert [c.get("secure_ok") for c in keyed(out, "press a")] == [True]


def test_a_hold_the_client_refuses_asks_without_calling_it_held(monkeypatch):
    """The gate counted the hold as down when it let it go; the client
    refused it, so the question must not say `(held: ...)`."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(monkeypatch, "background", "mcp", [INSIDE, "hold q"], secure=True, refusal=client_refuses, out=out)
    )
    assert asked == [ONE] and ran == [INSIDE], (ran, asked)


def test_the_clients_refusal_outranks_a_cmd_only_the_brain_thought_held(monkeypatch):
    """The client reports Cmd held, so the brain reads `press q` as Cmd+Q
    and lets it go; the client holds nothing and refuses it as typing. The
    refusal asks: a key line the client refused is never resent unasked."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            [INSIDE, "press q"],
            secure=True,
            refusal=client_refuses,
            state={"held": ["cmd"]},
            out=out,
        )
    )
    assert asked and all(a.startswith(ONE) for a in asked), asked
    assert [c.get("secure_ok") for c in keyed(out, "press q")] == [None]


def test_presses_split_across_turns_each_ask(monkeypatch):
    """A password typed over several turns: every key asks, in every turn,
    and none goes without secure_ok after the first refusal."""
    out: dict = {}
    turns = [[INSIDE, "press p"], ["press a"], ["press s", "press tab"]]
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "task",
            [],
            turns=turns,
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
            step_done=0.6,
        )
    )
    assert asked == [ONE, ONE, ONE], asked
    assert ran == [INSIDE, "press p", "press a", "press s", "press tab"], ran
    for key in ("press p", "press a", "press s"):
        assert keyed(out, key)[-1].get("secure_ok") is True, key
        assert all(c.get("secure_ok") is True for c in keyed(out, key)[1:]), key


def test_presses_split_across_turns_with_a_focus_report_each_ask(monkeypatch):
    turns = [["press p"], ["press a"], ["press s"]]
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "task",
            [],
            turns=turns,
            focus=SECURE,
            approve=True,
            secure=True,
            refusal=client_refuses,
            step_done=0.6,
        )
    )
    assert asked == [ONE, ONE, ONE], asked
    assert ran == ["press p", "press a", "press s"], ran


def test_confirmations_off_keys_go_through_unasked_like_typed_text(monkeypatch):
    """S-16 (b), pinned like test_known_gap_*: with confirmations off the
    password ask is an allow for keys as for typed text, and a client
    refusal is resent with secure_ok unasked."""
    out: dict = {}
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "mcp",
            [INSIDE, "press q"],
            secure=True,
            confirmations=False,
            refusal=client_refuses,
            out=out,
        )
    )
    assert asked == [] and ran == [INSIDE, "press q"], (ran, asked)
    assert [c.get("secure_ok") for c in keyed(out, "press q")] == [None, True]


# ------------------------------------------------------------------ never logged


def test_masking_hides_keys_that_type_and_keeps_the_rest():
    assert mask_inputs("press q") == "press [key]"
    assert mask_inputs("press shift+b\npress 1\nhold q\nrelease q\nkey z") == (
        "press [key]\npress [key]\nhold [key]\nrelease [key]\nkey [key]"
    )
    assert mask_inputs("press shift + b") == "press [key]"
    assert mask_inputs("press space") == "press [key]"
    assert mask_inputs("press plus") == "press [key]"
    assert mask_inputs("press shift+=") == "press [key]"
    assert mask_inputs("you declined press q") == "you declined press [key]"
    assert mask_inputs("press q (ok); press tab (ok)") == "press [key] (ok); press tab (ok)"
    for kept in ("press return", "press tab", "press escape", "press left", "press cmd+a", "press cmd+v", "hold shift"):
        assert mask_inputs(kept) == kept
    assert mask_inputs(mask_inputs("press q")) == "press [key]"  # idempotent


@pytest.mark.parametrize("refused", [False, True])
def test_keys_into_a_password_field_never_reach_the_log_or_any_event(monkeypatch, tmp_path, refused):
    """The run log (every event, the receipt included) and every event but
    the command itself carry `press [key]`, never the key."""
    out: dict = {}
    keys = ["press q", "press z", "hold q", "release q"]
    lines = [INSIDE, *keys] if refused else keys
    ran, asked = asyncio.run(
        drive(
            monkeypatch,
            "background",
            "task",
            lines,
            focus=None if refused else SECURE,
            secure=True,
            approve=True,
            refusal=client_refuses,
            out=out,
            cfg={"log_sessions": True, "runs_dir": str(tmp_path)},
        )
    )
    assert asked == [ONE, ONE, ONE], asked
    assert ran == lines, ran
    secrets = ("press q", "press z", "hold q", "release q", "held: q")
    leaks = [e for e in out["seen"] if e["type"] != "computer.commands" and any(k in json.dumps(e) for k in secrets)]
    assert leaks == [], leaks
    logs = list(tmp_path.glob("*.jsonl"))
    assert logs, list(tmp_path.iterdir())
    text = "\n".join(p.read_text() for p in logs)
    assert "press [key]" in text
    assert not any(k in text for k in secrets), [k for k in secrets if k in text]


@pytest.mark.parametrize(
    ("platform", "line", "held", "reason"),
    [
        ("macos", "press cmd+return", {"q"}, "sends: [key]+cmd+return"),
        ("macos", "press return", {"cmd", "q"}, "sends: [key]+cmd+return"),
        ("macos", "press cmd+delete", {"rightshift", "q"}, "deletes: [key]+cmd+delete+shift"),
        ("macos", "press cmd+shift+d", set(), "sends: cmd+d+shift"),  # a combo's own key stays
        ("windows", "press option+s", {"q"}, "sends: [key]+option+s"),
    ],
)
def test_a_shortcut_with_a_character_key_held_never_names_that_key(monkeypatch, tmp_path, platform, line, held, reason):
    """`hold q` typed a q, which may be part of a password (S-16). A send or
    delete shortcut pressed while it is down asks, and its reason goes to
    the audit log, the run log and the receipt: it says `[key]` for the
    held character, as the confirmation's `(held: ...)` does."""
    as_brain_host(monkeypatch, platform)
    audit = AuditLog(tmp_path, name="t")
    gate = SafetyGate(FakeDecider({"risk": 0}), audit=audit, platform=platform)
    gate.held |= held  # earlier `hold` lines that ran
    v = asyncio.run(gate.check(parse_line(line)))
    audit.close()
    assert (v.action, v.reason) == ("confirm", reason)
    text = (tmp_path / "t.jsonl").read_text()
    assert '"sends' in text or '"deletes' in text  # the decision is there, its evidence too
    assert not any(k in text for k in ("+q", "q+")), text
