"""S-13: a working-directory skydive.toml may lower the run limits, never raise them."""

from __future__ import annotations

import pytest

import skydive.system.config as config
from skydive.system.config import DEFAULT_MAX_TURNS, load_config


@pytest.fixture
def folders(monkeypatch, tmp_path):
    for name in ("MAX_TOKENS", "MAX_TURNS", "FPS", "MAX_EDGE", "JPEG_QUALITY"):
        monkeypatch.delenv(f"SKYDIVE_{name}", raising=False)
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
