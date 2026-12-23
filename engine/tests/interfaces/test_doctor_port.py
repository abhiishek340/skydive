"""`skydive doctor` reports on the brain's port the way `skydive serve` picks it:
--port, else SKYDIVE_PORT, else 8765. Before: it always probed and named 8765.

The probe is patched: nothing connects to any port, the real 8765 included."""

from unittest.mock import AsyncMock

import pytest

from skydive.interfaces import cli
from skydive.interfaces.commands import doctor as doctor_cmd
from skydive.system.config import Config


@pytest.fixture
def doctor(monkeypatch, capsys):
    monkeypatch.delenv("SKYDIVE_PORT", raising=False)
    cfg = Config(provider="fake:demo", decider="local")
    monkeypatch.setattr(doctor_cmd, "config_from_args", lambda args: cfg)
    monkeypatch.setattr(doctor_cmd, "_perm_checks", list)
    monkeypatch.setattr(doctor_cmd, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(doctor_cmd, "app_selection", lambda: (None, None))
    monkeypatch.setattr(doctor_cmd, "agent_accounts_check", list)
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(doctor_cmd, check, lambda cfg: ("ok", None))
    from skydive.perception import displays

    monkeypatch.setattr(displays, "list_displays", list)
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))

    def run(*argv, up=False):
        probed = []

        def probe(host, port):
            probed.append((host, port))
            return up

        monkeypatch.setattr(doctor_cmd, "_port_open", probe)
        assert cli.main(["doctor", *argv]) == 0
        return probed, capsys.readouterr().out

    return run


def test_doctor_probes_8765_by_default(doctor):
    probed, out = doctor()
    assert probed == [("127.0.0.1", 8765)]
    assert "Brain on 127.0.0.1:8765: not running" in out
    assert "by hand: skydive serve)" in out or "start with skydive serve)" in out


def test_doctor_honours_skydive_port(doctor, monkeypatch):
    monkeypatch.setenv("SKYDIVE_PORT", "18999")
    probed, out = doctor(up=True)
    assert probed == [("127.0.0.1", 18999)]
    assert "Brain on 127.0.0.1:18999: running" in out
    assert "8765" not in out


def test_doctor_port_flag_wins_over_the_env(doctor, monkeypatch):
    monkeypatch.setenv("SKYDIVE_PORT", "18999")
    probed, out = doctor("--port", "19001")
    assert probed == [("127.0.0.1", 19001)]
    assert "Brain on 127.0.0.1:19001: not running" in out
    assert "skydive serve --port 19001" in out  # the hint starts a brain doctor would find


def test_serve_and_doctor_pick_the_same_port(monkeypatch):
    for env, want in [(None, 8765), ("18999", 18999), (" 18999 ", 18999), ("", 8765)]:
        if env is None:
            monkeypatch.delenv("SKYDIVE_PORT", raising=False)
        else:
            monkeypatch.setenv("SKYDIVE_PORT", env)
        parser = cli.build_parser()
        assert parser.parse_args(["serve"]).port == want
        assert parser.parse_args(["doctor"]).port == want


@pytest.mark.parametrize("command", ["serve", "doctor"])
@pytest.mark.parametrize("env", ["abc", "0", "70000"])
def test_a_bad_skydive_port_is_one_clear_line(command, env, monkeypatch, capsys):
    monkeypatch.setenv("SKYDIVE_PORT", env)
    monkeypatch.setattr(doctor_cmd, "_port_open", lambda *a: pytest.fail("nothing may be probed"))
    with pytest.raises(SystemExit) as exit:
        cli.main([command])
    assert exit.value.code == 2
    err = capsys.readouterr().err
    assert "argument --port" in err and "Traceback" not in err


def test_a_bad_skydive_port_never_breaks_another_command(monkeypatch):
    monkeypatch.setenv("SKYDIVE_PORT", "abc")
    args = cli.build_parser().parse_args(["run", "--text", "hi"])
    assert not hasattr(args, "port")
