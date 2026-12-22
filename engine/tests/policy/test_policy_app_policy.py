"""T5.7: the user's per-app policy. It only tightens: ask or deny per
category or for every input; a looser setting is refused, and no config
layer can drop a rule another set."""

import asyncio
from types import SimpleNamespace

import pytest
from brain_host import as_brain_host

from skydive.control.grammar import parse_line
from skydive.gateway.wire import WireGate
from skydive.models.deciders.fake import FakeDecider
from skydive.policy.gate import SafetyGate
from skydive.system import config as config_mod
from skydive.system.config import ConfigError, load_config


@pytest.fixture(autouse=True)
def _macos_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


# ------------------------------------------------------------------ config
def write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_the_policy_parses_and_normalises(tmp_path):
    cfg = load_config(write(tmp_path / "c.toml", '[app_policy.Mail]\nask = ["Send", "delete"]\ndeny = ["pay"]\n'))
    assert cfg.app_policy == {"Mail": {"ask": ["delete", "send"], "deny": ["pay"]}}


@pytest.mark.parametrize(
    ("toml", "why"),
    [
        ('[app_policy.Mail]\nallow = ["send"]\n', "only tightens"),
        ('[app_policy.Mail]\nask = ["benign"]\n', "unknown categories"),
        ('[app_policy.Mail]\nask = ["sned"]\n', "unknown categories"),
        ('[app_policy.Mail]\nask = "send"\n', "list of categories"),
        ("app_policy = 3\n", "table of apps"),
    ],
)
def test_a_looser_or_unclear_setting_is_refused(tmp_path, toml, why):
    with pytest.raises(ConfigError, match=why):
        load_config(write(tmp_path / "c.toml", toml))


@pytest.mark.parametrize(
    "folder_toml",
    [
        "app_policy = {}\n",  # tries to empty the policy
        '[app_policy."Bank of Example"]\nask = ["send"]\n',  # tries to replace the app's rules
    ],
)
def test_a_working_folder_config_never_drops_a_rule(tmp_path, monkeypatch, folder_toml):
    user = write(tmp_path / "user.toml", '[app_policy."Bank of Example"]\ndeny = ["all"]\n')
    folder = tmp_path / "repo"
    folder.mkdir()
    write(folder / "skydive.toml", folder_toml)
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [user, config_mod.CWD_CONFIG])
    assert load_config().app_policy["Bank of Example"]["deny"] == ["all"]  # still there


def test_a_working_folder_config_can_add_a_rule(tmp_path, monkeypatch):
    folder = tmp_path / "repo"
    folder.mkdir()
    write(folder / "skydive.toml", '[app_policy.Mail]\nask = ["send"]\n')
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    assert load_config().app_policy["Mail"]["ask"] == ["send"]


def test_layers_accumulate_for_the_same_app_whatever_its_case():
    base = {"Mail": {"ask": ["send"], "deny": []}}
    config_mod.merge_app_policy(base, {"mail": {"ask": ["delete"], "deny": ["pay"]}})
    assert base == {"Mail": {"ask": ["delete", "send"], "deny": ["pay"]}}


# -------------------------------------------------------------------- gate
class AppGate(SafetyGate):
    def __init__(self, app, policy, **kw):
        super().__init__(FakeDecider({"risk": 0}), platform="macos", app_policy=policy, **kw)
        self._app = app

    def app(self):
        return self._app


def verdict(gate, line, **kw):
    cmd = parse_line(line, width=1000, height=800)
    return gate.ordered_verdict(cmd, asyncio.run(gate.assess(cmd, None, "Task: x", **kw)))


SEND = {"targets": [{"role": "AXButton", "title": "Send"}], "under": 'button "Send"'}


def test_ask_for_every_input_in_an_app():
    g = AppGate("Notes", {"Notes": {"ask": ["all"], "deny": []}})
    v = verdict(g, 'type "hello"')
    assert (v.action, v.stage) == ("confirm", "app_policy") and "every input" in v.reason
    assert verdict(g, 'say "hi"').action == "allow"  # not input


def test_deny_holds_over_an_earlier_ask():
    g = AppGate("Mail", {"Mail": {"ask": [], "deny": ["send"]}})
    v = verdict(g, "click 10 20", **SEND)  # the floor would ask; the policy denies
    assert (v.action, v.stage) == ("deny", "app_policy") and "denies send" in v.reason


def test_the_policy_holds_with_confirmations_off():
    g = AppGate("Notes", {"Notes": {"ask": ["all"], "deny": []}}, confirmations=False)
    assert verdict(g, 'type "hello"').action == "confirm"
    plain = AppGate("Notes", {}, confirmations=False)
    assert verdict(plain, "click 10 20", **SEND).action == "allow"  # other asks still yield to confirmations off


def test_app_names_match_without_case_or_the_app_suffix():
    g = AppGate("mail.app", {"Mail": {"ask": [], "deny": ["send"]}})
    assert verdict(g, "click 10 20", **SEND).action == "deny"


def test_other_apps_and_other_categories_are_untouched():
    policy = {"Mail": {"ask": [], "deny": ["send"]}}
    assert verdict(AppGate("Notes", policy), "click 10 20", **SEND).stage == "floor"
    assert verdict(AppGate("Mail", policy), "scroll 5 5 0 300").action == "allow"
    assert verdict(AppGate(None, policy), "click 10 20", **SEND).stage == "floor"  # no app known


def test_the_wire_gate_reads_the_policy_from_the_config():
    session = SimpleNamespace(
        cfg=SimpleNamespace(
            risk_threshold=0.6,
            risk_timeout_s=1,
            risk_check="mutating",
            risk_fast_path=True,
            app_policy={"FixtureApp": {"ask": [], "deny": ["all"]}},
        ),
        mode="background",
        held=set(),
        state={},
        target_app="FixtureApp",
        platform="macos",
    )
    g = WireGate(session, FakeDecider({"risk": 0}))
    v = asyncio.run(g.assess(parse_line("scroll 5 5 0 300"), None, "Task: x"))
    assert (v.action, v.stage) == ("deny", "app_policy")
