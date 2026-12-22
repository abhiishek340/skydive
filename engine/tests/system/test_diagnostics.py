"""Diagnostics bundle (T10.3, upstream #153; approach from upstream PR #394)."""

import json
import zipfile
from argparse import Namespace

from skydive.system import diagnostics
from skydive.system.diagnostics import ENTRIES, LOG_LINES, build_bundle

CANARY_KEY = "-".join(["sk", "proj", "CANARYkey0123456789abcdefABCDEF"])  # built at runtime: no literal key
CANARY_TYPED = "canary-typed-5512"
CANARY_SCREEN = "canary-screen-7730"


def fixture_log(tmp_path, extra_lines=0):
    log = tmp_path / "brain.log"
    lines = [f"filler line {i}\n" for i in range(extra_lines)]
    lines += [
        f"provider error: 401 for key {CANARY_KEY}\n",
        f'dispatch: type "{CANARY_TYPED}" (ok)\n',
        f'model wrote: say "I see {CANARY_SCREEN} on screen"\n',
        f'note "{CANARY_SCREEN}"\n',
        "the last line\n",
    ]
    log.write_text("".join(lines))
    return log


def fixture_runs(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    records = [
        {"t": 0.1, "type": "turn", "turn": 1},
        {"t": 0.2, "type": "timing", "turn": 1, "command": f'type "{CANARY_TYPED}"', "clocks": {"total": 412.0}},
        {"t": 0.3, "type": "timing", "turn": 1, "command": "click 10 10", "clocks": {"total": 98.5}},
    ]
    (runs / "20261222-0001.jsonl").write_text("\n".join(json.dumps(r) for r in records) + "\nnot json\n")
    return runs


def read(path):
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name).decode() for name in z.namelist()}


def bundle(tmp_path, **kw):
    path = tmp_path / "out" / "bundle.zip"
    names = build_bundle(
        path,
        doctor_text=kw.get("doctor", f"Configured: provider=openai:x key {CANARY_KEY}\n"),
        permission_checks=[("Screen Recording", "granted", "ok"), ("Accessibility", "missing", "grant it")],
        brain_log=kw["log"] if "log" in kw else fixture_log(tmp_path),
        runs_dir=kw["runs"] if "runs" in kw else fixture_runs(tmp_path),
    )
    return names, read(path)


def test_the_bundle_has_exactly_the_listed_entries(tmp_path):
    names, files = bundle(tmp_path)
    assert names == list(ENTRIES) and sorted(files) == sorted(ENTRIES)


def test_no_canary_key_typed_text_or_screen_text_survives(tmp_path):
    _, files = bundle(tmp_path)
    everything = "\n".join(files.values())
    assert CANARY_KEY not in everything
    assert CANARY_TYPED not in everything
    assert CANARY_SCREEN not in everything
    assert "the last line" in files["brain.log"]  # the rest of the log is kept
    assert "Accessibility: missing (grant it)" in files["permissions.txt"]
    assert "skydive " in files["versions.txt"] and "python " in files["versions.txt"]


def test_the_last_run_is_a_timing_table(tmp_path):
    _, files = bundle(tmp_path)
    run = files["last-run.txt"]
    assert "run log: 20261222-0001.jsonl" in run
    assert "click 10 10  total_ms=98.5" in run
    assert "total_ms=412.0" in run and CANARY_TYPED not in run


def test_the_log_keeps_only_its_last_lines(tmp_path):
    _, files = bundle(tmp_path, log=fixture_log(tmp_path, extra_lines=500))
    lines = files["brain.log"].splitlines()
    assert len(lines) == LOG_LINES and lines[-1] == "the last line"


def test_missing_inputs_are_said_plainly(tmp_path):
    _, files = bundle(tmp_path, log=tmp_path / "nope.log", runs=tmp_path / "no-runs", doctor="")
    assert files["brain.log"] == files["last-run.txt"] == files["doctor.txt"] == "none recorded\n"


def test_the_command_writes_the_zip_and_sends_nothing(tmp_path, monkeypatch, capsys):
    from skydive.interfaces.commands import doctor as doctor_mod

    pinged = []

    def fake_doctor(args):
        pinged.append(args.ping)
        print(f"skydive doctor\nkey {CANARY_KEY}")
        return 0

    monkeypatch.setattr(doctor_mod, "_doctor", fake_doctor)
    monkeypatch.setattr(doctor_mod, "_perm_checks", lambda: [("Microphone", "granted", "ok")])
    monkeypatch.setenv("SKYDIVE_DATA_DIR", str(tmp_path / "data"))
    out = tmp_path / "d.zip"
    args = Namespace(bundle=str(out), brain_log=str(fixture_log(tmp_path)), ping=True, config=None)
    monkeypatch.setattr(doctor_mod, "config_from_args", lambda a: diagnostics_cfg(tmp_path))
    assert doctor_mod.cmd_doctor(args) == 0
    assert pinged == [False]  # never pings while bundling
    files = read(out)
    assert sorted(files) == sorted(ENTRIES) and CANARY_KEY not in "".join(files.values())
    printed = capsys.readouterr().out
    assert f"Saved {out}" in printed and "Nothing was uploaded" in printed


def diagnostics_cfg(tmp_path):
    from skydive.system.config import Config

    return Config(data_dir=str(tmp_path / "data"))


def test_payload_scrubbing_leaves_other_lines_alone():
    assert diagnostics.scrubbed('click 10 10\nopen "Mail"\n') == 'click 10 10\nopen "[text]"\n'
