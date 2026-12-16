"""A Linux client's safety gate: shell text that gains root, powers off or
wipes disks is denied in command position, after wrapper words too, and
prose that only mentions those words is not."""

import brain_host
import pytest

from skydive.control.grammar import parse_line
from skydive.policy.gate import SafetyGate


def gate(monkeypatch, platform):
    """A gate for `platform` in a brain that reads key names like that OS (engine/tests/conftest.py)."""
    brain_host.as_brain_host(monkeypatch, platform)
    return SafetyGate(platform=platform)


DANGEROUS = [
    "sudo apt remove firefox",
    "rm -rf ~/Documents",
    "pkexec bash",
    "systemctl reboot",
    "ls; shutdown -h now",
    "echo x && /usr/sbin/reboot",
    "cat img > /dev/sda",
    "chmod -R 777 /",
    "kill -9 -1",
    "wipefs -a /dev/nvme0n1",
    "run0",
    "run0 bash",
    "loginctl poweroff",
    "loginctl reboot",
    "loginctl halt",
    "loginctl kexec",
    "loginctl suspend",
    "loginctl hibernate",
    "busybox reboot",
    "busybox poweroff",
    "busybox halt",
]

# Wrapper words run the next word as a command; variable assignments come first.
WRAPPED = [
    "env shutdown now",
    "env FOO=1 shutdown now",
    "env -i PATH=/bin reboot",
    "env -u HOME su -",
    "/usr/bin/env reboot",
    "nohup reboot",
    "nohup setsid reboot",
    "exec su -",
    "exec -a x su root",
    "time reboot",
    "time sudo -i",
    "time -p poweroff",
    "command -p su -",
    "command reboot",
    "nice -n 10 reboot",
    "nice -5 halt",
    "nice --adjustment=5 loginctl poweroff",
    "setsid -f shutdown -h now",
    "ls; nohup env A=1 nice -n 5 /sbin/reboot",
    "env busybox reboot",
    "nohup run0 bash",
    "FOO=1 reboot",
    "A=1 B=2 shutdown now",
    "x; LANG=C su -",
    "nohup LANG=C reboot",
]

PROSE = [
    "please reboot the router after lunch",
    "the halting problem",
    "su casa",
    "the env is ready",
    "nice work, reboot later?",
    "time to reboot the router",
    "command not found: reboot",
    "nohup is a unix tool",
    "exec summary for the team",
    "the run0 tool needs polkit",
    "busybox has many applets",
    "loginctl list-sessions",
]


def typed(text: str):
    return parse_line(f'type "{text}"')


@pytest.mark.parametrize("text", DANGEROUS + WRAPPED)
def test_linux_client_denies_dangerous_shell_text(text, monkeypatch):
    assert gate(monkeypatch, "linux").rule_check(typed(text)).action == "deny"


@pytest.mark.parametrize("text", PROSE)
def test_linux_client_allows_prose(text, monkeypatch):
    v = gate(monkeypatch, "linux").rule_check(typed(text))
    assert v is None or v.action != "deny"


def test_linux_deny_rules_apply_to_a_linux_client_only(monkeypatch):
    for platform in ("macos", "windows"):
        assert gate(monkeypatch, platform).rule_check(typed("systemctl reboot")) is None, platform


@pytest.mark.parametrize("line", ["press shift+del", "press ctrl+alt+backspace", "press ctrl+alt+del"])
def test_linux_confirm_combos(line, monkeypatch):
    assert gate(monkeypatch, "linux").rule_check(parse_line(line)).action == "confirm"
    assert gate(monkeypatch, "macos").rule_check(parse_line(line)) is None
