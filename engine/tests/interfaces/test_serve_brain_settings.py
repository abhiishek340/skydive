"""The app's brain settings reach the brain it starts (P-16, P-12)."""

import pytest

from skydive.interfaces import cli
from skydive.interfaces.commands.args import config_from_args
from skydive.system.config import ConfigError


def parse(argv):
    return cli.build_parser().parse_args(argv)


@pytest.fixture(autouse=True)
def _no_user_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("skydive.system.config.CONFIG_PATHS", [])
    for name in ("ACT_MIN_CONFIDENCE", "CONTEXT_TOKENS", "COMPACT_AT", "NEVER_TOUCH", "RECEIPT_PICTURES"):
        monkeypatch.delenv(f"SKYDIVE_{name}", raising=False)


def test_serve_flags_set_the_values():
    args = parse(["serve", "--act-min-confidence", "0.75", "--context-tokens", "128000", "--compact-at", "0.5"])
    cfg = config_from_args(args)
    assert (cfg.act_min_confidence, cfg.context_tokens, cfg.compact_at) == (0.75, 128000, 0.5)


def test_without_the_flags_the_config_file_values_stay(tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text("act_min_confidence = 0.9\ncontext_tokens = 32000\ncompact_at = 0.8\n")
    cfg = config_from_args(parse(["serve", "--config", str(conf)]))
    assert (cfg.act_min_confidence, cfg.context_tokens, cfg.compact_at) == (0.9, 32000, 0.8)


def test_a_flag_wins_over_the_config_file(tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text("act_min_confidence = 0.9\n")
    cfg = config_from_args(parse(["serve", "--config", str(conf), "--act-min-confidence", "0"]))
    assert cfg.act_min_confidence == 0.0


def test_the_limits_at_the_edges_are_accepted():
    cfg = config_from_args(parse(["serve", "--act-min-confidence", "1", "--compact-at", "1", "--context-tokens", "0"]))
    assert (cfg.act_min_confidence, cfg.compact_at, cfg.context_tokens) == (1.0, 1.0, 0)


@pytest.mark.parametrize(
    "argv",
    [
        ["--act-min-confidence", "1.5"],
        ["--act-min-confidence", "-0.1"],
        ["--act-min-confidence", "nan"],
        ["--compact-at", "0"],
        ["--compact-at", "1.01"],
        ["--compact-at", "inf"],
        ["--context-tokens", "-1"],
    ],
)
def test_out_of_range_values_are_refused(argv):
    with pytest.raises(ConfigError):
        config_from_args(parse(["serve", *argv]))


def test_a_refused_value_ends_serve_with_an_error(capsys):
    assert cli.main(["serve", "--compact-at", "0", "--port", "1"]) == 2
    assert "compact_at" in capsys.readouterr().err


def test_never_touch_flags_add_to_the_config_files_list(tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text('never_touch = ["1Password"]\n')
    args = parse(
        ["serve", "--config", str(conf), "--never-touch", "Banking", "--never-touch", "1Password", "--never-touch", " "]
    )
    assert config_from_args(args).never_touch == ["1Password", "Banking"]


def test_never_touch_takes_a_value_that_looks_like_a_flag():
    # The app passes --never-touch=VALUE, so a name can never become another flag.
    args = parse(["serve", "--never-touch=--allow-remote"])
    assert args.never_touch == ["--allow-remote"] and args.allow_remote is False


def test_without_never_touch_flags_the_list_is_the_config_files(tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text('never_touch = ["com.example.bank"]\n')
    assert config_from_args(parse(["serve", "--config", str(conf)])).never_touch == ["com.example.bank"]


def test_a_working_folder_config_still_only_adds_never_touch_apps(tmp_path, monkeypatch):
    from skydive.system import config as config_module

    user = tmp_path / "user.toml"
    user.write_text('never_touch = ["1Password"]\n')
    (tmp_path / "skydive.toml").write_text("never_touch = []\nact_min_confidence = 0\n")
    monkeypatch.setattr(config_module, "CONFIG_PATHS", [user, config_module.CWD_CONFIG])
    cfg = config_from_args(parse(["serve", "--never-touch", "Banking"]))
    assert cfg.never_touch == ["1Password", "Banking"]
    assert cfg.act_min_confidence == 0.6


# ---------------------------------------------------- receipt pictures (P-25)
# Settings > Privacy "Keep before and after pictures with receipts": the app
# passes --receipt-pictures=on or =off to the brain it starts, so its switch
# decides, whatever the config file or the environment says.


@pytest.mark.parametrize(("flag", "on"), [("on", True), ("off", False)])
def test_the_receipt_pictures_flag_sets_the_value(flag, on):
    assert config_from_args(parse(["serve", f"--receipt-pictures={flag}"])).receipt_pictures is on


def test_the_apps_switch_wins_over_the_config_file_and_the_environment(tmp_path, monkeypatch):
    conf = tmp_path / "c.toml"
    conf.write_text("receipt_pictures = true\n")
    assert config_from_args(parse(["serve", "--config", str(conf)])).receipt_pictures is True
    assert config_from_args(parse(["serve", "--config", str(conf), "--receipt-pictures=off"])).receipt_pictures is False
    monkeypatch.setenv("SKYDIVE_RECEIPT_PICTURES", "1")
    assert config_from_args(parse(["serve", "--receipt-pictures=off"])).receipt_pictures is False
    monkeypatch.setenv("SKYDIVE_RECEIPT_PICTURES", "0")
    assert config_from_args(parse(["serve", "--receipt-pictures=on"])).receipt_pictures is True


def test_without_the_flag_pictures_stay_off_by_default():
    assert config_from_args(parse(["serve"])).receipt_pictures is False


@pytest.mark.parametrize("value", ["yes", "1", "true", ""])
def test_the_receipt_pictures_flag_takes_only_on_or_off(value, capsys):
    with pytest.raises(SystemExit):
        parse(["serve", f"--receipt-pictures={value}"])


def test_the_brain_log_says_when_receipt_pictures_are_on():
    from skydive.interfaces.commands.serve import serve_notes

    def notes(flag):
        cfg = config_from_args(
            parse(["serve", "--provider", "fake:demo", "--decider", "local", f"--receipt-pictures={flag}"])
        )
        return [n for n in serve_notes(cfg) if "receipt pictures" in n]

    assert notes("off") == []
    [note] = notes("on")
    assert "this machine" in note and "Private" in note
