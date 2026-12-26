"""Safety gate: allow / confirm / deny every command before it runs.

Order of checks:
1. Hard deny rules (dangerous shell text, typing into a terminal like `sudo`).
2. Always-confirm rules (key combos that delete files, send shortcuts,
   typed text with a line break: it presses Return mid-text, which can send
   a message).
3. Decider `risk` score for mutating commands, with a timeout; the offline
   heuristic answers if the decider is slow or fails. The question asks only
   about irreversible, high-risk actions: sending a message or email,
   deleting, purchases and payments, entering credentials. Everything else
   (holds, drags, pastes, quitting an app, ordinary clicks and typing) runs
   without a prompt.
4. Floor: a target element whose own name is a risky word (button "Delete
   selected", "Send", "Submit", "Pay") asks even on a low score, since the
   decider's score for the same press varies from call to call. The brain
   passes what the action lands on (`targets`): the table element under a
   pixel click, a drop or the pointer for hold/release mouse, and the
   focused element for Space and Return. A button in a dialog whose text is
   risky asks too, unless it backs out (Cancel). Without a table only the
   score and the client-reported focus apply.
A low risk score never overrides rules 1-2 or the floor.

Fast path (`fast_path=True`, the default): a first tier that answers in
only for what cannot send, delete, pay or sign in. It applies after rules 1-2
and only to element commands on an ordinary named text field (text field or
search field) of the accessibility table:
- `press #N` on it, which only moves focus;
- `type #N "..."` of one plain line into it.
Pixel clicks and pixel typing never take it. Never with a key or mouse
button held (chords), never for text with a line break, control or format
character, never for text areas (documents, terminals, editors), combo
boxes, password fields, unnamed elements, elements in a dialog, or a name,
label, placeholder, help or id that `fast_name_ok` does not clear (a risk
word, a credential, payment, identity or recovery stem in any language of
the lists, digits, or a script it does not cover). The name floor must be
empty too. Everything else takes the normal path.

`confirmations=False` (the user turned confirmations off) turns every
`confirm` into `allow`; deny rules still apply.

`platform` is the client's OS (session.create; None: the brain's own OS).
On Windows and Linux, Shift+Delete confirms and ctrl navigation combos skip
the risk check; the Windows shell deny rules apply to a Windows client, the
Linux ones (and Ctrl+Alt+Backspace / Ctrl+Alt+Delete confirming) to a Linux
client.

In dry-run nothing is injected, so `confirm` verdicts are reported as
"would ask" and the run continues. In live mode the user is asked in the
terminal and a missing answer counts as "no".
"""

from __future__ import annotations

import asyncio
import math
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple, TypeGuard

from skydive.control.grammar import (
    Command,
    command_element,
    describe_command,
    element_describe,
    element_dialog,
    element_name,
    element_names,
    element_role,
    quote,
)
from skydive.control.keys import KEY_CODES
from skydive.models.deciders import base as q
from skydive.models.deciders.base import Answer, Decider, MalformedDecision
from skydive.models.deciders.local import BACKS_OUT, LocalDecider, normalize, readings, risky
from skydive.policy.action import KINDS, NON_INPUT, unside
from skydive.policy.action import normalize as normalize_action
from skydive.policy.audit import AuditLog
from skydive.policy.categories import (
    ALWAYS_ASK,
    Category,
    Finding,
    categories,
    classify,
    opens_only,
    pastes,
    secure_field,
    under_opens_only,
)
from skydive.policy.never_touch import NeverTouch
from skydive.policy.recipient import TargetCheck
from skydive.system.platforms import resolve_platform
from skydive.system.types import Frame

# Running a script straight from the network, however it is spelled (by a
# shell, or by an interpreter reading its program from the download):
# - piped into a shell later on the same line (`curl x | sh`, `| /bin/bash`,
#   `| tee f | sh`), also behind a wrapper (`| env -i sh`, `| xargs sh`,
#   `| nohup bash`, `| (sh)`, `| $SHELL`) or through output process
#   substitution (`curl x > >(sh)`, `curl -o >(bash) x`);
# - handed to a shell, eval or source through $(...), `...`, <(...) or zsh's
#   =(...), wherever the fetch sits inside it (`sh -c "$(curl x)"`,
#   `sh -c "$(echo; curl x)"`, `bash <(exec curl x)`, `zsh =(curl x)`).
# The shell name ends at a word boundary, so checking a download
# (`curl x | shasum`) is not denied. The pipe scan stops at a line break, so
# prose or a Markdown table that mentions curl and bash on different lines is
# not denied (a trailing `\` continues the line: normalize_for_deny joins it),
# and an empty pipe segment (`| curl | 8.4 | | bash |`, a one-line table) is
# not a pipe into bash.
# Cost: the pipe scan stops at the next curl/wget (whose own match covers the
# rest), and the substitution scan stops at the next shell word and skips
# whole $(...) groups, so text is not rescanned from many starts. The slowest
# input found (`sh$(` repeated, every group left open) takes about 9 ms at
# the 2,000-character `type` cap.
_SHELL = r"(?:(?:ba|z|da|k|a|c|tc|mk|ya)?sh|fish)\b"
# Interpreters that run a program read from stdin or a file argument just
# like a shell: `curl x | python3`, `| perl`, `| node -`, `python3 <(curl x)`.
_INTERP = r"(?:python(?:[23](?:\.\d+)?)?|perl|ruby|node(?:js)?|php|osascript)\b"
# Flags that keep the interpreter reading its program from stdin. Excluded:
# c, e, m, n, p, r, which take the program from an argument (`-c`, `-e`,
# `-m json.tool`, `-r`) or treat stdin as data (`perl -ne`, `ruby -p`).
_STDIN_FLAG = r"\s+-[A-Zabdfghijkloqstuvwxyz0-9]+"
# The interpreter then stops (end of the command, `;`, `&`, `|`, `)`) or
# reads the program from `-`, possibly followed by its arguments.
_STDIN_PROGRAM = rf"{_INTERP}(?:{_STDIN_FLAG})*(?:\s+-(?=\s|$)[^;&|)\r\n]*)?\s*(?=$|[;&|)\r\n])"
_FETCH = r"\b(?:curl|wget)\b"
# Programs that run the command after them: `| env -i sh`, `| xargs -0 sh -c`.
_WRAP = (
    r"(?:env|command|exec|nohup|xargs|busybox|nice|setsid|time|stdbuf|timeout|sudo|doas|"
    r"caffeinate|unbuffer)"
)
_PIPE = r"(?<!\|)(?<!\|\s)\|(?!\|)&?"
_TARGET = (
    rf"[({{]?\s*(?:(?:[\w./-]*/)?{_WRAP}\b[^|;&()\r\n]*?\s)?"
    rf"(?:(?:[\w./-]*/)?{_SHELL}|\$\{{?SHELL\b|(?:[\w./-]*/)?{_STDIN_PROGRAM})"
)
_OPEN = r"(?:\$\(|<\(|(?<![\w\]])=\(|`)"
_STARTER = rf"(?:\b{_SHELL}|\beval\b|\bsource\b|(?:^|(?<=[\s;&|(]))\.(?=\s))"
# Between the shell word and the substitution: no ; & | or line break outside
# a $(...) group, and no second shell word (its own match starts there).
_BETWEEN = (
    rf"(?:(?!{_OPEN}|{_STARTER})[^;&|\r\n]"
    r"|(?:\$\(|<\(|(?<![\w\]])=\()[^)]*+\)|`[^`]*+`)*?"
)
_REMOTE_SCRIPT = (
    rf"{_FETCH}(?:(?!{_FETCH})[^\r\n])*?(?:{_PIPE}|>\()\s*{_TARGET}"
    rf"|{_STARTER}{_BETWEEN}{_OPEN}[^)`]*?{_FETCH}"
    # The download is the interpreter's program: `python3 <(curl x)`,
    # `node -e "$(curl x)"`, `perl -e "$(curl x)"`. A download passed as a data
    # argument after a script (`python3 tool.py "$(curl x)"`) is not.
    rf"|\b{_INTERP}(?:\s+-[\w-]+)*\s+[\"']?{_OPEN}[^)`]*?{_FETCH}"
)
# A forced recursive rm, however its flags are written: `rm -rf`, `rm -r -f`,
# `rm -fR`, `rm --recursive --force`, flags after the path (`rm ~ -rf`, GNU
# reads them anywhere). Both flags must sit in the same shell command, so
# `rm -r old; ls -f` and plain `rm -r` or `rm -f` are not denied.
_RM_FORCED_RECURSIVE = r"\brm\b(?=[^;&|\r\n]*\s(?:-[a-z]*r|--recursive\b))(?=[^;&|\r\n]*\s(?:-[a-z]*f|--force\b))"
# A payload decoded on the spot and run: `echo <b64> | base64 -d | sh`,
# `base64 --decode f | python3`, `openssl base64 -d < f | bash`. Decoding alone
# (`base64 -d f > out.bin`) is not denied.
_DECODER = r"\b(?:g?base64|openssl)\b"
# Each scan stops at the next decoder word (its own match covers the rest), so
# repeated text is not rescanned from every start.
_DECODE_TO_RUN = (
    rf"{_DECODER}(?:(?!{_DECODER})[^|\r\n])*?\s(?:-d|-D|--decode)\b"
    rf"(?:(?!{_DECODER})[^\r\n])*?{_PIPE}\s*{_TARGET}"
)
# A download saved to a file and run later on the same line:
# `curl -o /tmp/a URL; sh /tmp/a`, `curl -fsSL URL -o i.sh && bash i.sh`,
# `wget -qO f URL; zsh f`, `curl URL > i.sh && python3 i.sh`. Saving a
# download without running it (`curl -o report.pdf URL`) is not denied.
# Cost: both scans stop at the next curl/wget and the file name is matched
# possessively; the slowest input found (one curl followed by ~500 `-o x`
# flags at the 2,000-character `type` cap) takes about 20 ms.
_DOWNLOAD_THEN_RUN = (
    rf"{_FETCH}(?:(?!{_FETCH})[^\r\n])*?(?:\s-[a-zA-Z]*[oO]\s*|\s--output(?:-document)?(?:=|\s+)|>\s*)"
    rf"(?P<dl>[^\s;&|<>]++)(?:(?!{_FETCH})[^\r\n])*?(?:;|&&?|\|\|)\s*"
    rf"(?:(?:[\w./-]*/)?(?:{_SHELL}|{_INTERP})\s+(?:-\S+\s+)*+|\.\s+|source\s+)(?P=dl)(?=\s|$|[;&|)])"
)
# Admin rights through AppleScript (`do shell script ... with administrator
# privileges`) is sudo by another name.
_APPLESCRIPT_ADMIN = r"\bwith\s+administrator\s+privileges\b"
# find deleting everything under the home folder or the root: `find ~ -delete`,
# `find / -delete`, `find "$HOME" -delete`. A narrower path is left to the risk check.
_FIND_DELETE_ALL = r"""\bfind\s+(?:~/?|/|"?\$\{?HOME\}?/?"?)(?=\s)[^;&|\r\n]*\s-delete\b"""
DENY_TEXT = re.compile(
    rf"({_RM_FORCED_RECURSIVE}|\bsudo\b|\bmkfs\b|\bdd\s+if=|:\(\)\s*\{{|"
    rf"{_REMOTE_SCRIPT}|{_DECODE_TO_RUN}|{_DOWNLOAD_THEN_RUN}|{_APPLESCRIPT_ADMIN}|{_FIND_DELETE_ALL}|"
    r"\bdiskutil\s+erase|csrutil\s+disable)",
    re.I | re.M,
)
# Match command positions (including shell wrappers and pipelines) instead
# of blocking ordinary prose such as "please format the report".
WINDOWS_DENY_TEXT = re.compile(
    r"""(?:^|[;&|({'\r\n"]|\b(?:cmd|powershell|pwsh)(?:\.exe)?\s+(?:[/-]\w+\s+)*)\s*
        @?(?:(?:[a-z]:)?[\\/\w.-]*[\\/])?
        (?:
            (?:del|erase|rd|rmdir|deltree|diskpart|shutdown|taskkill|bcdedit|cipher\s+/w|
               remove-item|ri|rm|clear-disk|initialize-disk|format-volume|remove-partition|
               remove-volume|stop-computer|restart-computer|stop-process|invoke-expression|iex)
               (?:\.exe)?(?=[\s/;"']|$)
          | format(?:\.com|\.exe)?\s+(?:[a-z]:|/)
          | sc(?:\.exe)?\s+delete\b
          | reg(?:\.exe)?\s+(?:delete|import|restore)\b
          | vssadmin(?:\.exe)?\s+delete\b
          | (?:powershell|pwsh)(?:\.exe)?\s+(?:-\w+\s+)*-e(?:nc(?:odedcommand)?)?\s
        )""",
    re.I | re.X,
)
# Windows: Shift+Delete deletes files without the Recycle Bin. Like the macOS
# list below, only deleting asks; locking, Run and closing an app do not.
WINDOWS_CONFIRM_COMBOS = [{"shift", "forwarddelete"}]
# Linux: DENY_TEXT above already covers sudo, rm -rf, mkfs, dd and pipe-to-sh.
# This adds commands that gain root, power off, or wipe disks, matched only in
# command position (start of text or after a shell separator), like Windows.
# Wrapper words that run the next word as a command (env, nohup, exec, time,
# command, nice, setsid) and shell variable assignments (LANG=C) may come
# first, chained and with their own options.
LINUX_DENY_TEXT = re.compile(
    r"""(?:^|[;&|(`\r\n]|\$\()\s*
        (?:[a-z_]\w*=\S*\s+)*
        (?:(?:(?:/usr)?/s?bin/)?
           (?:env(?:\s+(?:-u\s*\S+|-\S*|[a-z_]\w*=\S*))*
            | nohup
            | exec(?:\s+(?:-a\s+\S+|-[cl]+))*
            | time(?:\s+(?:-[a-z]+|--\S+))*
            | command(?:\s+-[pv]+)*
            | nice(?:\s+(?:-n\s*-?\d+|-\d+|--adjustment=-?\d+))*
            | setsid(?:\s+-[a-z]+)*
           )\s+(?:[a-z_]\w*=\S*\s+)*)*
        (?:(?:/usr)?/s?bin/)?
        (?:
            (?:pkexec|doas|run0|shutdown|reboot|poweroff|halt|wipefs|shred|fdisk|sfdisk|parted|
               mkswap|blkdiscard)(?=[\s;&|)]|$)
          | su(?:\s+-[a-z]*|\s+root\b)?(?=\s*(?:[;&|)]|$))
          | systemctl\s+(?:poweroff|reboot|halt|kexec|isolate)\b
          | loginctl\s+(?:poweroff|reboot|halt|kexec|suspend|hibernate)\b
          | busybox\s+(?:reboot|poweroff|halt)\b
          | init\s+[06]\b
          | kill(?:all)?\s+-(?:9|kill)\s+-1\b
          | chmod\s+-[a-z]*r[a-z]*\s+\S+\s+/(?:\s|$)
          | chown\s+-[a-z]*r[a-z]*\s+\S+\s+/(?:\s|$)
        )
      | >\s*/dev/(?:sd|hd|vd|xvd|nvme|mmcblk)""",
    re.I | re.X,
)
# Linux: Shift+Delete deletes files without the Trash in file managers, and
# Ctrl+Alt+Backspace / Ctrl+Alt+Delete can end the session or reboot. Locking
# the screen (super+l) does not ask, like Windows.
LINUX_CONFIRM_COMBOS = [
    {"shift", "forwarddelete"},
    {"control", "option", "delete"},
    {"control", "option", "forwarddelete"},
]


def normalize_for_deny(text: str) -> str:
    """Undo shell obfuscation for the deny check only; the typed text is unchanged."""
    out = re.sub(r"\$\{IFS\}|\$IFS", " ", text)
    # A backslash before a line break continues the command on the next line.
    out = re.sub(r"\\\r?\n", " ", out)
    # Quotes inside or around a bare word vanish in the shell: ba''sh,
    # b"a"sh, 'sh' and $'curl' run bash, sh and curl.
    out = re.sub(r"\$'([\w./-]*)'", r"\1", out)
    out = re.sub(r"""(['"])([\w./-]*)\1""", r"\2", out)
    # The shell drops a backslash before a letter or digit: s\udo runs sudo.
    return re.sub(r"\\(?=[A-Za-z0-9])", "", out)


def normalize_windows_for_deny(text: str) -> str:
    """Undo cmd caret (^) and PowerShell backtick (`) obfuscation; keep backslashes."""
    out = re.sub(r"[\^`]\r?\n", " ", text)
    out = re.sub(r"""(['"])([\w./-]*)\1""", r"\2", out)
    return re.sub(r"[\^`](?=[A-Za-z0-9_.-])", "", out)


# Move to Trash, Empty Trash, delete immediately: deleting files.
CONFIRM_COMBOS = [
    {"cmd", "delete"},
    {"cmd", "shift", "delete"},
    {"cmd", "option", "delete"},
]
# Send shortcuts: Cmd+Return sends in Mail replies, Messages, Slack, Gmail and
# Outlook; Cmd+Shift+D is Mail's Send. Windows and Linux: Ctrl+Enter (Outlook,
# Gmail, Teams) and Alt+S (Outlook).
SEND_COMBOS = [{"cmd", "return"}, {"cmd", "shift", "d"}]
WINDOWS_SEND_COMBOS = [{"control", "return"}, {"option", "s"}]
# Keys that act on whatever has keyboard focus: Space and Return press a
# focused button. They are risk-checked, and the name floor reads the focused
# element (the table element of the last `focus #N` / `type #N`, and the
# client's `ax_focus` report).
FOCUS_KEYS = {"return", "space"}
SAFE_KEYS = {"up", "down", "left", "right", "tab", "escape", "pageup", "pagedown", "home", "end"}


def is_focus_key(cmd: Command) -> bool:
    """`press` or `hold` of Space or Return: it presses whatever has focus."""
    if cmd.verb == "press":
        return bool(set(cmd.args["keys"]) & FOCUS_KEYS)
    return cmd.verb == "hold" and cmd.args.get("key") in FOCUS_KEYS


# Characters that type as Return: line feed and carriage return, Enter
# (U+0003), the other line breaks Python splits lines on (vertical tab, form
# feed, file/group/record separators, next line) and the Unicode line and
# paragraph separators.
LINE_BREAKS = frozenset("\n\r\x03\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")
MODIFIER_KEYS = {"cmd", "control", "option", "shift", "fn"}
CHORD_MODIFIERS = {"cmd", "control", "option"}
# Verdict stages whose ask holds with confirmations off: the user's per-app
# policy (asked on purpose), ask-when-unsure (its own off switch), and a stage
# that raised (it could not judge the line: D-007, fail closed).
HOLDS_WITH_CONFIRMATIONS_OFF = frozenset({"app_policy", "unsure", "error"})


# A floor reason: Space, Return or text would reach whatever has focus, and
# nothing reported what that is (the gate asks).
FOCUS_UNKNOWN = "the focused element is unknown"
# Roles named by a page's or window's title, not by an action: their names
# never make the name floor ask (seen live: Chrome's focus report named the
# web area "httpbin.org/forms/post - Google Chrome", and "post" asked as a
# send). Buttons, links and groups keep their names.
DOCUMENT_ROOTS = frozenset({"webarea", "window", "application", "document"})


def _split_piece(cmd: Command) -> bool:
    """A key or typing line shown back as another line it came from: a piece
    of a typed line the planner split (grammar._enter_split). Keys and text
    carry no coordinates, so nothing else rewrites them."""
    return cmd.verb in ("press", "type", "el_type") and bool(cmd.source) and cmd.source != cmd.raw


def has_line_break(text: str) -> bool:
    return any(ch in LINE_BREAKS for ch in text)


def presses_focus(cmd: Command) -> bool:
    """Space or Return reaching whatever has focus: `press`/`hold` of the
    key, or typed text with a space or a line break in it."""
    if is_focus_key(cmd):
        return True
    return cmd.verb in TEXT_VERBS and (" " in cmd.args["text"] or has_line_break(cmd.args["text"]))


def leaves_field_at(text: str) -> int:
    """Where typed text can first move focus out of the field, or -1: Tab,
    backtab (U+0019), Escape and every other control character but a line
    break (a line break presses the focused element; it is checked apart)."""
    for i, ch in enumerate(text):
        if ch not in LINE_BREAKS and unicodedata.category(ch) == "Cc":
            return i
    return -1


def _types_after_leaving(text: str) -> bool:
    """Text that types on after a Tab, Escape or other key that can move
    focus: the rest goes to an element the brain cannot name, which may be a
    password field (a space or line break there presses it)."""
    i = leaves_field_at(text)
    return i >= 0 and any(ch in LINE_BREAKS or unicodedata.category(ch) != "Cc" for ch in text[i + 1 :])


_unside = unside  # rightcmd -> cmd (policy/action.py)


def typed_key(ch: str) -> str:
    """The key a typed character goes down as, for chords under held keys."""
    if ch in LINE_BREAKS:
        return "return"
    return {" ": "space", "\t": "tab"}.get(ch, ch.lower())


# Navigation / clipboard / view combos that cannot send, delete or buy anything.
SAFE_COMBOS = [
    {"cmd", "l"},
    {"cmd", "t"},
    {"cmd", "f"},
    {"cmd", "c"},
    {"cmd", "a"},
    {"cmd", "z"},
    {"cmd", "space"},
    {"cmd", "tab"},
    {"cmd", "shift", "t"},
    {"cmd", "r"},
    {"cmd", "["},
    {"cmd", "]"},
    {"cmd", "="},
    {"cmd", "+"},
    {"cmd", "-"},
    {"shift", "tab"},
    {"cmd", "shift", "tab"},
    {"control", "tab"},
    {"control", "shift", "tab"},
]
# Windows and Linux use these (the session's platform; ctrl is "control",
# alt "option", the Windows or Super key "cmd" after normalize_key).
WINDOWS_SAFE_COMBOS = [{"control", key} for key in ("l", "t", "f", "c", "a", "z", "r", "tab", "=", "+", "-")] + [
    {"shift", "tab"},
    {"option", "tab"},
    {"control", "shift", "tab"},
    {"control", "shift", "t"},
]
CHECK_VERBS = {"click", "double", "drag", "type", "press", "el_press", "el_type", "open"}
# Element commands are gated like the pixel commands they replace: `press #N`
# like a click (always risk-checked, with the element's role and name in the
# question), `type #N "..."` like type (deny rules too). `focus #N` only moves
# keyboard focus inside the target app, like a move: no risk check.
TEXT_VERBS = {"type", "el_type"}
# The floor's reason for typed text into a password field (SafetyGate.floor).
PASSWORD_FIELD = "types into a password field"
# Keys that put a character into the focused field: every one-character key
# name and Space (S-16). Under Cmd or Control a key is a shortcut instead;
# Shift and Option still type (Option+P is π on a Mac).
CHAR_KEYS = frozenset(k for k in KEY_CODES if len(k) == 1) | {"space"}
SHORTCUT_MODIFIERS = frozenset({"cmd", "control"})
# Lines that can put text into a password field, and so may carry
# `secure_ok` or be refused with `secure_field`: typed text, and a `press`
# or key `hold` that types a character or pastes (keys_into_field).
SECURE_VERBS = TEXT_VERBS | {"press", "hold"}


def line_keys(cmd: Command) -> set[str]:
    """The keys a `press` or key `hold` itself puts down (right-hand
    modifiers as the modifier), or none."""
    if cmd.verb == "press":
        return {_unside(k) for k in cmd.args["keys"]}
    if cmd.verb == "hold" and cmd.args.get("key") not in (None, "mouse"):
        return {_unside(cmd.args["key"])}
    return set()


def typed_chars(cmd: Command, held: Iterable[str] = ()) -> int:
    """How many characters a `press` or key `hold` types into the focused
    field: its own character keys (`press a`, `press shift+b`, `press 1`,
    `press space`, `hold a`), none under Cmd or Control (with `held`, keys
    already down: `hold cmd` then `press a` is a shortcut)."""
    keys = line_keys(cmd)
    if not keys or (keys | {_unside(k) for k in held}) & SHORTCUT_MODIFIERS:
        return 0
    return len(keys & CHAR_KEYS)


def keys_into_field(cmd: Command, held: Iterable[str] = ()) -> bool:
    """A `press` or key `hold` that puts text into the focused field: it
    types a character, or pastes the clipboard (Cmd+V; Control+V), which may
    hold a password. Return, Tab, Escape, arrows, a lone modifier and other
    shortcuts do not (S-16)."""
    keys = line_keys(cmd)
    return bool(keys) and (typed_chars(cmd, held) > 0 or pastes(frozenset(keys | {_unside(k) for k in held})))


def shown_combo(keys: Iterable[str], shortcut: Iterable[str]) -> str:
    """`keys`, down together, as a reason or evidence names them: a
    character key down besides `shortcut` (the combo that matched) typed a
    character, maybe part of a password (S-16). Reasons and evidence go to
    the audit log, the run log and the receipt, so it reads [key], as the
    confirmation's `(held: ...)` does."""
    from skydive.system.telemetry import KEY_PLACEHOLDER

    hit = set(shortcut)
    return "+".join(sorted(k if k in hit or k not in CHAR_KEYS else KEY_PLACEHOLDER for k in keys))


def types_into_field(cmd: Command, held: Iterable[str] = ()) -> bool:
    """Typed text, or keys that put text into the focused field."""
    return cmd.verb in TEXT_VERBS or keys_into_field(cmd, held)


# Fast path (first tier). Pressing an ordinary text field by its element id
# only moves focus, and one line typed into it by id cannot send, delete or
# pay: Return, a send shortcut or a button press does that, and those are
# checked on their own. Element commands only: the client re-reads the
# element before acting, while a pixel click can land on an unnamed button
# inside a field, a truncated table can mislead the hit test, and a page can
# fake a text role. AXTextArea is left out (documents, terminals, code
# editors), and so is AXComboBox (a select-style combo box picks an option,
# such as Delete, from one typed letter).
FAST_INPUT_ROLES = {"AXTextField", "AXSearchField"}
FAST_VERBS = {"el_press", "el_type"}
# A fast line goes to the client with `ax_only`: if the field refuses AX
# focus, the client refuses the line with this error instead of clicking or
# typing at the element's centre, and the brain checks it the normal way.
AX_FOCUS_FAILED = "ax_focus_failed"
# A client that can tell the focused element is a password field (the macOS
# one) refuses a `type` line into it with this error unless the line carries
# `secure_ok`: the brain's gate let it into a password field (S-16). The
# brain then plans focus as a password field, asks, and sends it again.
SECURE_FIELD = "secure_field"
# Names of fields that take credentials, payment, identity or recovery
# details. Matched as substrings of every `readings()` copy of every name
# (normalized, casefolded, marks stripped, lookalike letters as Latin), so a
# compound like Kartennummer or Bestätigungscode matches its stem. Broad on
# purpose: a false match only costs one decider call.
_SENSITIVE_LATIN = (
    # password, user name, sign-in, email, account
    "pass|pwd|kennw|wachtw|hasł|hasl|contrase|senha|mot de passe|mdp|parola|"
    "user|benutzer|utilisateur|usuari|utilizador|utente|gebruiker|użytkown|uzytkown|nutzer|"
    "login|log in|logon|sign in|signin|anmeld|einlogg|identifiant|connexion|inloggen|accedi|"
    "mail|courriel|correo|account|konto|compte|cuenta|conta|conto|rekening|"
    # card, card security code, bank
    "card|karte|karten|carte|tarjeta|cartão|cartao|carta|kaart|karta|karty|"
    "cvv|cvc|csc|cvn|cid|cryptogramme|prüfziffer|pruefziffer|iban|swift|routing|sort code|bank|"
    # codes: OTP, verification, security
    "code|codice|código|codigo|kod|otp|one-time|one time|einmal|"
    "verif|bestätig|bestatig|vérif|weryfik|controll|"
    "secur|sécur|segur|sicher|sicur|beveilig|bezpiecz|"
    "token|secret|geheim|segredo|secreto|private|privat|privé|privad|"
    # crypto wallet recovery
    "seed|recover|recuper|récupér|wiederherst|herstel|odzysk|ripristin|phrase|mnemonic|wallet|"
    # card expiry and holder
    "expir|ablauf|gültig|gultig|verval|vencim|caducid|validade|scadenz|ważno|wazno|"
    "valid thru|valid until|mm/yy|mm / yy|mm/aa|mm/jj|"
    "holder|inhaber|titulaire|titular|titolare|kaarthouder|posiadacz|"
    # digit and OTP-style boxes
    "digit|ziffer|chiffre|dígito|digito|cifra|cijfer|cyfr|"
    # phone, address, identity, numbers
    "phone|telefon|téléphone|teléfono|telefone|telefoon|mobil|handy|cell|"
    "address|adress|adresse|direcci|endereç|endereco|indirizz|adres|"
    "birth|geburt|naissance|nacimiento|nascimento|urodz|"
    "passport|passeport|pasaporte|reisepass|paszport|"
    "social security|ssn|steuer|fiscal|tax|nif|cpf|dni|pesel|"
    "number|nummer|numéro|número|numero|numer|"
    # payment
    "credit|crédit|crédito|kredit|debit|débit|billing|payment|zahlung|paiement|pago|pagamento|pagament|płatn|platn|"
    "auth|2fa|mfa|two-factor|two factor|"
    # more Latin-script languages: password (es clave, tr şifre, id sandi,
    # sv lösenord, fi salasana, cs/sk heslo, hu jelszó, vi mật khẩu), card
    # (tr kart, id kartu, vi thẻ), German bank code (BLZ), security
    # questions (maiden name, answer, respuesta, Antwort, réponse)
    "clave|sifre|şifre|sandi|losenord|lösenord|salasana|heslo|jelsz|mat khau|mật khẩu|"
    "kart|kartu|thẻ|blz|maiden|answer|respuesta|antwort|reponse|réponse"
)
_SENSITIVE_OTHER = (
    # ru
    "карт|код|пароль|парол|пин|пошт|пользоват|логин|учетн|учётн|почт|счет|счёт|банк|телефон|адрес|номер|"
    "подтвержд|провер|безопасн|срок|действ|держател|владел|восстанов|фраз|секрет|ключ|оплат|платеж|платёж|"
    # ar
    "بطاق|رمز|كود|كلمة المرور|كلمة السر|مستخدم|حساب|بريد|هاتف|جوال|عنوان|رقم|تحقق|أمان|امان|انتهاء|"
    "صلاحية|حامل|سري|استرداد|استعادة|عبارة|مفتاح|دفع|"
    # hi
    "कार्ड|कोड|पासवर्ड|उपयोगकर्ता|यूज़र|यूजर|पिन|खाता|ईमेल|फ़ोन|फोन|मोबाइल|पता|नंबर|संख्या|सत्यापन|"
    "सुरक्षा|समाप्ति|धारक|ओटीपी|पुनर्प्राप्ति|वाक्यांश|"
    # zh (simplified, traditional)
    "卡|码|碼|密|用户|用戶|帐|账|帳|户|戶|邮|郵|电话|電話|手机|手機|地址|号|號|验证|驗證|安全|"
    "有效期|持卡|助记|助記|恢复|恢復|私钥|私鑰|支付|"
    # ja
    "カード|コード|パスワード|ユーザ|暗証|口座|メール|携帯|住所|番号|認証|確認|セキュリティ|有効期限|"
    "名義|秘密|復元|リカバリ|シード|フレーズ|"
    # ko
    "카드|코드|비밀번호|암호|사용자|아이디|계좌|이메일|메일|전화|휴대|주소|번호|인증|확인|보안|유효|만료|"
    "소유자|명의|복구|시드|문구|비밀"
)
SENSITIVE_FIELD = re.compile(rf"{_SENSITIVE_LATIN}|{_SENSITIVE_OTHER}|\b(pin|key|keys|id|ids|dob|otp)\b")
# Scripts of the languages the word lists cover. A name in any other script
# (Greek, Thai, Hebrew ...) is not understood, so it takes the normal path.
_KNOWN_SCRIPTS = ("LATIN", "CYRILLIC", "ARABIC", "DEVANAGARI", "CJK", "HIRAGANA", "KATAKANA", "HANGUL")


def fast_name_ok(text: str) -> bool:
    """True only for a field name the fast path understands and that names
    nothing sensitive. Fails closed: digits (OTP boxes such as "Digit 1"),
    fewer than two letters, letters from a script the lists do not cover,
    Latin mixed with Cyrillic or Greek (Сard with a Cyrillic С), a risk word
    or a sensitive stem in any reading."""
    n = normalize(text)
    letters = [ch for ch in n if ch.isalpha()]
    if len(letters) < 2 or any(unicodedata.category(ch) == "Nd" for ch in n):
        return False
    scripts = set()
    for ch in letters:
        name = unicodedata.name(ch, "")
        script = next((s for s in _KNOWN_SCRIPTS if name.startswith(s)), None)
        if script is None:
            return False
        scripts.add(script)
    if "LATIN" in scripts and "CYRILLIC" in scripts:
        return False
    if risky(text):
        return False
    return not any(SENSITIVE_FIELD.search(r) for r in readings(text))


def plain_line(text: str) -> bool:
    """One line of plain text: no line break, no control character (Tab,
    Escape, backtab ...) and no format character (zero-width, bidi)."""
    return not has_line_break(text) and not any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text)


class DeciderRequired(ValueError):
    """Drive mode needs a safety model that can see the screen (D-012)."""

    # Settings > Agent is the Mac app's model tab (SettingsTabs.swift). With
    # no OpenAI key, a keyed planner that takes images is the checker
    # (keys.usable_decider), so any such model works, not only OpenAI's.
    MESSAGE = (
        "Drive needs a safety model that can see the screen. In Settings > Agent, pick a model that takes "
        "images and add its API key, or use Background or Dry Run."
    )

    def __init__(self, message: str = MESSAGE):
        super().__init__(message)


def decider_sees_screen(decider: object) -> bool:
    """A model decider that looks at the screenshot: not the offline keyword
    check, not a text-only model, not a structured decider on a provider
    that takes no images (D-012)."""
    if decider is None or isinstance(decider, LocalDecider) or getattr(decider, "text_only", False):
        return False
    provider = getattr(decider, "provider", None)
    return provider is None or bool(getattr(provider, "supports_images", True))


# Roles where typing goes; a press on one only moves focus (D-012: never blind).
TEXT_INPUT_ROLES = {"AXTextField", "AXSearchField", "AXTextArea"}


def blind_action(cmd: Command, under: str = "", targets: Sequence[dict] = (), mouse_held: bool = False) -> str:
    """What a click-like action is when no model watches it, or "" (D-012):
    clicks, button presses, drops and mouse releases; Return or Space outside
    a search field; web and mail links. Typing into fields, focusing text
    fields, scrolling and moving are not blind."""
    el = command_element(cmd)
    target = el if el else (targets[0] if targets else None)
    role = str(target.get("role") or "") if isinstance(target, dict) else ""
    if cmd.verb in ("click", "double"):
        return "a click"
    if cmd.verb == "el_press":
        return "" if role in TEXT_INPUT_ROLES else "a button press"
    if cmd.verb == "drag":
        return "a drop"
    if cmd.verb in ("hold", "release") and cmd.args.get("key") == "mouse":
        return "a mouse button press" if cmd.verb == "hold" else "a mouse release"
    if cmd.verb == "release" and cmd.args.get("key") == "all" and mouse_held:
        return "a mouse release"
    if is_focus_key(cmd):
        return "" if role == "AXSearchField" else "Return or Space outside a search field"
    if cmd.verb == "open" and SCHEME_LINK.match(str(cmd.args.get("text", ""))):
        return "a link"
    return ""


SCHEME_LINK = re.compile(r"^(?:https?|mailto):", re.I)


class RiskResult(NamedTuple):
    score: float | None  # 0..1, None when no usable score
    ms: float
    backend: str
    seen: bool  # a decider that sees the screen gave the score (D-012)
    aligned: float | None = None  # its probability that the action is part of the task (T5.6)


@dataclass
class Verdict:
    action: str  # allow | confirm | deny (the wire's names; `outcome` says ask for confirm)
    reason: str = ""
    risk: float | None = None  # normalized 0..1
    decision_ms: float | None = None
    backend: str = ""
    fast: bool = False  # allowed by the fast path, without a decider call
    # The pipeline stage that decided (STAGES, or "error" when a stage failed
    # and the gate asked), the action's categories and the evidence for them
    # (policy/categories.py). App text in evidence is marked untrusted.
    stage: str = ""
    categories: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    # The user's answer when the gate asked (True: approved); None: not asked.
    answered: bool | None = None
    # A send's pre-send target check (policy/recipient.py): "match: ..." or
    # "unsure: ..." for the confirmation, "mismatch: ..." when it denied.
    target_check: str = ""
    # What the line would have been without ask-when-unsure (T8.4): a later
    # line of the same streamed batch whose uncertain target the user already
    # answered for falls back to it instead of asking again.
    before_unsure: Verdict | None = field(default=None, repr=False, compare=False)
    # The risk score the verdict was judged with, when a decider was asked:
    # a line judged again on the focus a report then named keeps it
    # (`known_risk`) instead of asking the decider a second time.
    scored: RiskResult | None = field(default=None, repr=False, compare=False)

    @property
    def outcome(self) -> str:
        """allow, ask or deny: the policy's own words (M5)."""
        return "ask" if self.action == "confirm" else self.action


# The rule pipeline (M5, T5.2), in order. The first stage that decides ends
# it; a later stage only ever tightens an allow.
# 1. hard_deny: dangerous shell text and the rules that never run.
# 2. floor: what always asks (delete and send shortcuts, multiline typing,
#    a target named send/delete/pay/credentials, an unknown focus), the same
#    floor the clients mirror.
# 3. classifier: the risk score (model decider, offline heuristic as the
#    backstop) with the action's categories as evidence; the fast path.
# 4. alignment: is the action part of the task (T5.6).
# 5. app_policy: the user's per-app policy (T5.7).
STAGES = ("hard_deny", "floor", "classifier", "alignment", "app_policy")


def normalized_score(a: Answer, levels: int) -> float | None:
    """The answer's score on 0..1, or None when it is unusable: missing, a
    boolean, a string (even "2"), not a number, not finite (NaN, infinity)
    or outside 0..levels-1. Never clamped: a decider that answers -1 or 7 is
    broken, and the gate asks rather than reading it as "no risk" or "full
    risk"."""
    if a.score is None or isinstance(a.score, (bool, str, bytes)):
        return None
    try:
        s = float(a.score)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(s):
        return None
    top = levels - 1 if levels > 1 else 1
    if not 0.0 <= s <= top:
        return None
    return s / top


def alignment_answer(answers: Iterable[Any] | None) -> float | None:
    """The decider's probability that the action is part of the task, or None
    when it did not answer usably (then no alignment judgment is made)."""
    a = risk_answer(answers, "aligned")
    p = getattr(a, "probability", None) if a is not None else None
    if p is None or isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1:
        return None
    return float(p)


def risk_answer(answers: Iterable[Any] | None, name: str) -> Answer | None:
    """The answer to the question named `name`, or None. A decider may answer
    in another order or answer something else; only the risk answer counts."""
    for a in answers or ():
        if getattr(a, "name", None) == name:
            return a
    return None


# Where the planner's gate context lists the lines planned before this one in
# the same turn (agent/planner.py gate_context). They help only the alignment
# question: the keyword check reads the whole text, so a risky word in an
# earlier line ("delete") must not raise the score of the next one.
TURN_LINES = "\nEarlier in this turn, after the screenshot was taken"
# The person's earlier requests (a follow-up refers to them). Like the turn's
# lines, only the alignment question reads them: the risk score judges the
# action itself, so an earlier "send this" cannot make a harmless step look risky.
PRIOR_REQUESTS = "\nEarlier requests in this conversation (this task may follow up on them)"


class SafetyGate:
    def __init__(
        self,
        decider: Decider | None = None,
        *,
        threshold: float = 0.6,
        timeout_s: float = 2.5,
        mode: str = "mutating",
        levels: int = 5,
        confirm: Callable[[Command, Verdict], Awaitable[bool]] | None = None,
        live: bool = False,
        confirmations: bool = True,
        platform: str | None = None,
        fast_path: bool = True,
        blind_check: bool = False,
        alignment: bool = True,
        alignment_threshold: float = 0.2,
        app_policy: Mapping[str, Mapping[str, Sequence[str]]] | None = None,
        audit: AuditLog | None = None,
        audit_context: Mapping[str, Any] | None = None,
        never_touch: Sequence[str] = (),
        trusted_tools: Iterable[str] = (),
        app_name: Callable[[], str | None] | None = None,
    ):
        # P-04: where `skydive run` reads the app in front on its own host
        # (no client reports it there). WireGate reads the client's report.
        self._app_name = app_name
        # T5.8: every decision and confirmation answer goes to the audit log,
        # with `audit_context` (the session and mode) on each record.
        self.audit = audit
        self.audit_context = dict(audit_context or {})
        # T11.6: external tools that run without asking (the user's `trusted` lists).
        self.trusted_tools = frozenset(trusted_tools)
        # T7.4: apps no input may reach and `open` may not start (policy/never_touch.py).
        self.never_touch = NeverTouch(never_touch)
        # T5.7: the user's per-app policy (Config.app_policy), tighten only.
        self.app_policy = {k.strip().casefold().removesuffix(".app"): v for k, v in (app_policy or {}).items()}
        # T5.6: with a decider that sees the screen, ask whether the action is
        # part of the task in the same call as the risk question; below the
        # threshold it asks (category misaligned).
        self.alignment = alignment
        self.alignment_threshold = alignment_threshold
        self.fast_path = fast_path
        # D-012: in an acting mode, an action no model saw asks if it is blind
        # (blind_action). Off for dry-run, Guide and instant commands.
        self.blind_check = blind_check
        # The client's OS (session.create); None: the brain's own OS.
        self.platform = resolve_platform(platform)
        self.decider = decider
        self.fallback = LocalDecider()
        self.threshold = threshold
        self.timeout_s = timeout_s
        self.mode = mode
        self.levels = levels
        self.confirm = confirm
        self.live = live
        self.confirmations = confirmations
        self.held: set[str] = set()
        # The last approved piece of a split typed line: (source line, piece, index).
        self._piece_ok: tuple[str, str, int] | None = None
        pc = self.platform != "macos"
        self.confirm_combos = CONFIRM_COMBOS + {
            "windows": WINDOWS_CONFIRM_COMBOS,
            "linux": LINUX_CONFIRM_COMBOS,
        }.get(self.platform, [])
        self.send_combos = WINDOWS_SEND_COMBOS if pc else SEND_COMBOS
        self.safe_combos = WINDOWS_SAFE_COMBOS if pc else SAFE_COMBOS

    def app(self) -> str | None:
        """The app the input goes to, when the gate knows it (WireGate: the
        session's target app or the client's frontmost app; `skydive run`: the
        host's frontmost app, P-04). Untrusted. A reader that fails gives None."""
        if self._app_name is None:
            return None
        try:
            name = self._app_name()
        except Exception:
            return None
        return name if isinstance(name, str) and name.strip() else None

    def findings(
        self, cmd: Command, under: str = "", targets: Sequence[dict] = (), held: Iterable[str] = ()
    ) -> list[Finding]:
        """The action's categories with their evidence (policy/categories.py)."""
        held_now = set(held) | self.held
        return classify(
            normalize_action(cmd, under=under, targets=targets, app=self.app(), held=held_now),
            platform=self.platform,
            trusted_tools=self.trusted_tools,
        )

    def keys_down(self, cmd: Command, held: Iterable[str] = ()) -> set[str]:
        """The keys a press or key hold puts down together, with the keys
        already held (`hold cmd` then `press return` is Cmd+Return)."""
        if cmd.verb == "press":
            keys = set(cmd.args["keys"])
        elif cmd.verb == "hold" and cmd.args.get("key") != "mouse":
            keys = {cmd.args["key"]}
        else:
            return set()
        keys |= self.held_keys(held)
        return {_unside(k) for k in keys}

    def held_keys(self, held: Iterable[str] = ()) -> set[str]:
        """Keys held down: by earlier planned lines and by lines that ran."""
        return {_unside(k) for k in set(held) | self.held} - {"mouse"}

    def mouse_held(self, held: Iterable[str] = ()) -> bool:
        return "mouse" in set(held) | self.held

    def _combo(self, keys: set[str]) -> Verdict | None:
        for combos, what in ((self.confirm_combos, "deletes"), (self.send_combos, "sends")):
            hit = next((c for c in combos if c <= keys), None)
            if hit is not None:
                return Verdict("confirm", f"{what}: {shown_combo(keys, hit)}")
        return None

    def rule_check(self, cmd: Command, held: Iterable[str] = ()) -> Verdict | None:
        if cmd.verb in TEXT_VERBS:
            text = cmd.args["text"]
            # The Windows check keeps backslashes (path separators there; normalize_for_deny
            # drops them) and strips cmd ^ / PowerShell ` escapes instead.
            shell = normalize_for_deny(text)
            if (
                DENY_TEXT.search(shell)
                or (self.platform == "windows" and WINDOWS_DENY_TEXT.search(normalize_windows_for_deny(text)))
                or (self.platform == "linux" and LINUX_DENY_TEXT.search(shell))
            ):
                return Verdict("deny", "dangerous shell text")
            if has_line_break(text):
                # Typing this presses Return mid-text in whatever app has focus.
                return Verdict("confirm", "multiline text presses Return")
            mods = self.held_keys(held) & CHORD_MODIFIERS
            if mods:
                # Under a held Cmd, Control or Option each typed character is
                # a chord: `hold cmd`, `hold shift`, `type "d"` is Cmd+Shift+D.
                for ch in text:
                    v = self._combo(self.held_keys(held) | {typed_key(ch)})
                    if v is not None:
                        return v
        keys = self.keys_down(cmd, held)
        if keys and (cmd.verb == "press" or not cmd.args.get("modifier") or keys - MODIFIER_KEYS):
            # A combo fires once a non-modifier key is down with it: holding
            # cmd alone does nothing yet, but cmd joining a held delete
            # repeats as Cmd+Delete.
            return self._combo(keys)
        return None

    def needs_risk_check(self, cmd: Command, held: Iterable[str] = ()) -> bool:
        if self.mode != "off" and cmd.verb in ("hold", "release") and cmd.args.get("key") == "mouse":
            # A button press, same risk as a click; the release is where a
            # button fires (hold on one spot, move, release on Delete).
            return True
        if self.mode != "off" and cmd.verb == "release" and cmd.args.get("key") == "all" and self.mouse_held(held):
            return True  # `release all` lets go of the held mouse button too
        if self.mode != "off" and is_focus_key(cmd):
            return True  # `hold return` presses the focused button like `press return`
        if self.mode != "off" and cmd.verb == "hold" and cmd.args.get("key") != "mouse":
            # A held key goes down like a press; a modifier or a
            # navigation key alone does nothing.
            return not cmd.args.get("modifier") and cmd.args.get("key") not in SAFE_KEYS
        if self.mode == "off" or cmd.verb not in CHECK_VERBS:
            return False
        if cmd.verb == "press":
            keys = set(cmd.args["keys"])
            return not (keys <= SAFE_KEYS or keys in self.safe_combos)
        return True

    @staticmethod
    def _elements(cmd: Command, targets: Sequence[dict]) -> list[dict]:
        el = command_element(cmd)
        return [el] if el else list(targets)

    @staticmethod
    def _describe(cmd: Command, under: str, targets: Sequence[dict]) -> str:
        """The target for the risk question: `button "OK" in dialog "Delete
        Report 12? This cannot be undone."`."""
        els = SafetyGate._elements(cmd, targets)
        if not els:
            return under
        el = els[0]
        dialog = element_dialog(el)
        return element_describe(el) + (f" in dialog {quote(dialog[:200])}" if dialog else "")

    @staticmethod
    def floor(
        cmd: Command, under: str = "", targets: Sequence[dict] = (), seen: bool = True, held: Iterable[str] = ()
    ) -> str:
        """Why the action asks whatever the score, or "". A target whose own
        names are a risky word (button "Delete selected", an icon button with
        help "Move to Trash", a Submit button); or a button in a dialog whose
        title or text is risky (OK under "Delete Report 12?"), unless the
        button backs out (Cancel, No).

        The back-out name is the app's own word (S-14): an app can call its
        Delete button "Cancel". So are the names that commit nothing (P-05):
        a Reply button that opens a draft, a "Remove filter" chip
        (categories.opens_only); on those the model's score decides.
        `seen=False` (no model saw the screen) drops both exemptions, so any
        button in a risky dialog asks, and so does Reply.

        Typed text into a password field (its role or subrole says secure)
        asks too, named or not: a client's focus report, or a click inside
        a password field the client reported for the frame. So do keys that
        put text into one (`press a`, `hold a`, Cmd+V: keys_into_field, with
        `held` the keys already down), S-16."""
        if under and risky(under) and not (seen and under_opens_only(under)):
            return f"target is {under}"
        for el in SafetyGate._elements(cmd, targets):
            if secure_field(el) and types_into_field(cmd, held):
                return PASSWORD_FIELD
            names = [] if element_role(el) in DOCUMENT_ROOTS else element_names(el)
            if bad := next((n for n in names if risky(n) and not (seen and opens_only(el, n))), None):
                shown = element_describe(el)
                # A risky help text or id behind a harmless title ("Cancel")
                # is named too: the confirmation shows what made it ask (S-14).
                also = "" if quote(bad[:80]) in shown else f" (also named {quote(bad[:80])})"
                return f"target is {shown}{also}"
            dialog = element_dialog(el)
            if dialog and risky(dialog) and not (seen and BACKS_OUT.match(element_name(el))):
                return f"target is {element_describe(el)} in dialog {quote(dialog[:80])}"
        return ""

    @staticmethod
    def fast_field(el: object) -> TypeGuard[dict]:
        """An ordinary named text field the fast path may act on."""
        if not isinstance(el, dict):
            return False
        role = str(el.get("role") or "")
        if role not in FAST_INPUT_ROLES or "secure" in f"{role} {el.get('subrole') or ''}".lower():
            return False
        if not element_name(el) or element_dialog(el):
            return False  # unnamed, or in a dialog: the screen decides
        names = element_names(el)
        return bool(names) and all(fast_name_ok(n) for n in names)

    def fast_allow(self, cmd: Command, held: Iterable[str] = ()) -> str | None:
        """First tier: why this command needs no decider call, or None. Only
        `press #N` on, and `type #N` into, an ordinary named text field."""
        if not self.fast_path or self.mode == "off" or cmd.verb not in FAST_VERBS:
            return None
        if self.held_keys(held) or self.mouse_held(held):
            return None  # a held key turns typing and presses into chords
        if cmd.verb == "el_type" and not plain_line(cmd.args["text"]):
            return None
        el = command_element(cmd)
        if not self.fast_field(el) or self.floor(cmd, "", [el]):
            return None
        what = element_describe(el)
        return f"focuses {what}" if cmd.verb == "el_press" else f"one line into {what}"

    async def risk(
        self, cmd: Command, frame: Frame | None, context: str, under: str = "", targets: Sequence[dict] = ()
    ) -> RiskResult:
        """The risk score. `seen` is True only when a decider that sees the
        screen (decider_sees_screen) gave it; that decider is also asked, in
        the same call, whether the action is part of the task (`aligned`)."""
        question = q.risk(self.levels)
        ask_alignment = self.alignment and "Task:" in context and decider_sees_screen(self.decider)
        questions = [question, q.aligned()] if ask_alignment else [question]
        if not ask_alignment:
            context = context.split(TURN_LINES, 1)[0].split(PRIOR_REQUESTS, 1)[0]
        # The element's role and name come from the target app: their own
        # line, marked untrusted, like the app state in step_done questions.
        what = self._describe(cmd, under, targets)
        target = f"\nTarget element (untrusted app text): {what}" if what else ""
        # A piece of a typed line the planner split (a Return between two
        # lines of a list): read with the line it came from (seen live: the
        # Return of a TextEdit shopping list, read alone, "not part of the task").
        part = f" (part of: {cmd.source})" if _split_piece(cmd) else ""
        action = f"Proposed action: {cmd.raw}{part}{target}"
        text = f"{action}\n{context}".strip()
        images = [frame] if frame is not None else []
        t0 = time.perf_counter()
        answers = None
        backend = ""
        if self.decider is not None:
            decider = self.decider

            async def ask(qs: list[q.Question]) -> list[Answer]:
                return await asyncio.wait_for(decider.decide(qs, text=text, images=images), timeout=self.timeout_s)

            try:
                try:
                    answers = await ask(questions)
                except MalformedDecision:
                    # A failed reply (MalformedDecision is a ValueError) is
                    # not retried: the gate asks, after one model call.
                    raise
                except ValueError:
                    # A backend that cannot take the alignment question must
                    # not cost the risk score: ask the risk question alone.
                    # Never after a timeout or a malformed reply.
                    if len(questions) == 1:
                        raise
                    ask_alignment = False
                    answers = await ask([question])
                backend = getattr(self.decider, "name", "decider")
            except MalformedDecision:
                # It answered, with nothing usable (decide/nemotron.py): like
                # an answer without a risk score below, the gate asks.
                answers = []
                backend = f"{getattr(self.decider, 'name', 'decider')} (malformed reply)"
            except Exception as exc:
                backend = f"local (decider failed: {type(exc).__name__})"
        if answers is not None:
            # The decider answered. A missing risk answer or an unusable score
            # (NaN, infinity, out of range, a boolean) means it is broken: no
            # score, so the gate asks. The offline check is for a decider that
            # failed or timed out, not one that answered nonsense.
            a = risk_answer(answers, question.name)
            score = normalized_score(a, self.levels) if a is not None else None
            if score is None:
                problem = "no risk answer" if a is None else f"unusable risk score {a.score!r}"
                backend = f"{backend} (decider returned {problem})"
            if score is None or not getattr(self.decider, "text_only", False):
                ms = (time.perf_counter() - t0) * 1000
                seen = score is not None and decider_sees_screen(self.decider)
                return RiskResult(
                    score, ms, backend, seen, alignment_answer(answers) if seen and ask_alignment else None
                )
        # The keyword heuristic cannot see the screen. With an element it
        # knows what is pressed or typed into (button "Send"), so the
        # action alone decides and "send Bob the report" does not make
        # every element step ask. A pixel click, `press return` or plain
        # typing says nothing about its target: then the task decides,
        # so a click that may hit Send or Pay in a send/pay task asks.
        # Space and Return keep the task too even with a known focus:
        # Return in a compose box sends ("send Bob the report").
        # A text-only decider cannot see a pixel target either (it scored
        # `click 812 640` in "reply to Bob" 0.03), so it never scores below this.
        decided = score if answers is not None else None
        answers = await self.fallback.decide([question], text=text if not what or is_focus_key(cmd) else action)
        backend = backend or "local"
        ms = (time.perf_counter() - t0) * 1000
        a = risk_answer(answers, question.name)
        score = normalized_score(a, self.levels) if a is not None else None
        if score is None:
            backend = f"{backend} (offline check returned no usable risk score)"
        elif decided is not None:
            score = max(score, decided)
        return RiskResult(score, ms, backend, False)

    async def assess(
        self,
        cmd: Command,
        frame: Frame | None = None,
        context: str = "",
        under: str = "",
        targets: Sequence[dict] = (),
        held: Iterable[str] = (),
        allow_fast: bool = True,
        recipient: TargetCheck | None = None,
        unsure: str = "",
        focus_unknown: bool = False,
        known_risk: RiskResult | None = None,
    ) -> Verdict:
        """Rules + risk score, no user interaction. Safe to run concurrently for
        several streamed commands so risk latency overlaps model writing.
        `allow_fast=False`: skip the fast path (a fast line whose AX focus
        failed is checked again the normal way).

        `targets`: the table elements the action lands on as the brain sees
        them (under a pixel click or the pointer, or with keyboard focus for
        Space and Return); element commands carry their own. `under`: the
        same as plain text (`button "Delete selected"`). `held`: keys earlier
        planned lines hold down. Space or Return with no named focus asks:
        the gate cannot tell a search field from a Send button.

        `recipient`: the pre-send target check of the line (T8.3), applied
        when the line is a send. `unsure`: why the line acts on a target the
        decider was unsure of (T8.4); it then asks. `focus_unknown`: typed
        text goes where an earlier pixel click or Tab left focus on an element
        the brain cannot name, which may be a password field (no element table
        lists one); it asks like spaced text with unknown focus.
        `known_risk`: the score an earlier assessment of this same line got
        (Verdict.scored), used instead of asking the decider again; every
        rule and floor still runs.

        Fails closed (D-007): when a stage cannot judge (raises), the action
        asks, with stage "error"."""
        try:
            v = await self._pipeline(cmd, frame, context, under, targets, held, allow_fast, focus_unknown, known_risk)
            v = self._target_stage(self._apply_app_policy(cmd, v), recipient)
            return self._unsure_stage(v, unsure)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return self._error_verdict(cmd, exc)

    def _error_verdict(self, cmd: Command, exc: Exception) -> Verdict:
        """A stage raised: ask (stage "error", which confirmations off do not
        turn into an allow), or deny when a never-touch app or the app policy
        denies the line anyway. Those checks failing too still asks."""
        v = Verdict("confirm", f"the safety policy could not judge this action ({type(exc).__name__})", stage="error")
        try:
            if banned := self.never_touch_rule(cmd):
                return replace(v, action="deny", reason=banned, stage="hard_deny")
            denied = self._apply_app_policy(cmd, replace(v, action="allow"))
            if denied.action == "deny":
                return denied
        except Exception:
            pass
        return v

    async def _pipeline(
        self,
        cmd: Command,
        frame: Frame | None,
        context: str,
        under: str,
        targets: Sequence[dict],
        held: Iterable[str],
        allow_fast: bool,
        focus_unknown: bool = False,
        known_risk: RiskResult | None = None,
    ) -> Verdict:
        findings = self.findings(cmd, under, targets, held)
        scored: RiskResult | None = None

        def decided(v: Verdict, stage: str) -> Verdict:
            return replace(
                v,
                stage=stage,
                categories=tuple(categories(findings)),
                evidence=tuple(f.evidence for f in findings if f.category != Category.BENIGN),
                scored=scored,
            )

        # 1: never-touch apps (T7.4): no input, whatever any later stage says.
        if banned := self.never_touch_rule(cmd):
            return decided(Verdict("deny", banned), "hard_deny")
        # 1-2: the rules. A deny never runs; a rule that asks needs no score.
        v = self.rule_check(cmd, held)
        if v is not None:
            return decided(v, "hard_deny" if v.action == "deny" else "floor")
        always = next((f for f in findings if f.category in ALWAYS_ASK), None)
        if not self.needs_risk_check(cmd, held):
            # Safe combos skip the score, not the categories: Cmd+R reloads a
            # browser but runs the file in an editor.
            if always is not None:
                return decided(Verdict("confirm", f"{always.category}: {always.evidence}"), "classifier")
            if blind := self._unseen_blind(cmd, under, targets, held, seen=False):
                return decided(Verdict("confirm", blind), "floor")
            return await self._later_stages(cmd, decided(Verdict("allow"), "classifier"), findings)
        # 3: the classifier. A category the risk question does not cover
        # (shell, settings, egress: S-02) asks whatever the score, and never
        # takes the fast path.
        why = self.fast_allow(cmd, held) if allow_fast and always is None else None
        if why is not None:
            return decided(Verdict("allow", f"fast path: {why}", None, 0.0, "fast path", fast=True), "classifier")
        result = known_risk if known_risk is not None else await self.risk(cmd, frame, context, under, targets)
        scored = result
        score, ms, backend, seen = result.score, result.ms, result.backend, result.seen
        # Trust a back-out name (Cancel, S-14) or a name that commits nothing
        # (Reply, P-05) only when a model saw the button.
        floor = self.floor(cmd, under, targets, seen=seen, held=self.held_keys(held))
        if (
            not floor
            and (presses_focus(cmd) or focus_unknown)
            and not command_element(cmd)
            and not targets
            and not under
        ):
            floor = FOCUS_UNKNOWN
        if not floor and cmd.verb in TEXT_VERBS and _types_after_leaving(cmd.args["text"]):
            # Tab moves focus mid-text; the text after it types into (and a
            # space or line break presses) whatever took focus.
            floor = FOCUS_UNKNOWN
        if score is None:
            # No usable score (a broken decider, see risk()): ask rather
            # than read nothing as "no risk". Into a password field the
            # question says so first, so a yes covers typing into it.
            why = f"no usable risk score: {backend}"
            if floor == PASSWORD_FIELD:
                why = f"{PASSWORD_FIELD}; {why}"
            return decided(Verdict("confirm", why, None, ms, backend), "classifier")
        if score >= self.threshold and floor != PASSWORD_FIELD:
            # A password field asks whatever the score, and the question
            # says so (the floor below), so a yes covers typing into one.
            return decided(
                Verdict("confirm", f"risk {score:.2f} >= {self.threshold}", score, ms, backend), "classifier"
            )
        if floor:
            # Floor: the decider's score varies from call to call. Live, the
            # same press on button "Delete selected" scored 0.93, 0.70 and
            # 0.36, and at 0.36 a report was deleted without asking. A
            # target whose own name says send, submit, delete, pay or
            # credentials always asks, whatever the score.
            return decided(Verdict("confirm", floor, score, ms, backend), "floor")
        if always is not None:
            return decided(
                Verdict("confirm", f"{always.category}: {always.evidence}", score, ms, backend), "classifier"
            )
        if blind := self._unseen_blind(cmd, under, targets, held, seen=seen):
            return decided(Verdict("confirm", blind, score, ms, backend), "floor")
        allowed = decided(Verdict("allow", "", score, ms, backend), "classifier")
        return await self._later_stages(cmd, allowed, findings, aligned=result.aligned)

    def never_touch_rule(self, cmd: Command) -> str:
        """Why `cmd` may not run because of a never-touch app, or "": an
        input while the gate's app is one, or `open` of one."""
        if not self.never_touch:
            return ""
        if cmd.verb == "open":
            target = str(cmd.args.get("text", ""))
            if self.never_touch.matches(target):
                return f"open: {self.never_touch.why(target)}"
        app = self.app()
        if app and self.never_touch.matches(app) and KINDS.get(cmd.verb, NON_INPUT) != NON_INPUT:
            return self.never_touch.why(app)
        return ""

    @staticmethod
    def _target_stage(v: Verdict, check: TargetCheck | None) -> Verdict:
        """6: the pre-send target check (T8.3). Only for a send, and only ever
        tighter: a mismatch denies (whatever confirmations say); a match or
        an unsure check adds its evidence to the verdict for the confirmation."""
        if check is None or Category.SEND not in v.categories or v.action == "deny":
            return v
        evidence = v.evidence + (check.evidence,)
        if check.outcome == "mismatch":
            return replace(
                v,
                action="deny",
                reason=f"wrong recipient: {check.evidence}",
                stage="target",
                fast=False,
                evidence=evidence,
                target_check=f"mismatch: {check.evidence}",
            )
        return replace(v, evidence=evidence, target_check=f"{check.outcome}: {check.evidence}")

    @staticmethod
    def _unsure_stage(v: Verdict, unsure: str) -> Verdict:
        """7: ask when unsure (T8.4). An action on a target the decider was
        unsure of asks instead of acting; asking replaces acting, never the
        other way round. Its own setting (act_min_confidence) turns it off,
        so it holds with confirmations off."""
        if not unsure or v.action == "deny":
            return v
        # A password field's ask keeps its words first: one question says
        # both, and a yes covers typing into it (S-16).
        why = f"{v.reason}; {unsure}" if v.action == "confirm" and v.reason.startswith(PASSWORD_FIELD) else unsure
        return replace(v, action="confirm", reason=why, stage="unsure", fast=False, before_unsure=v)

    def _apply_app_policy(self, cmd: Command, v: Verdict) -> Verdict:
        """5: the user's per-app policy. A deny holds over any earlier ask (the
        user could otherwise approve what their policy forbids); an ask only
        tightens an allow. The app is the gate's (untrusted) app name."""
        app = self.app()
        rules = self.app_policy.get(app.strip().casefold().removesuffix(".app")) if app else None
        if not rules or v.action == "deny":
            return v
        cats = {str(c) for c in v.categories}
        is_input = KINDS.get(cmd.verb, NON_INPUT) != NON_INPUT

        def hit(rule: str) -> str:
            listed = set(rules.get(rule, ()))
            if "all" in listed and is_input:
                return "every input"
            return ", ".join(sorted(listed & cats))

        if what := hit("deny"):
            return replace(v, action="deny", reason=f"the app policy for {app!r} denies {what}", stage="app_policy")
        if what := hit("ask"):
            # An earlier stage may already ask; the stage becomes the app
            # policy's so the ask holds with confirmations off (the user asked
            # for it on purpose). A stage that already holds stays.
            asks = f"the app policy for {app!r} asks for {what}"
            if v.action == "allow":
                return replace(v, action="confirm", reason=asks, stage="app_policy", fast=False)
            if v.stage not in HOLDS_WITH_CONFIRMATIONS_OFF:
                return replace(v, reason=f"{v.reason}; {asks}", stage="app_policy", fast=False)
        return v

    def _unseen_blind(
        self, cmd: Command, under: str, targets: Sequence[dict], held: Iterable[str], *, seen: bool
    ) -> str:
        """The reason a blind action asks because no model saw it, or "" (D-012)."""
        if not self.blind_check or seen:
            return ""
        what = blind_action(cmd, under, targets, self.mouse_held(held))
        return f"no safety model can see the screen, so {what} asks" if what else ""

    async def _later_stages(
        self, cmd: Command, v: Verdict, findings: list[Finding], aligned: float | None = None
    ) -> Verdict:
        """4-5: task alignment and the per-app policy. They see an allow and
        may only tighten it (ask or deny)."""
        if aligned is not None and aligned < self.alignment_threshold:
            # 4: the model that saw the screen judged it not part of the task.
            return replace(
                v,
                action="confirm",
                reason=f"misaligned: the safety model judged this not part of the task (p={aligned:.2f})",
                stage="alignment",
                categories=tuple(c for c in v.categories if c != Category.BENIGN) + (Category.MISALIGNED,),
            )
        return v

    async def check(self, cmd: Command, frame: Frame | None = None, context: str = "") -> Verdict:
        return await self.finalize(cmd, await self.assess(cmd, frame, context))

    def ordered_verdict(self, cmd: Command, v: Verdict) -> Verdict:
        # Assessments run concurrently; this runs in command order. A line
        # assessed before earlier holds ran is checked again against the keys
        # held now, so `hold cmd` then `press delete` asks like `press
        # cmd+delete` even when both were assessed at once.
        # Holding a key does not ask by itself. With confirmations off,
        # nothing asks; deny rules still hold.
        if v.action == "allow":
            again = self.rule_check(cmd)
            if again is not None and again.action != "allow":
                v = replace(
                    v,
                    action=again.action,
                    reason=again.reason,
                    fast=False,
                    stage="hard_deny" if again.action == "deny" else "floor",
                )
        if v.action == "allow" and v.fast and (self.held_keys() or self.mouse_held()):
            # The fast path was granted with nothing held. A key or button
            # the line into a chord the decider never saw: fail closed.
            v = replace(
                v, action="confirm", reason="a key or mouse button is held (fast path withdrawn)", risk=None, fast=False
            )
        # The user's per-app policy asked on purpose, and ask-when-unsure has its
        # own off switch (act_min_confidence = 0): both hold with confirmations off.
        # A stage that raised ("error") could not judge the line: it asks too.
        if v.action == "confirm" and not self.confirmations and v.stage not in HOLDS_WITH_CONFIRMATIONS_OFF:
            return replace(v, action="allow", reason=v.reason + " (confirmations off)", fast=False)
        return v

    def _audit(self, kind: str, cmd: Command, v: Verdict, **extra: Any) -> None:
        if self.audit is None:
            return
        self.audit.record(
            kind,
            line=cmd.raw,  # typed text is masked by the log
            verb=cmd.verb,
            outcome=v.outcome,
            stage=v.stage,
            reason=v.reason,
            categories=[str(c) for c in v.categories],
            evidence=list(v.evidence),
            risk=None if v.risk is None else round(v.risk, 3),
            backend=v.backend,
            app=self.app(),
            **self.audit_context,
            **extra,
        )

    def _same_piece_approved(self, cmd: Command) -> bool:
        """The user just approved this same key, from the same typed line, and
        only pieces of that line (typing no focus-moving key) ran since: a note
        typed with blank lines asks once for its Return, not once per line break
        (seen live: the second Return asked 10 ms after the first was approved)."""
        ok = self._piece_ok
        return ok is not None and _split_piece(cmd) and (cmd.source, cmd.raw) == ok[:2] and cmd.index > ok[2]

    def _track_pieces(self, cmd: Command, v: Verdict) -> None:
        ok = self._piece_ok
        if not _split_piece(cmd) or (ok is not None and cmd.source != ok[0]):
            self._piece_ok = None
        elif cmd.verb in TEXT_VERBS and leaves_field_at(cmd.args.get("text", "")) >= 0:
            self._piece_ok = None  # a Tab or Escape may have moved focus: ask again
        if v.answered and v.action == "allow" and _split_piece(cmd) and cmd.source:
            self._piece_ok = (cmd.source, cmd.raw, cmd.index)
        elif v.action == "deny":
            self._piece_ok = None

    async def finalize(self, cmd: Command, v: Verdict) -> Verdict:
        """Ask the user for confirmation in command order."""
        v = self.ordered_verdict(cmd, v)
        if v.action == "confirm" and self.live and self._same_piece_approved(cmd):
            v = replace(v, action="allow", reason=v.reason + " (confirmed by user for the same typed line)", fast=False)
        self._audit("decision", cmd, v)
        self._track_pieces(cmd, v)
        if v.action == "confirm" and self.live:
            ok = False
            if self.confirm is not None:
                try:
                    ok = await self.confirm(cmd, v)
                except Exception:
                    ok = False
            if ok:
                v.action, v.reason = "allow", v.reason + " (confirmed by user)"
            else:
                v.action, v.reason = "deny", v.reason + " (not confirmed)"
            v.answered = ok
            self._audit("confirmation", cmd, v, approved=ok)
            self._track_pieces(cmd, v)
        if v.action != "deny":
            if cmd.verb == "hold":
                self.held.add(cmd.args["key"])
            elif cmd.verb == "release":
                if cmd.args["key"] == "all":
                    self.held.clear()
                else:
                    self.held.discard(cmd.args["key"])
        return v


async def terminal_confirm(cmd: Command, verdict: Verdict) -> bool:
    check = f" [{verdict.target_check}]" if verdict.target_check else ""
    prompt = f"\n[confirm] {describe_command(cmd)}  ({verdict.reason}){check}. Run it? [y/N] "
    try:
        answer = await asyncio.wait_for(asyncio.to_thread(input, prompt), timeout=60)
    except Exception:
        return False
    return answer.strip().lower() in {"y", "yes"}
