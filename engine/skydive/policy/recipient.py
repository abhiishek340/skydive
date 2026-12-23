"""Pre-send target check (M8, T8.3; upstream #131).

The worst agent mistake is the right action in the wrong place: a reply in
the wrong chat. Before a line the policy marks as a send, the recipient the
task names ("tell Anna I'm late") is compared with the recipient and header
fields the app shows (To, Cc, Bcc, Recipient, "Chat with ...").

- match: a field names the recipient; the evidence goes on the confirmation.
- mismatch: recipient fields are filled and none names them; the line is
  denied with the evidence and the model replans. Confirmations off do not
  change that.
- unsure: the task names a recipient but no field shows one; the evidence
  (that nothing could be checked) goes on the confirmation.

The focused window's title (client.state `window_title`, P-14) is one more
source, for chat apps that show the contact only as plain text in their
header ("Anna Lee - WhatsApp"). It is untrusted screen text and never decides
against an element row: when a row names someone else the line is still a
mismatch, and a title "Chat with Bob" beside a row that names the recipient
makes the check unsure. With no row, a title that names the recipient is a
match, "Chat with Bob" is a mismatch as the same header row would be, and any
other title (an app or folder name) leaves the check unsure.

It only adds caution: a match never skips a confirmation, and lines that are
not sends are never checked. Local and offline: no decider call. Field text
is the app's own (untrusted); it is quoted and capped in the evidence.

Re-implements the idea of upstream PR #188 by @giampaolocasolla (strict
recipient and header fields, accent and possessive matching), written for
SkyDive's gate.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

MAX_FIELD = 80  # characters of a field quoted in the evidence
MAX_TITLE = 200  # characters of a window title the clients send and the brain keeps

# Who the task addresses. Two shapes, the earliest in the task wins:
# - a send verb, then "to NAME": "reply to Anna", "send the file to Anna Lee";
# - a verb whose object is the person: "tell Anna", "email anna@example.com",
#   "let Anna know", "DM @anna" ("the text Hello" is not a verb).
_STOP = (
    "me|him|her|them|us|it|this|that|these|those|everyone|everybody|all|someone|somebody|the|a|an|my|your|his"
    "|our|their|back|again|now|later|know|there|here|to"
)
_NAME = (
    rf"(?!(?:{_STOP})\b)"
    r"(?P<name>[\w.+-]+@[\w-]+(?:\.[\w-]+)+|@[\w.-]+|[^\W\d_][\w'’-]*)"
)
# A second capitalized word is a surname ("Anna Lee"), not a greeting or a
# word of the message ("Tell Anna Happy birthday", "tell Anna I'm late").
_NOT_SURNAMES = frozenset(
    "i i'm i’m im happy merry good hello hi hey thanks thank congrats congratulations sorry please yes no "
    "ok okay dear welcome see".split()
)
_NEXT_WORD = re.compile(r"\s+([^\W\d_][\w'’-]*)")
_SEND_TO = re.compile(
    rf"\b(?:send|forward|write|reply|respond|say\s+\w+|message|e-?mail|mail|text)\b[^.;!?\n]{{0,60}}?\bto\s+{_NAME}",
    re.IGNORECASE,
)
_ADDRESS = re.compile(
    rf"(?<!the\s)(?<!a\s)\b(?:tell|message|text|e-?mail|mail|dm|ping|ask|answer|let)\s+{_NAME}", re.IGNORECASE
)
# Recipient and header fields, by their own label: "To:", "Cc", "Recipient", Spanish "Para".
_FIELD_LABEL = re.compile(r"^\s*(?:to|cc|bcc|recipients?|para|for)\s*:?\s*$", re.IGNORECASE)
_LABELLED = re.compile(r"^\s*(?:to|cc|bcc|recipients?|para)\s*:\s*(?P<who>.+)$", re.IGNORECASE)
# An address in field text, whole: "Anna Lee <anna@example.com>", "anna@example.com, bob@...".
_EMAIL_IN_FIELD = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_CHAT_HEADER = re.compile(r"^\s*(?:chat|conversation|messages?)\s+with\s+(?P<who>.+)$", re.IGNORECASE)
# Bidirectional controls: they can make a title read as something it is not.
_BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")


@dataclass(frozen=True)
class TargetCheck:
    outcome: str  # match | mismatch | unsure
    recipient: str  # as the task names it
    evidence: str  # plain words; app text quoted and marked untrusted


def fold(text: str) -> str:
    """Casefolded, accents removed, possessive 's dropped: "Zoë's" -> "zoe"."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"['’]s\b", "", text.casefold())
    return text


def task_recipient(task: str) -> str | None:
    """The person or address the task sends to, or None when it names none."""
    task = task or ""
    found = [m for rx in (_SEND_TO, _ADDRESS) if (m := rx.search(task))]
    if not found:
        return None
    m = min(found, key=lambda m: m.start())
    name = m["name"].rstrip(".,;:!?\"'")
    if re.search(r"['’]s$", name):
        return name[:-2]  # "Anna's message": the possessive ends the name
    nxt = _NEXT_WORD.match(task, m.end("name"))
    if nxt and "@" not in name and nxt[1][0].isupper() and fold(nxt[1]) not in _NOT_SURNAMES:
        surname = re.sub(r"['’]s$", "", nxt[1])
        if not re.fullmatch(_STOP, fold(surname)):
            name = f"{name} {surname}"
    return name


def recipient_fields(elements: Iterable[dict]) -> list[tuple[str, str]]:
    """(label, who) for each recipient or header field the app shows: a
    field labelled To, Cc, Bcc or Recipient with a value, a row named
    "To: Anna Lee", or a header "Chat with Anna". Untrusted app text."""
    out: list[tuple[str, str]] = []
    for el in elements:
        if not isinstance(el, dict):
            continue
        names = [v.strip() for k in ("label", "title", "placeholder") if isinstance(v := el.get(k), str) and v.strip()]
        value = el.get("value")
        value = value.strip() if isinstance(value, str) else ""
        for name in names:
            if _FIELD_LABEL.match(name) and value:
                out.append((name.rstrip(": ").strip() or "To", value))
                break
            if m := _LABELLED.match(name):
                out.append((name.split(":", 1)[0].strip(), m["who"].strip()))
                break
            if m := _CHAT_HEADER.match(name):
                out.append(("header", m["who"].strip()))
                break
    return out


def names_recipient(who: str, recipient: str) -> bool:
    """Does field text `who` name `recipient`? The address, or the first name
    as a whole word ("Anna" in "Anna Lee <anna@example.com>"). Only the first
    name has to match: a word of the message taken for a surname must not
    block a send to the right person, and a match never skips a confirmation."""
    w, r = fold(who), fold(recipient).lstrip("@")
    if "@" in r:
        # Whole addresses only: anna@example.com is not joanna@example.com
        # or anna@example.com.example.net.
        return r in {m.group().rstrip(".") for m in _EMAIL_IN_FIELD.finditer(w)}
    first = next((x for x in re.split(r"[\s'’-]+", r) if x), "")
    return bool(first) and re.search(rf"(?<!\w){re.escape(first)}(?!\w)", w) is not None


def clean_title(title: object) -> str | None:
    """A window title as the brain keeps it: control characters and line
    breaks become spaces, bidirectional controls go, runs of spaces are one,
    at most MAX_TITLE characters. None for anything else, or nothing left."""
    if not isinstance(title, str):
        return None
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in title)
    text = " ".join(_BIDI.sub("", text).split())[:MAX_TITLE].strip()
    return text or None


def check_target(task: str, elements: Iterable[dict], title: object = None) -> TargetCheck | None:
    """The check for a send in `task` against the fields `elements` show and
    the focused window's `title` (untrusted; anything but text is ignored);
    None when the task names no recipient (nothing to check)."""
    recipient = task_recipient(task)
    if recipient is None:
        return None
    fields = recipient_fields(elements)
    title = clean_title(title)
    # "Chat with Bob" says who; any other title might name anything.
    header = m["who"].strip() if title and (m := _CHAT_HEADER.match(title)) else None
    quoted = f"window title {title[:MAX_FIELD]!r}" if title else ""
    if fields:
        hit = next(((label, who) for label, who in fields if names_recipient(who, recipient)), None)
        if hit is None:
            # Element rows name someone else: no title can make this a match.
            shown = "; ".join(f"{label} {who[:MAX_FIELD]!r}" for label, who in fields[:3])
            return TargetCheck(
                "mismatch", recipient, f"the task names {recipient!r} but the app shows {shown} (untrusted app text)"
            )
        label, who = hit
        if header is not None and not names_recipient(header, recipient):
            return TargetCheck(
                "unsure",
                recipient,
                f"{label} {who[:MAX_FIELD]!r} matches {recipient!r} but the {quoted} names someone else "
                "(untrusted app text)",
            )
        return TargetCheck(
            "match", recipient, f"{label} {who[:MAX_FIELD]!r} matches {recipient!r} (untrusted app text)"
        )
    if title and names_recipient(header if header is not None else title, recipient):
        return TargetCheck("match", recipient, f"{quoted} matches {recipient!r} (untrusted app text)")
    if header is not None:
        return TargetCheck(
            "mismatch",
            recipient,
            f"the task names {recipient!r} but the app shows window title {header[:MAX_FIELD]!r} (untrusted app text)",
        )
    return TargetCheck(
        "unsure", recipient, f"could not check the recipient: no To or chat header field names {recipient!r}"
    )
