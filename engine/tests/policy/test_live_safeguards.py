"""S-07: skydive run --live keeps Esc-Esc and the risk check on every OS."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from skydive.interfaces import cli
from skydive.interfaces.commands import run as run_cmd


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_live_without_the_input_monitor_is_refused_everywhere(monkeypatch, capsys, platform):
    monkeypatch.setattr(run_cmd, "sys", SimpleNamespace(platform=platform, stderr=None))
    monkeypatch.setattr(run_cmd, "_run_async", lambda *_: pytest.fail("unexpected live input"))
    assert cli.main(["run", "--live", "--yes-live", "--provider", "ollama:test", "--text", "hi", "--no-tap"]) == 2
    assert "requires the Esc" in capsys.readouterr().out


def test_dry_run_may_still_skip_the_input_monitor(monkeypatch):
    seen = {}

    async def fake_run(args, cfg):
        seen["no_tap"] = args.no_tap
        return 0

    monkeypatch.setattr(run_cmd, "_run_async", fake_run)
    assert cli.main(["run", "--provider", "ollama:test", "--text", "hi", "--no-tap"]) == 0
    assert seen == {"no_tap": True}


def test_live_turns_an_off_risk_check_back_on(monkeypatch, capsys, tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text(f'risk_check = "off"\ndata_dir = "{tmp_path.as_posix()}"\n', encoding="utf-8")
    seen = {}

    async def fake_run(args, cfg):
        seen["risk_check"] = cfg.risk_check
        return 0

    monkeypatch.setattr(run_cmd, "_run_async", fake_run)
    base = ["run", "--config", str(conf), "--provider", "ollama:test", "--text", "hi"]
    assert cli.main([*base, "--live", "--yes-live"]) == 0
    assert seen["risk_check"] == "mutating"
    assert 'risk_check = "off" does not apply' in capsys.readouterr().out
    # Dry-run injects nothing: the setting is honoured there.
    assert cli.main(base) == 0
    assert seen["risk_check"] == "off"
