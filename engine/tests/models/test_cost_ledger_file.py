"""costs.jsonl as a file: hand-edited, cut off, huge, written by two brains
at once, or on a disk that refuses the write. The ledger never crashes a task."""

import json
import os
import sys
import threading

import pytest

from skydive.models import costs
from skydive.models.costs import CostMeter
from skydive.system.config import Config


def meter(tmp_path, cap=0.0):
    cfg = Config(daily_budget_usd=cap, costs={"fake:x": {"input": 1.0, "output": 2.0}})
    return CostMeter(cfg, tmp_path / "costs.jsonl", clock=lambda: 1_700_000_000.0)


def test_a_round_trip(tmp_path):
    m = meter(tmp_path)
    m.turn("s:1", "fake:x", 1_000_000, 500_000)
    m.turn("s:1", "fake:x", 0, 1_000_000)
    assert m.task_total("s:1") == (4.0, 1_000_000, 1_500_000)
    assert m.spent_today() == 4.0


def test_hand_edited_lines_with_wrong_types_are_skipped_not_fatal(tmp_path):
    m = meter(tmp_path)
    m.turn("s:1", "fake:x", 1_000_000, 0)
    day = m._day()
    bad = [
        {"task": "s:1", "day": day, "usd": "lots", "input_tokens": "many", "output_tokens": None},
        {"task": "s:1", "day": day, "usd": True, "input_tokens": [1], "output_tokens": {"a": 1}},
        {"task": "s:1", "day": day, "usd": -5, "input_tokens": -3, "output_tokens": 1.5},
        ["not", "a", "row"],
        "text",
    ]
    with open(m.path, "a") as fh:
        for row in bad:
            fh.write(json.dumps(row) + "\n")
        fh.write('{"task": "s:1", "usd": 1e400, "day": "' + day + '"}\n')  # inf after parsing
        fh.write('{"task": "s:1", "usd": 0.5, "day": "' + day + '", "input_tokens": 10')  # cut off by a crash
    total, tin, tout = m.task_total("s:1")  # must not raise
    spent = m.spent_today()
    assert tin >= 1_000_000 and tout >= 0
    assert spent == 1.0  # only the real priced line counts: no bool, string, negative or infinite cost
    assert total is None or total == 1.0


def test_two_brains_appending_at_once_keep_every_line(tmp_path):
    def worker(i):
        m = meter(tmp_path)
        for _ in range(200):
            m.turn(f"s{i}:1", "fake:x", 10, 10)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    lines = (tmp_path / "costs.jsonl").read_text().splitlines()
    assert len(lines) == 800 and all(json.loads(line) for line in lines)


def test_a_huge_ledger_still_answers(tmp_path):
    m = meter(tmp_path)
    row = json.dumps({"day": "2001-01-01", "task": "old", "usd": 0.01, "input_tokens": 1, "output_tokens": 1})
    m.path.write_text((row + "\n") * 100_000)
    m.turn("s:1", "fake:x", 1_000_000, 0)
    assert m.spent_today() == 1.0 and m.task_total("s:1")[0] == 1.0


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX permissions")
def test_a_read_only_ledger_never_fails_the_model_call(tmp_path, capsys):
    m = meter(tmp_path)
    m.turn("s:1", "fake:x", 1, 1)
    m.path.chmod(0o400)
    try:
        with costs.metering(m, "s:2"):
            costs.report("fake:x", 10, 10, kind="planner")  # never raises
        assert "cost ledger write failed" in capsys.readouterr().err
        assert m.task_total("s:1")[1] == 1  # the old lines still read
    finally:
        m.path.chmod(0o600)


def test_an_unreadable_ledger_with_a_cap_set_still_checks(tmp_path):
    m = meter(tmp_path, cap=1.0)
    m.path.write_bytes(b"\xff\xfe\x00garbage\n")
    m.check_budget("fake:x")  # a ledger it cannot read counts as no spend, never a crash
