"""Secrets and typed text never reach logs, run records or error output (S-12, S-15, T2.10).

Covers the redaction patterns, redacted error text, the run-log scrubber, the
default run-log location, and an end-to-end CLI run where the model types a
password and the provider echoes a key back in an error.
"""

import json
import os

import pytest
from test_voice_local import _fake_capture

from skydive.interfaces import cli
from skydive.interfaces.commands import args as args_cmd
from skydive.models.providers.base import ProviderError
from skydive.models.providers.fake import FakeProvider
from skydive.policy.redaction import MARK, error_text, redact
from skydive.system.clock import SessionClock
from skydive.system.config import Config
from skydive.system.telemetry import TYPED_PLACEHOLDER, Telemetry, mask_typed, read_run, scrub

# Synthetic secrets, assembled at runtime so no literal token sits in the source.
OPENAI_KEY = "sk-" + "T2p10" * 8
PASSWORD = "hunter2-" + "Zq9" * 4


# ---------------------------------------------------------------- patterns


@pytest.mark.parametrize(
    "secret",
    [
        "ghp_" + "A" * 36,  # GitHub classic token
        "github_pat_" + "A" * 22 + "_" + "B" * 59,  # GitHub fine-grained token
        "GOCSPX-" + "A" * 28,  # Google OAuth client secret
        "AKIA" + "A" * 16,  # AWS access key id
        "xoxb-" + "1" * 12 + "-" + "a" * 24,  # Slack bot token
        "glpat-" + "A" * 20,  # GitLab token
        "npm_" + "A" * 36,  # npm token
        "pypi-" + "A" * 50,  # PyPI token
        "dckr_pat_" + "A" * 27,  # Docker Hub token
        "gsk_" + "A" * 24,  # Groq key
        "hf_" + "A" * 34,  # Hugging Face token
    ],
)
def test_prefixed_credentials_are_scrubbed(secret):
    """Shapes from upstream PR #261 (prajwalsinha-ai), plus Groq and Hugging Face."""
    out = redact(f"gateway said bad credential {secret} (401)")
    assert secret not in out and MARK in out
    assert out.startswith("gateway said bad credential") and out.endswith("(401)")


@pytest.mark.parametrize(
    "text, secret",
    [
        ("Authorization: Bearer v1:" + "a" * 20, "a" * 20),  # colon inside the token
        ("{'Authorization': 'Bearer " + "b" * 20 + "'}", "b" * 20),  # Python dict repr
        ("headers={'authorization': 'Token " + "c" * 20 + "'}", "c" * 20),  # other scheme, single quotes
        ("{'authorization': '" + "d" * 20 + "'}", "d" * 20),  # raw token, single quotes
        ("Proxy-Authorization: Basic " + "e" * 20, "e" * 20),
        ("https://api.example.com/v1?refresh_token=" + "f" * 20, "f" * 20),
        ('{"client_secret": "' + "g" * 20 + '"}', "g" * 20),
        ("x-auth-token: " + "h" * 20, "h" * 20),
        ('{"password": "' + PASSWORD + '"}', PASSWORD),
        ("connect to https://user:" + PASSWORD + "@proxy.example:8080 failed", PASSWORD),
    ],
)
def test_header_and_field_forms_are_scrubbed(text, secret):
    assert secret not in redact(text)


@pytest.mark.parametrize(
    "text",
    [
        "Basic usage: run the thing",
        "at 12:30:45Z the request finished",
        "the password field is required",
        "see https://example.com/path?page=2",
        "HTTP 429: rate limited, retry in 20 s",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text


def test_configured_key_values_are_scrubbed_anywhere(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", OPENAI_KEY)
    assert OPENAI_KEY not in redact(f"bad key {OPENAI_KEY}, request id 42")


def test_error_text_redacts_before_cutting():
    """A key straddling the cut must not leave its first characters behind."""
    exc = ProviderError("x" * 470 + " " + OPENAI_KEY)
    out = error_text(exc, 500)
    assert len(out) <= 500 and "sk-" not in out and out.startswith("ProviderError: ")


# ---------------------------------------------------------------- run logs


@pytest.mark.parametrize(
    "line",
    [
        f'type "{PASSWORD}"',
        f'type #4 "{PASSWORD}"',
        f"type {PASSWORD}",
        f"click 1 2\ntype '{PASSWORD}'\npress return",
    ],
)
def test_typed_text_is_masked(line):
    out = mask_typed(line)
    assert PASSWORD not in out and TYPED_PLACEHOLDER in out


def test_every_event_is_scrubbed_whatever_the_caller_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", OPENAI_KEY)
    tele = Telemetry(tmp_path / "runs", SessionClock())
    tele.event("turn_done", text=f'click 3 4\ntype "{PASSWORD}"\ndone "ok"', error=f"HTTP 401 {OPENAI_KEY}")
    tele.event("timing", command=f'type "{PASSWORD}"', extra={"nested": [f"key={OPENAI_KEY}"]})
    tele.close()
    raw = tele.path.read_text()
    assert PASSWORD not in raw and OPENAI_KEY not in raw
    assert [e["type"] for e in read_run(tele.path)] == ["turn_done", "timing"]
    if os.name != "nt":  # Windows has no POSIX modes; the user's profile folder is private there
        assert oct(tele.path.stat().st_mode & 0o777) == oct(0o600)


def test_scrub_keeps_structure():
    assert scrub({"n": 3, "ok": True, "xs": [None, 1.5]}) == {"n": 3, "ok": True, "xs": [None, 1.5]}


def test_an_event_reads_the_secret_values_once_and_scrubs_every_string(monkeypatch):
    from skydive.policy import redaction

    monkeypatch.setenv("OPENAI_API_KEY", OPENAI_KEY)
    reads = []
    real = redaction.proxy_passwords
    monkeypatch.setattr(redaction, "proxy_passwords", lambda: reads.append(1) or real())
    event = {"a": f"bad key {OPENAI_KEY}", "b": [f"key={OPENAI_KEY}", {"c": f'type "{PASSWORD}"'}], "n": 3}
    out = scrub(event)
    assert len(reads) == 1
    assert OPENAI_KEY not in str(out) and PASSWORD not in str(out) and out["n"] == 3
    # The same result as scrubbing each string on its own.
    assert out["a"] == scrub(event["a"]) and out["b"][0] == scrub(event["b"][0])
    assert redact(f"x {OPENAI_KEY}", secrets=redaction.secrets_in_use()) == redact(f"x {OPENAI_KEY}")
    # Values passed as extra still count when the secrets were read earlier.
    assert "extra-secret-value" not in redact("an extra-secret-value", ["extra-secret-value"], secrets=[])


def test_run_logs_default_to_the_data_folder_not_the_current_one(tmp_path):
    cfg = Config(data_dir=str(tmp_path / "data"))
    assert cfg.runs_path == tmp_path / "data" / "runs"
    assert Config(data_dir=str(tmp_path), runs_dir=str(tmp_path / "elsewhere")).runs_path == tmp_path / "elsewhere"


# ---------------------------------------------------------------- end to end


class LeakyProvider(FakeProvider):
    """Types a password on the first turn, then fails with the key in its error."""

    async def stream(self, *args, **kwargs):
        if self.calls:
            self.calls.append({"messages": args[0] if args else kwargs.get("messages")})
            raise ProviderError(f"HTTP 401: invalid api key {OPENAI_KEY} for request")
        async for chunk in super().stream(*args, **kwargs):
            yield chunk


def test_a_cli_run_leaks_no_secret_or_typed_text(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", OPENAI_KEY)
    monkeypatch.chdir(tmp_path)
    _fake_capture(monkeypatch)
    planner = LeakyProvider(script=[f'type "{PASSWORD}"\npress return\n', 'done "ok"\n'])
    monkeypatch.setattr("skydive.models.providers.get_provider", lambda *_: planner)
    cfg = Config(provider="fake:scripted", decider="fake", data_dir=str(tmp_path / "data"), max_turns=3)
    monkeypatch.setattr(args_cmd, "load_config", lambda *_: cfg)

    cli.main(["run", "--text", "log in to the dashboard", "--no-tap"])

    out = capsys.readouterr()
    logs = list((tmp_path / "data" / "runs").glob("*.jsonl"))
    assert len(logs) == 1, "the run log goes to the data folder"
    assert not (tmp_path / "runs").exists(), "nothing is written to the current folder"
    record = logs[0].read_text()
    events = read_run(logs[0])
    assert any(e["type"] == "provider_error" for e in events)  # the failure itself is recorded
    assert all("context" not in e for e in events if e["type"] == "turn")
    for text in (record, out.out, out.err):
        assert OPENAI_KEY not in text
    assert PASSWORD not in record
    assert "log in to the dashboard" not in json.dumps([e for e in events if e["type"] == "turn"])
    if os.name != "nt":
        assert os.stat(logs[0]).st_mode & 0o077 == 0


def test_a_refused_type_line_leaves_no_typed_text_in_the_run_log(monkeypatch, tmp_path, capsys):
    """The model writes a password with an unescaped quote in it: the grammar
    refuses the line, and its `rejected` row kept the words after the quote
    (in the line and in the reason quoting them back)."""
    monkeypatch.chdir(tmp_path)
    _fake_capture(monkeypatch)
    lines = [f'type "{PASSWORD[:4]}" then "{PASSWORD[4:]}"\n', f"type 'O''{PASSWORD}'\n", 'done "ok"\n']
    planner = FakeProvider(script=["".join(lines)])
    monkeypatch.setattr("skydive.models.providers.get_provider", lambda *_: planner)
    cfg = Config(provider="fake:scripted", decider="fake", data_dir=str(tmp_path / "data"), max_turns=2)
    monkeypatch.setattr(args_cmd, "load_config", lambda *_: cfg)

    cli.main(["run", "--text", "log in", "--no-tap", "--dry-run"])

    capsys.readouterr()
    (log,) = (tmp_path / "data" / "runs").glob("*.jsonl")
    events = read_run(log)
    assert sum(e["type"] == "rejected" for e in events) >= 1
    record = log.read_text()
    assert PASSWORD[4:] not in record and PASSWORD not in record


# Every spelling the grammar turns into a `type` command (review round): the
# `write` alias in any case, a colon with no space, the bracket form, no space
# at all, and element lines.
TYPE_SPELLINGS = [
    f'write "{PASSWORD}"',
    f'WRITE "{PASSWORD}"',
    f"write {PASSWORD}",
    f'type:"{PASSWORD}"',
    f'type: "{PASSWORD}"',
    f'type"{PASSWORD}"',
    f'type("{PASSWORD}")',
    f'write("{PASSWORD}")',
    f'type #3:"{PASSWORD}"',
    f'type#3 "{PASSWORD}"',
    f'write #3 "{PASSWORD}"',
    f'1. Type "{PASSWORD}"',
]


@pytest.mark.parametrize("line", TYPE_SPELLINGS)
def test_every_spelling_the_grammar_types_is_masked(line):
    from skydive.control.grammar import parse_line

    cmd = parse_line(line, elements={3: {"role": "AXTextField", "name": "Password"}})
    assert getattr(cmd, "verb", None) in {"type", "el_type"}, line  # the grammar does type it
    out = mask_typed(line)
    assert PASSWORD not in out and TYPED_PLACEHOLDER in out


@pytest.mark.parametrize(
    ("line", "secret"),
    [
        ("type 'don't tell: hunter2'", "hunter2"),
        ("Type 'Bob's pass: h5'", "h5"),
        ("type 'a_'b c9'", "c9"),
        ("type 'é'ñ x7'", "x7"),
        ("type don't tell hunter2", "hunter2"),
        ("click 1 2\ntype 'it's q8'\npress return", "q8"),
    ],
)
def test_an_apostrophe_does_not_end_the_masked_text(line, secret):
    """The grammar reads a single quote before a word character as an
    apostrophe (_quoted_end), so the mask must not stop there either."""
    from skydive.control.grammar import parse_line

    typed = next(c for c in map(parse_line, line.splitlines()) if getattr(c, "verb", None) == "type")
    assert secret in typed.args["text"]  # the grammar types the whole text
    out = mask_typed(line)
    assert secret not in out and TYPED_PLACEHOLDER in out, out
    assert "'" not in out.replace("press return", ""), out  # nothing of the text is left


def test_the_mask_ends_where_the_grammar_ends_the_quote():
    assert mask_typed("type 'it' then") == f"type {TYPED_PLACEHOLDER} then"
    # Unless the words after it end in a quote too: the grammar's argument is
    # one quoted span, `no' and 'x`, so none of it is kept (as in Swift).
    assert mask_typed("type 'no' and 'x'") == f"type {TYPED_PLACEHOLDER}"
    assert mask_typed("so type 'no' and 'x'") == f"so type {TYPED_PLACEHOLDER} and 'x'"  # prose: not a command


@pytest.mark.parametrize(
    "line",
    [
        # Refused for the words after the quote, the words ending in a quote:
        # the run log's `rejected` row kept the second quoted span (Swift's
        # TypedText masks all of it after the verb).
        'type "a" then "Zq9xK"',
        "type 'x' 'Zq9xK'",
        "type 'O''Brien Zq9xK'",
        'type #3 "a" then "Zq9xK"',
        "- write: 'a' 'Zq9xK'",
        # Typed as written: everything after the verb is the text.
        'type:#3 "a" then "Zq9xK"',
        "type: #3 'a''Zq9xK'",
        # Curly quotes: the grammar straightens them and types the text.
        "type\u201cZq9xK\u201d",
        "type\u2018don\u2019t Zq9xK\u2019",
        "click 1 2\ntype 'x' 'Zq9xK'\npress return",
    ],
)
def test_a_type_line_whose_argument_is_one_quoted_span_keeps_nothing_after_the_verb(line):
    from skydive.control.grammar import Command, parse_line

    for one in line.splitlines():
        cmd = parse_line(one)
        assert not (isinstance(cmd, Command) and cmd.verb == "type") or "Zq9xK" in cmd.args["text"]
    out = mask_typed(line)
    assert "Zq9xK" not in out and TYPED_PLACEHOLDER in out, out
    assert mask_typed(out) == out  # masking twice changes nothing more


def test_the_rejected_row_of_a_type_line_keeps_no_text(tmp_path, monkeypatch):
    """The grammar's reason quotes the words after the quote back to the
    model; the run log keeps only why the line was refused."""
    from skydive.agent.planner import rejected_reason
    from skydive.control.grammar import parse_line

    p = parse_line(f'type "a" then "{PASSWORD}"')
    assert PASSWORD in p.reason  # the model is told what was wrong
    assert PASSWORD not in rejected_reason(p) and rejected_reason(p).startswith("unexpected words")
    other = parse_line('say "a" then "b"')
    assert rejected_reason(other) == other.reason


def test_every_type_alias_of_the_grammar_is_masked():
    from skydive.control.grammar import VERB_ALIASES

    for alias in (k for k, v in VERB_ALIASES.items() if v == "type"):
        assert PASSWORD not in mask_typed(f'{alias.upper()}:"{PASSWORD}"'), alias


@pytest.mark.parametrize("text", ['{"type": "click", "x": 1}', "{'verb': 'type'}", 'prototype "x"', "a write-up"])
def test_the_word_type_in_data_or_other_words_is_left_alone(text):
    assert mask_typed(text) == text


def test_aliases_reach_no_log_unmasked(tmp_path):
    from skydive.policy.audit import AuditLog

    tele = Telemetry(tmp_path / "runs", SessionClock())
    for line in TYPE_SPELLINGS:
        tele.event("turn_done", text=line)
    tele.close()
    assert PASSWORD not in tele.path.read_text()
    audit = AuditLog(tmp_path / "audit")
    for line in TYPE_SPELLINGS:
        audit.record("decision", command=line)
    audit.close()
    assert all(PASSWORD not in p.read_text() for p in (tmp_path / "audit").iterdir())
