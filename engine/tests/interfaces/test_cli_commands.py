"""T4.4: the CLI parses and dispatches; each command lives in
interfaces/commands, and `skydive run` builds the brain from the same
pieces as the gateway's app sessions (BrainConfig.for_mode, system.keys)."""

import ast
import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from skydive.agent.config import BrainConfig
from skydive.gateway.session import Session
from skydive.interfaces import cli
from skydive.interfaces.commands import doctor as doctor_cmd
from skydive.system.config import Config
from skydive.system.keys import key_vendor, usable_decider, vendor_has_key

CLI = Path(cli.__file__)


def test_cli_module_is_under_600_lines():
    assert len(CLI.read_text(encoding="utf-8").splitlines()) < 600


def test_cli_defines_no_command_bodies():
    """cli.py holds the parser, the dispatch wrappers and main only."""
    tree = ast.parse(CLI.read_text(encoding="utf-8"))
    defs = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert defs == {"_command", "build_parser", "main"}


def _fresh_import(code):
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout.split()


def test_importing_the_cli_loads_no_command():
    loaded = _fresh_import(
        "import sys, skydive.interfaces.cli; print(*[m for m in sys.modules if m.startswith('skydive.interfaces.commands.')])"
    )
    assert loaded == []


def test_the_gateway_does_not_import_the_cli():
    """Key checks come from system.keys: an app session never loads the CLI."""
    loaded = _fresh_import(
        "import sys\n"
        "from skydive.gateway.session import Session\n"
        "from skydive.system.config import Config\n"
        "for spec in ('openai:gpt-6-luna', 'local'):\n"
        "    try:\n"
        "        Session(Config()).require_key(spec)\n"
        "    except Exception:\n"
        "        pass\n"
        "print(*[m for m in sys.modules if m.startswith('skydive.interfaces')])"
    )
    assert loaded == []


def test_wrappers_dispatch_to_the_command_module(monkeypatch):
    seen = []
    monkeypatch.setattr(doctor_cmd, "cmd_doctor", lambda args: seen.append(args.cmd) or 7)
    assert cli.main(["doctor"]) == 7
    assert seen == ["doctor"]
    assert cli.cmd_doctor.__name__ == "cmd_doctor"


@pytest.mark.parametrize("cmd", ["run", "doctor", "models", "replay", "bench", "serve", "speech-model", "mcp", "notes"])
def test_every_command_resolves(cmd):
    parser = cli.build_parser()
    sub = next(a for a in parser._actions if a.dest == "cmd")
    func = sub.choices[cmd].get_default("func")
    module, name = func.__doc__.rsplit(".", 1)
    __import__(module)
    assert callable(getattr(sys.modules[module], name))


def test_run_and_app_sessions_share_the_brain_settings():
    cfg = Config(max_turns=0, max_seconds=33.0, max_tokens=321, frames_per_turn=2, stt_language="es")
    s = Session(cfg)
    s.mode = "dry-run"
    session_cfg = s._brain_config(guide=False)
    run_cfg = BrainConfig.for_mode(cfg, "dry-run", show_events=False)
    shared = (
        "dry_run",
        "max_turns",
        "max_seconds",
        "max_tokens",
        "frames_per_turn",
        "app_response_timeout_s",
        "coordinate_space",
        "language",
    )
    assert {k: getattr(session_cfg, k) for k in shared} == {k: getattr(run_cfg, k) for k in shared}
    assert run_cfg.language == "es" and run_cfg.max_tokens == 321
    assert BrainConfig.for_mode(cfg, "drive").max_turns == cfg.turns_for("drive")
    assert BrainConfig.for_mode(cfg, "drive").dry_run is False
    assert {f.name for f in dataclasses.fields(BrainConfig)} >= set(shared)


def test_usable_decider_falls_back_to_local(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg = Config(decider="openai:gpt-6-luna", key_envs={"openai": ["SKYDIVE_TEST_NO_SUCH_KEY"]})
    assert key_vendor(cfg.decider) == "openai"
    assert not vendor_has_key(cfg, cfg.decider)
    assert usable_decider(cfg) == "local"
    assert usable_decider(cfg, "local") == "local"
    monkeypatch.setenv("SKYDIVE_TEST_NO_SUCH_KEY", "x")
    assert usable_decider(cfg) == "openai:gpt-6-luna"
