"""T5.8: the audit log is append-only, redacted and hash-chained; a tampered
or truncated log fails verification."""

import asyncio
import json
import os
import stat
import sys

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.interfaces import cli
from skydive.models.deciders.fake import FakeDecider
from skydive.policy.audit import AuditLog, verify
from skydive.policy.gate import SafetyGate

SECRET = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0" * 2


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def log_with(tmp_path, n=3):
    log = AuditLog(tmp_path / "audit", name="run")
    for i in range(n):
        log.record("decision", line=f"click {i} {i}", outcome="allow")
    log.close()
    return log.path


def lines(path):
    return path.read_text(encoding="utf-8").splitlines(keepends=True)


def test_the_log_writes_lf_and_a_windows_log_with_crlf_still_verifies(tmp_path):
    """Before: Windows text mode wrote \\r\\n, and the strict line check
    refused every line, so no Windows log ever verified."""
    path = log_with(tmp_path)
    raw = open(path, "rb").read()
    assert b"\r\n" not in raw
    crlf = tmp_path / "windows.jsonl"
    crlf.write_bytes(raw.replace(b"\n", b"\r\n"))
    assert verify(crlf).ok
    tampered = tmp_path / "tampered.jsonl"
    tampered.write_bytes(raw.replace(b"\n", b"\r\n").replace(b'"decision"', b'"decision" ', 1))
    assert not verify(tampered).ok


def test_a_clean_log_verifies(tmp_path):
    path = log_with(tmp_path)
    check = verify(path)
    assert check.ok and check.records == 5  # start, three decisions, end
    kinds = [json.loads(line)["kind"] for line in lines(path)]
    assert kinds == ["start", "decision", "decision", "decision", "end"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_the_log_is_private(tmp_path):
    path = log_with(tmp_path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


def test_typed_text_and_keys_never_reach_the_log(tmp_path):
    log = AuditLog(tmp_path / "audit", name="run")
    log.record("decision", line='type "my pin is 4321"', reason=f"key {SECRET} in text")
    log.close()
    text = log.path.read_text(encoding="utf-8")
    assert "4321" not in text and SECRET not in text
    assert "[typed text]" in text


def rewrite(path, new_lines):
    path.write_text("".join(new_lines), encoding="utf-8")


def tamper_field(ls):
    rec = json.loads(ls[2])
    rec["outcome"] = "deny"
    ls[2] = json.dumps(rec, separators=(",", ":")) + "\n"
    return ls


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (tamper_field, "hash mismatch"),
        (lambda ls: ls[:2] + ls[3:], "seq"),  # a middle line removed
        (lambda ls: [ls[0], ls[2], ls[1], *ls[3:]], "seq"),  # reordered
        (lambda ls: ls[:-1], "no end record"),  # the tail cut off
        (lambda ls: ls[:-1] + [ls[-1][:-10]], "cut off"),  # cut mid-line
        (lambda ls: ls[1:], "seq"),  # the start removed
        (lambda ls: [], "empty log"),
        # A key given twice: the parser keeps the last (the hash still
        # matches), a person reading the file sees the first.
        (lambda ls: [ls[0], ls[1].replace('{"seq":1,', '{"seq":1,"outcome":"deny",', 1), *ls[2:]], "not as the log"),
        (lambda ls: [ls[0], ls[1].replace(',"kind"', ', "kind"', 1), *ls[2:]], "not as the log"),  # spacing added
    ],
)
def test_a_tampered_or_truncated_log_fails(tmp_path, change, problem):
    path = log_with(tmp_path)
    rewrite(path, change(lines(path)))
    check = verify(path)
    assert not check.ok and problem in check.problem, check


def test_a_rehashed_line_still_breaks_the_chain(tmp_path):
    # Recomputing the edited line's own hash does not help: the next line's
    # `prev` no longer matches.
    from skydive.policy.audit import digest

    path = log_with(tmp_path)
    ls = lines(path)
    rec = json.loads(ls[2])
    rec["outcome"] = "deny"
    rec["hash"] = digest(rec)
    ls[2] = json.dumps(rec, separators=(",", ":")) + "\n"
    rewrite(path, ls)
    assert "chain broken" in verify(path).problem


def test_logs_written_before_lines_were_ascii_still_verify(tmp_path):
    path = log_with(tmp_path, n=0)
    log = AuditLog(tmp_path / "audit2", name="run")
    log.record("decision", reason="Envoyer à Zoë 日本")
    log.close()
    ls = [json.dumps(json.loads(line), ensure_ascii=False, separators=(",", ":")) + "\n" for line in lines(log.path)]
    assert any("日本" in line for line in ls)
    rewrite(path, ls)
    assert verify(path).ok


def test_a_running_brains_log_passes_only_when_allowed(tmp_path):
    log = AuditLog(tmp_path / "audit", name="run")
    log.record("decision", line="click 1 1")
    assert not verify(log.path).ok
    assert verify(log.path, allow_open=True).ok
    log.close()


def test_the_gate_records_decisions_and_answers(tmp_path):
    log = AuditLog(tmp_path / "audit", name="run")

    async def approve(_cmd, _v):
        return True

    async def decline(_cmd, _v):
        return False

    async def go():
        for confirm in (approve, decline):
            g = SafetyGate(
                FakeDecider({"risk": 0}),
                platform="macos",
                live=True,
                confirm=confirm,
                audit=log,
                audit_context={"session": "s_test", "mode": "background"},
            )
            await g.check(parse_line("press cmd+delete"), None, "Task: x")
        await SafetyGate(FakeDecider({"risk": 0}), platform="macos", audit=log).check(parse_line("scroll 5 5 0 300"))

    asyncio.run(go())
    log.close()
    recs = [json.loads(line) for line in lines(log.path)]
    decisions = [r for r in recs if r["kind"] == "decision"]
    answers = [r for r in recs if r["kind"] == "confirmation"]
    assert [d["outcome"] for d in decisions] == ["ask", "ask", "allow"]
    assert decisions[0]["stage"] == "floor" and decisions[0]["session"] == "s_test"
    assert [(a["approved"], a["outcome"]) for a in answers] == [(True, "allow"), (False, "deny")]
    assert verify(log.path).ok


def test_skydive_audit_verify(tmp_path, capsys):
    good = log_with(tmp_path)
    assert cli.main(["audit", "verify", str(good)]) == 0
    assert "ok" in capsys.readouterr().out
    rewrite(good, lines(good)[:-1])
    assert cli.main(["audit", "verify", str(good)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_skydive_audit_verify_reads_the_data_folder(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'data_dir = "{tmp_path.as_posix()}"\n', encoding="utf-8")
    assert cli.main(["audit", "verify", "--config", str(cfg)]) == 0
    assert "no audit logs" in capsys.readouterr().out
    log_with(tmp_path)
    assert cli.main(["audit", "verify", "--config", str(cfg)]) == 0
    assert "1 of 1 logs verified" in capsys.readouterr().out


def test_a_session_hands_its_audit_log_to_every_gate(tmp_path):
    from skydive.gateway.session import Session
    from skydive.system.config import Config

    log = AuditLog(tmp_path / "audit", name="run")
    s = Session(Config(provider="fake:scripted", decider="fake"), audit=log)
    gate = s.brain().gate
    assert gate.audit is log and gate.audit_context == {"session": s.id, "mode": "dry-run"}
    log.close()


def test_serve_writes_one_log_and_closes_it(tmp_path, monkeypatch):
    """The brain the app starts (serve) opens a log in its data folder and
    writes its end record when it stops."""
    from contextlib import asynccontextmanager

    from websockets.asyncio.server import serve as listen

    import skydive.gateway.hub as server
    from skydive.system.config import Config

    async def run():
        ready = asyncio.get_running_loop().create_future()

        @asynccontextmanager
        async def capture_port(*args, **kwargs):
            async with listen(*args, **kwargs) as listener:
                ready.set_result(listener.sockets[0].getsockname()[1])
                yield listener

        monkeypatch.setattr(server, "listen", capture_port)
        monkeypatch.setattr(server, "socket_path", lambda port: tmp_path / "control.sock")
        monkeypatch.setattr(server, "write_token", lambda *a: None)
        monkeypatch.setattr(server, "remove_token", lambda *a: None)
        task = asyncio.create_task(server.serve("127.0.0.1", 0, Config(data_dir=str(tmp_path))))
        await asyncio.wait_for(ready, 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    logs = list((tmp_path / "audit").glob("*.jsonl"))
    assert len(logs) == 1 and verify(logs[0]).ok


def test_two_logs_in_one_second_get_their_own_files(tmp_path):
    a, b = AuditLog(tmp_path / "audit"), AuditLog(tmp_path / "audit")
    assert a.path != b.path
    a.close()
    b.close()


def test_a_working_folder_config_cannot_turn_the_audit_log_off(tmp_path, monkeypatch, capsys):
    from skydive.system import config as config_mod

    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text("audit_log = false\n", encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    assert config_mod.load_config().audit_log is True
    assert "ignoring audit_log" in capsys.readouterr().err
