"""Blank directory settings must never silently select the working directory."""

import json

import pytest

from skydive.interfaces import cli
from skydive.interfaces.commands import run as run_cmd
from skydive.system.config import ConfigError, load_config


@pytest.mark.parametrize("name", ["data_dir", "runs_dir"])
@pytest.mark.parametrize("source", ["toml", "environment", "override"])
def test_blank_storage_directory_names_the_setting(tmp_path, monkeypatch, name, source):
    path = tmp_path / "config.toml"
    path.write_text(f'{name} = ""\n' if source == "toml" else "", encoding="utf-8")
    env = f"SKYDIVE_{name.upper()}"
    monkeypatch.delenv(env, raising=False)
    if source == "environment":
        monkeypatch.setenv(env, " \t")

    with pytest.raises(ConfigError, match=name):
        load_config(path, {name: ""} if source == "override" else None)


def test_an_empty_data_directory_cannot_write_notes_here(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cfg = tmp_path / "config.toml"
    cfg.write_text('data_dir = "saved"\n', encoding="utf-8")
    monkeypatch.setenv("SKYDIVE_DATA_DIR", "")

    assert cli.main(["notes", "--config", str(cfg), "--json", "add", "Mail", "Example"]) == 2
    result = json.loads(capsys.readouterr().out)
    assert not result["ok"] and "data_dir" in result["error"]
    assert not (tmp_path / "app-notes.json").exists()


def test_an_empty_runs_directory_stops_before_session_setup(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "config.toml"
    cfg.write_text("", encoding="utf-8")
    monkeypatch.setenv("SKYDIVE_RUNS_DIR", "")
    monkeypatch.setattr(run_cmd, "_run_async", lambda *_: pytest.fail("started a session"))

    assert cli.main(["run", "--config", str(cfg), "--text", "test", "--dry-run"]) == 2
    assert "runs_dir" in capsys.readouterr().err


def test_only_the_final_paths_matter_and_an_explicit_dot_is_valid(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('data_dir = ""\nruns_dir = ""\n', encoding="utf-8")
    monkeypatch.setenv("SKYDIVE_DATA_DIR", "my saved data")
    monkeypatch.setenv("SKYDIVE_RUNS_DIR", "")

    cfg = load_config(path, {"runs_dir": "."})
    assert (cfg.data_dir, cfg.runs_dir) == ("my saved data", ".")


# --------------------------------------------- run logs beside other pruned files
# The audit log's and the receipt pictures' retention prune their own folders:
# run logs kept there could be removed by a rule that is not theirs (and the
# other way round), so such a runs_dir is refused, as a blank one is.
def empty_config(tmp_path):
    path = tmp_path / "empty.toml"
    path.write_text("", encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "inside",
    ["audit", "audit/", "audit/sub", "runs/../audit", "receipt-pictures", "receipt-pictures/runs"],
)
@pytest.mark.parametrize("source", ["toml", "environment", "override"])
def test_a_runs_dir_in_the_audit_or_pictures_folder_is_refused(tmp_path, monkeypatch, inside, source):
    data = tmp_path / "data"
    runs = f"{data}/{inside}"
    path = tmp_path / "config.toml"
    path.write_text(
        f"data_dir = {json.dumps(str(data))}\n" + (f"runs_dir = {json.dumps(runs)}\n" if source == "toml" else "")
    )
    monkeypatch.delenv("SKYDIVE_DATA_DIR", raising=False)
    monkeypatch.delenv("SKYDIVE_RUNS_DIR", raising=False)
    if source == "environment":
        monkeypatch.setenv("SKYDIVE_RUNS_DIR", runs)

    with pytest.raises(ConfigError, match=r"runs_dir .*(audit|receipt-pictures).*--runs-dir, SKYDIVE_RUNS_DIR"):
        load_config(path, {"runs_dir": runs} if source == "override" else None)


def test_a_runs_dir_reached_through_a_link_into_the_audit_folder_is_refused(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "audit").mkdir(parents=True)
    link = tmp_path / "logs"
    try:
        link.symlink_to(data / "audit", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    monkeypatch.delenv("SKYDIVE_RUNS_DIR", raising=False)
    with pytest.raises(ConfigError, match="runs_dir"):
        load_config(empty_config(tmp_path), {"data_dir": str(data), "runs_dir": str(link)})


def test_a_runs_dir_given_with_a_tilde_is_checked_once_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("SKYDIVE_RUNS_DIR", raising=False)
    with pytest.raises(ConfigError, match="runs_dir"):
        load_config(empty_config(tmp_path), {"data_dir": "~/sd", "runs_dir": "~/sd/audit"})


@pytest.mark.parametrize(
    "runs", ["data/runs", "data", "data/audit-runs", "elsewhere/audit", "data/receipt-pictures-old"]
)
def test_other_runs_dirs_are_fine(tmp_path, monkeypatch, runs):
    monkeypatch.delenv("SKYDIVE_RUNS_DIR", raising=False)
    cfg = load_config(empty_config(tmp_path), {"data_dir": str(tmp_path / "data"), "runs_dir": str(tmp_path / runs)})
    assert cfg.runs_path == tmp_path / runs
