"""scheduled-runs.json (T11.3) as a file: damaged, hand-edited, huge, shared
by two brains, or on a disk that refuses the write."""

import json
import os
import sys
import threading
from unittest import mock

import pytest

from skydive.gateway.schedules import ScheduledRuns


def test_hand_edited_values_that_are_not_counts_are_ignored(tmp_path):
    runs = ScheduledRuns(tmp_path)
    runs.path.write_text(json.dumps({"a": 2, "b": True, "c": -1, "d": "3", "e": 1.5, "f": None}))
    # true is not a count: it must not skip a routine's first dry run
    assert runs.counts() == {"a": 2}
    assert runs.count("b") == 0


@pytest.mark.parametrize("body", ["", "[]", "null", "{", "\x00\x01", '{"a": 1', "7"])
def test_an_empty_partial_or_wrong_shaped_file_counts_as_no_runs(tmp_path, body):
    runs = ScheduledRuns(tmp_path)
    runs.path.write_text(body)
    assert runs.counts() == {}
    assert runs.record("a") == 0 and runs.count("a") == 1  # and the next record repairs it


def test_a_huge_file_still_loads(tmp_path):
    runs = ScheduledRuns(tmp_path)
    runs.path.write_text(json.dumps({f"run r{i}#{i:012x}": i for i in range(50_000)}))
    assert runs.count("run r49999#00000000c34f") == 49_999
    assert runs.record("new") == 0 and len(runs.counts()) == 50_001


def test_two_brains_recording_at_once_never_corrupt_the_file(tmp_path):
    def worker(name):
        r = ScheduledRuns(tmp_path)
        for _ in range(40):
            try:
                r.record(name)
            except OSError:
                pass  # a lost race may fail one write; it must not damage the file

    threads = [threading.Thread(target=worker, args=(f"r{i}",)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    data = json.loads((tmp_path / "scheduled-runs.json").read_text())  # always valid JSON
    assert isinstance(data, dict) and data
    assert not [p for p in os.listdir(tmp_path) if p != "scheduled-runs.json"]  # no temp files left


def test_a_full_disk_leaves_the_old_counts_and_no_temp_file(tmp_path):
    runs = ScheduledRuns(tmp_path)
    runs.record("a")
    real_dump = json.dump

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    with mock.patch("skydive.gateway.schedules.json.dump", full), pytest.raises(OSError):
        runs.record("a")
    assert real_dump is json.dump
    assert runs.count("a") == 1
    assert os.listdir(tmp_path) == ["scheduled-runs.json"]


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX permissions")
def test_a_read_only_data_folder_raises_oserror_and_keeps_the_counts(tmp_path):
    runs = ScheduledRuns(tmp_path)
    runs.record("a")
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(OSError):
            runs.record("a")
        assert runs.count("a") == 1
    finally:
        tmp_path.chmod(0o700)
