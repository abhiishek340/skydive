"""P-03: audit log retention removes whole files of earlier runs only, oldest
first, never the running log, and records what it removed."""

import json
import os

import pytest

from skydive.policy.audit import AuditLog, prune, verify
from skydive.system.config import ConfigError

DAY = 86400
NOW = 1_800_000_000.0


def stem(n):
    """An audit log's name as AuditLog writes it: date, time, pid, 6 hex digits."""
    return f"20260101-0000{n % 60:02d}-{4000 + n}-{n:06x}"


def old_log(folder, name, age_days, records=3):
    log = AuditLog(folder, name=name)
    for i in range(records):
        log.record("decision", line=f"click {i} {i}", outcome="allow")
    log.close()
    t = NOW - age_days * DAY
    os.utime(log.path, (t, t))
    return log.path


def kinds(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_logs_older_than_keep_days_go_and_the_rest_still_verify(tmp_path):
    folder = tmp_path / "audit"
    gone = old_log(folder, stem(1), 400)
    kept = old_log(folder, stem(2), 10)
    log = AuditLog(folder, name="now", keep_days=365, now=NOW)
    log.close()
    assert not gone.exists() and kept.exists()
    assert verify(kept).ok and verify(log.path).ok
    prune_rec = [r for r in kinds(log.path) if r["kind"] == "prune"]
    assert (
        prune_rec == [prune_rec[0]] and prune_rec[0]["removed"] == 1 and prune_rec[0]["files"] == [f"{stem(1)}.jsonl"]
    )


def test_the_size_limit_removes_the_oldest_first_until_the_folder_fits(tmp_path):
    folder = tmp_path / "audit"
    paths = [old_log(folder, stem(i), 30 - i, records=4000) for i in range(4)]
    size = paths[0].stat().st_size
    assert size > 300_000  # each about a third of a MiB or more
    budget_mb = 1
    log = AuditLog(folder, name="now", keep_mb=budget_mb, now=NOW)
    log.close()
    left = sorted(p for p in paths if p.exists())
    assert left and paths[0] not in left  # the oldest went first
    assert left == paths[len(paths) - len(left) :]  # and only a run of the oldest
    total = sum(p.stat().st_size for p in folder.glob("*.jsonl"))
    assert total <= budget_mb * 1024 * 1024 + log.path.stat().st_size


def test_the_running_log_is_never_removed_even_when_it_alone_is_too_big(tmp_path):
    folder = tmp_path / "audit"
    log = AuditLog(folder, name="now", keep_mb=1, now=NOW)
    for i in range(6000):
        log.record("decision", line=f"click {i} {i}", outcome="allow")
    assert prune(folder, keep_mb=1, keep=log.path, now=NOW) == []
    log.close()
    assert log.path.exists() and verify(log.path).ok


def test_a_log_written_in_the_last_day_is_kept_whatever_the_limits(tmp_path):
    folder = tmp_path / "audit"
    other_brain = old_log(folder, stem(1), 0.5, records=6000)
    log = AuditLog(folder, name="now", keep_days=1, keep_mb=1, now=NOW)
    log.close()
    assert other_brain.exists()
    assert "prune" not in [r["kind"] for r in kinds(log.path)]


def test_zero_limits_keep_everything_and_write_no_prune_record(tmp_path):
    folder = tmp_path / "audit"
    ancient = old_log(folder, stem(1), 5000)
    log = AuditLog(folder, name="now", now=NOW)
    log.close()
    assert ancient.exists()
    assert "prune" not in [r["kind"] for r in kinds(log.path)]


def test_only_plain_log_files_are_touched(tmp_path):
    folder = tmp_path / "audit"
    old_log(folder, stem(1), 400)
    other = folder / "notes.txt"
    other.write_text("keep me", encoding="utf-8")
    sub = folder / f"{stem(3)}.jsonl"
    sub.mkdir()
    t = NOW - 400 * DAY
    for p in (other, sub):
        os.utime(p, (t, t))
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n", encoding="utf-8")
    os.utime(outside, (t, t))
    link = folder / f"{stem(2)}.jsonl"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        link = None
    removed = prune(folder, keep_days=1, now=NOW)
    assert [p.name for p in removed] == [f"{stem(1)}.jsonl"]
    assert other.exists() and sub.is_dir() and outside.exists()
    if link is not None:
        assert link.is_symlink()


def test_a_missing_folder_prunes_nothing(tmp_path):
    assert prune(tmp_path / "nope", keep_days=1, now=NOW) == []


def test_a_prune_record_names_at_most_fifty_files_but_counts_them_all(tmp_path):
    folder = tmp_path / "audit"
    for i in range(55):
        old_log(folder, stem(i), 400, records=0)
    log = AuditLog(folder, name="now", keep_days=30, now=NOW)
    log.close()
    rec = next(r for r in kinds(log.path) if r["kind"] == "prune")
    assert rec["removed"] == 55 and len(rec["files"]) == 50
    assert verify(log.path).ok


def test_a_working_folder_config_cannot_shorten_retention(tmp_path, monkeypatch, capsys):
    from skydive.system import config as config_mod

    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text("audit_keep_days = 1\naudit_keep_mb = 1\n", encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    cfg = config_mod.load_config()
    assert (cfg.audit_keep_days, cfg.audit_keep_mb) == (365, 100)
    err = capsys.readouterr().err
    assert "ignoring audit_keep_days, audit_keep_mb from" in err


@pytest.mark.parametrize("key", ["audit_keep_days", "audit_keep_mb"])
def test_negative_limits_are_refused(tmp_path, monkeypatch, key):
    from skydive.system import config as config_mod

    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv(f"SKYDIVE_{key.upper()}", "-1")
    with pytest.raises(ConfigError, match=key):
        config_mod.load_config()


def test_only_files_named_like_an_audit_log_are_pruned(tmp_path):
    """A run log (runs_dir pointed here, or a copy) or any other .jsonl in the
    audit folder is never the audit retention's to remove, however old."""
    folder = tmp_path / "audit"
    gone = old_log(folder, stem(1), 400)
    t = NOW - 400 * DAY
    others = [
        "s_" + "ab" * 16 + ".jsonl",  # a serve session's run log
        "20261223-101010-abcdef.jsonl",  # a CLI run's run log
        "notes.jsonl",
        f"{stem(2)}.jsonl.bak",
        f"x{stem(3)}.jsonl",
        "20260101-000001-pid-abcdef.jsonl",
    ]
    for name in others:
        (folder / name).write_text("{}\n", encoding="utf-8")
        os.utime(folder / name, (t, t))
    log = AuditLog(folder, keep_days=30, keep_mb=0, now=NOW)  # its own name, as a brain writes it
    log.close()
    assert not gone.exists()
    assert all((folder / name).exists() for name in others)
    assert log.path.exists() and verify(log.path).ok
    assert [r for r in kinds(log.path) if r["kind"] == "prune"][0]["files"] == [f"{stem(1)}.jsonl"]


def test_an_audit_logs_own_name_is_one_the_prune_matches(tmp_path):
    from skydive.policy.audit import AUDIT_LOG_NAME

    log = AuditLog(tmp_path / "audit")
    log.close()
    assert AUDIT_LOG_NAME.fullmatch(log.path.name)
