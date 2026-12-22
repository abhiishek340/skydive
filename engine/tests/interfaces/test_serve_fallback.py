"""The app's fallback planners reach the brain it starts (T10.5)."""

from skydive.interfaces import cli
from skydive.interfaces.commands.args import config_from_args


def parse(argv):
    return cli.build_parser().parse_args(argv)


def test_serve_fallback_flags_become_the_fallback_chain(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    args = parse(["serve", "--fallback", "openai:gpt-6-luna", "--fallback", "anthropic:claude-haiku-5-5"])
    cfg = config_from_args(args)
    assert cfg.fallback == ["openai:gpt-6-luna", "anthropic:claude-haiku-5-5"]


def test_without_the_flag_the_config_files_list_stays(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    conf = tmp_path / "c.toml"
    conf.write_text('fallback = ["gemini:gemini-3.1-flash-lite"]\n')
    args = parse(["serve", "--config", str(conf)])
    assert config_from_args(args).fallback == ["gemini:gemini-3.1-flash-lite"]
