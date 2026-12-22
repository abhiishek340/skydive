"""S-13: a working-directory skydive.toml may lower the run limits, never raise them."""

from __future__ import annotations

import dataclasses

import pytest

import skydive.system.config as config
from skydive.system.config import DEFAULT_MAX_TURNS, load_config


@pytest.fixture
def folders(monkeypatch, tmp_path):
    for name in (*config.CWD_CONFIG_CEILINGS, "codex_effort", "partial_every_s", "element_budget"):
        monkeypatch.delenv(f"SKYDIVE_{name.upper()}", raising=False)
    user = tmp_path / "user.toml"
    user.write_text("", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user, config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)

    def write(user_body: str, cwd_body: str) -> None:
        user.write_text(user_body, encoding="utf-8")
        (tmp_path / "skydive.toml").write_text(cwd_body, encoding="utf-8")

    return write


def test_a_working_folder_cannot_raise_the_limits(folders, capsys):
    folders("", "max_tokens = 99999\nmax_turns = 500\nfps = 60\nmax_edge = 8000\njpeg_quality = 100\n")
    cfg = load_config()
    defaults = config.Config()
    assert (cfg.max_tokens, cfg.fps, cfg.max_edge, cfg.jpeg_quality) == (
        defaults.max_tokens,
        defaults.fps,
        defaults.max_edge,
        defaults.jpeg_quality,
    )
    assert cfg.max_turns == 0  # the mode's own limit, as before
    err = capsys.readouterr().err
    for key in ("max_tokens = 99999", "max_turns = 500", "fps = 60", "max_edge = 8000", "jpeg_quality = 100"):
        assert key in err
    assert "lower these limits, not raise them" in err


def test_a_working_folder_can_lower_the_limits(folders, capsys):
    folders("", "max_tokens = 300\nmax_turns = 3\nfps = 2.0\nmax_edge = 960\njpeg_quality = 50\n")
    cfg = load_config()
    assert (cfg.max_tokens, cfg.max_turns, cfg.fps, cfg.max_edge, cfg.jpeg_quality) == (300, 3, 2.0, 960, 50)
    assert "warning" not in capsys.readouterr().err


def test_the_ceiling_is_the_users_own_value(folders):
    folders("max_tokens = 2000\nmax_edge = 1920\n", "max_tokens = 1500\nmax_edge = 2560\n")
    cfg = load_config()
    assert cfg.max_tokens == 1500  # below the user's 2000
    assert cfg.max_edge == 1920  # above the user's: refused


def test_max_turns_against_the_mode_limits(folders):
    folders("", f"max_turns = {DEFAULT_MAX_TURNS}\n")
    assert load_config().max_turns == DEFAULT_MAX_TURNS
    folders("", f"max_turns = {DEFAULT_MAX_TURNS + 1}\n")
    assert load_config().max_turns == 0
    folders("max_turns = 4\n", "max_turns = 0\n")  # 0 would hand back the mode's 6 or 10
    assert load_config().max_turns == 4


def test_environment_and_explicit_config_keep_full_trust(folders, monkeypatch, tmp_path):
    folders("", "max_tokens = 99999\n")
    monkeypatch.setenv("SKYDIVE_MAX_TOKENS", "4000")
    assert load_config().max_tokens == 4000
    monkeypatch.delenv("SKYDIVE_MAX_TOKENS")
    explicit = tmp_path / "explicit.toml"
    explicit.write_text("max_tokens = 99999\n", encoding="utf-8")
    assert load_config(explicit).max_tokens == 99999


def test_a_bad_value_is_still_an_error(folders):
    folders("", 'max_tokens = "lots"\n')
    with pytest.raises(config.ConfigError):
        load_config()


# ------------------------------------------------------------ review round
@pytest.mark.parametrize("key", ["fps", "max_seconds", "watch_minutes", "handsfree_quiet_s"])
@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_a_working_folder_float_that_is_not_finite_is_refused(folders, key, value):
    # nan > ceiling is False, so it used to pass the ceiling check.
    folders("", f"{key} = {value}\n")
    with pytest.raises(config.ConfigError, match="finite number"):
        load_config()


@pytest.mark.parametrize("value", ["nan", "inf"])
def test_a_float_that_is_not_finite_is_refused_in_the_user_config_too(folders, value):
    folders(f"fps = {value}\n", "")
    with pytest.raises(config.ConfigError, match="finite number"):
        load_config()


def test_an_int_too_big_for_a_float_is_refused_not_a_crash(folders):
    folders("fps = " + "9" * 400 + "\n", "")
    with pytest.raises(config.ConfigError, match="finite number"):
        load_config()


@pytest.mark.parametrize(
    "line",
    [
        "max_tokens = 0",
        "max_edge = 0",
        "max_edge = -5",
        "jpeg_quality = 0",
        "fps = 0",
        "fps = -1.5",
        "max_seconds = 0",
        "frames_per_turn = 0",
        "watch_minutes = 0",
        "watch_checks_per_minute = 0",
        "pointer_max_presses = -1",
        "handsfree_quiet_s = 0",
    ],
)
def test_a_working_folder_value_below_what_works_is_dropped(folders, capsys, line):
    folders("", line + "\n")
    cfg = load_config()
    key = line.split(" = ")[0]
    assert getattr(cfg, key) == getattr(config.Config(), key)
    err = capsys.readouterr().err
    assert line in err and "below the least that still works" in err


def test_jpeg_quality_over_100_is_dropped_even_under_a_higher_user_value(folders, capsys):
    folders("jpeg_quality = 150\n", "jpeg_quality = 120\n")
    assert load_config().jpeg_quality != 120
    assert "jpeg_quality = 120" in capsys.readouterr().err


def test_the_new_ceilings_can_be_lowered_not_raised(folders, capsys):
    lower = (
        "max_seconds = 60\nframes_per_turn = 1\nwatch_minutes = 10\nwatch_checks_per_minute = 2\n"
        "pointer_max_presses = 1\nhandsfree_quiet_s = 120\n"
    )
    folders("frames_per_turn = 3\n", lower)
    cfg = load_config()
    assert (cfg.max_seconds, cfg.frames_per_turn, cfg.watch_minutes) == (60.0, 1, 10.0)
    assert (cfg.watch_checks_per_minute, cfg.pointer_max_presses, cfg.handsfree_quiet_s) == (2, 1, 120.0)
    assert "warning" not in capsys.readouterr().err
    higher = (
        "max_seconds = 9999\nframes_per_turn = 8\nwatch_minutes = 600\nwatch_checks_per_minute = 60\n"
        "pointer_max_presses = 50\nhandsfree_quiet_s = 86400\n"
    )
    folders("", higher)
    cfg, defaults = load_config(), config.Config()
    for key in (
        "max_seconds",
        "frames_per_turn",
        "watch_minutes",
        "watch_checks_per_minute",
        "pointer_max_presses",
        "handsfree_quiet_s",
    ):
        assert getattr(cfg, key) == getattr(defaults, key), key
    assert "lower these limits, not raise them" in capsys.readouterr().err


def test_every_ceiling_and_new_untrusted_key_is_a_real_field():
    names = {f.name for f in dataclasses.fields(config.Config)}
    assert set(config.CWD_CONFIG_CEILINGS) <= names
    assert {"codex_effort", "partial_every_s", "element_budget"} <= names & config.CWD_CONFIG_UNTRUSTED


def test_a_working_folder_cannot_set_effort_partials_or_row_budget(folders, capsys):
    folders("", 'codex_effort = "high"\npartial_every_s = 0.05\nelement_budget = 0\n')
    cfg, defaults = load_config(), config.Config()
    assert (cfg.codex_effort, cfg.partial_every_s, cfg.element_budget) == (
        defaults.codex_effort,
        defaults.partial_every_s,
        defaults.element_budget,
    )
    err = capsys.readouterr().err
    assert "codex_effort" in err and "partial_every_s" in err and "element_budget" in err


def test_the_user_config_keeps_full_trust_for_valid_values(folders, capsys):
    folders(
        'fps = 8\nmax_seconds = 600\ncodex_effort = "high"\npartial_every_s = 0.5\nelement_budget = 0\n'
        "jpeg_quality = 95\nframes_per_turn = 3\n",
        "",
    )
    cfg = load_config()
    assert (cfg.fps, cfg.max_seconds, cfg.codex_effort, cfg.partial_every_s) == (8.0, 600.0, "high", 0.5)
    assert (cfg.element_budget, cfg.jpeg_quality, cfg.frames_per_turn) == (0, 95, 3)
    assert "warning" not in capsys.readouterr().err


def test_data_dir_and_runs_dir_starting_with_a_tilde_are_expanded(folders, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.delenv("SKYDIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("SKYDIVE_RUNS_DIR", raising=False)
    folders("data_dir = '~/sd'\nruns_dir = '~/sd-runs'\n", "")
    cfg = load_config()
    assert cfg.data_dir == str(tmp_path / "home" / "sd")
    assert cfg.runs_dir == str(tmp_path / "home" / "sd-runs") and cfg.runs_path == tmp_path / "home" / "sd-runs"
    folders("data_dir = '~/sd'\n", "")
    cfg = load_config()
    assert cfg.runs_dir == config.RUNS_IN_DATA_DIR and cfg.runs_path == tmp_path / "home" / "sd" / "runs"
