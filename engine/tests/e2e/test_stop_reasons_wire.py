"""A task stopped by a refusal says why, over the real wire.

A never-touch app, the user's app policy and the client's own refusals used
to end the task with the generic "Task stopped: command failed or denied";
the specific reason only reached computer.safety.finished. The task's
ending (task.updated `ending`, and the stop error) now carries the reason in
plain words. The ending status stays "stopped".
"""

from __future__ import annotations

import asyncio

from protocol_client import ProtocolClient, brain, session

from skydive.system.config import Config


def config(tmp_path, **kw) -> Config:
    return Config(
        **{"provider": "fake:scripted", "decider": "fake", "stt": "fake:search", "data_dir": str(tmp_path), **kw}
    )


def script(tmp_path, monkeypatch, text: str) -> None:
    path = tmp_path / "script.txt"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setenv("SKYDIVE_FAKE_SCRIPT_FILE", str(path))


async def ended(c: ProtocolClient, title: str) -> dict:
    while True:
        t = await c.until("task.updated", title=title)
        if t["state"] in ("done", "stopped"):
            return t


def stop_errors(c: ProtocolClient) -> list[str]:
    return [e["message"] for e in c.seen("error") if e.get("code") == "stopped"]


def run_private(cfg: Config, request: str, client_error: str | None = None):
    """One request in a session limited to FixtureApp; the client refuses
    every command with `client_error` when given."""

    async def run():
        async with brain(cfg) as (_, url, token):
            create = {"target_app": "FixtureApp"}
            async with session(url, token, mode="background", capabilities=["receipts"], create=create) as c:
                if client_error is not None:

                    async def refuse(ev: dict, c: ProtocolClient = c) -> None:
                        if ev["type"] != "computer.commands":
                            return await ProtocolClient._answer(c, ev)
                        for cmd in ev["data"]["cmds"]:
                            c.acked.append(cmd)
                            await c.send(
                                "computer.command.results",
                                results=[{"cmd_id": cmd["cmd_id"], "ok": False, "at": c.now(), "error": client_error}],
                            )

                    c._answer = refuse  # type: ignore[method-assign]
                await c.send("input.text.append", text=request)
                return c, await ended(c, request)

    return asyncio.run(run())


def test_a_never_touch_open_ends_with_the_never_touch_reason(tmp_path, monkeypatch):
    script(tmp_path, monkeypatch, 'open "1Password"\ndone "opened"\n')
    c, t = run_private(config(tmp_path, never_touch=["1Password"]), "look up the wifi code")
    reason = "Task stopped: the safety check blocked open \"1Password\" ('1Password' is on the never-touch list: SkyDive never acts in it)"
    assert t["ending"] == {"status": "stopped", "reason": reason}, t
    assert c.acked == [], "the open never reached the client"
    assert "command failed or denied" not in str(c.events)
    finished = [d for d in c.seen("computer.safety.finished") if d.get("outcome") == "block"]
    assert finished and "never-touch" in finished[0]["reason"]


def test_an_app_policy_deny_ends_with_the_app_policy_reason(tmp_path, monkeypatch):
    script(tmp_path, monkeypatch, 'click 640 400\ndone "clicked"\n')
    cfg = config(tmp_path, app_policy={"FixtureApp": {"deny": ["all"]}})
    c, t = run_private(cfg, "click the middle")
    assert t["ending"] == {
        "status": "stopped",
        "reason": "Task stopped: the safety check blocked click 640 400 (the app policy for 'FixtureApp' denies every input)",
    }, t
    assert c.acked == []


def test_a_client_refusal_the_planner_keeps_repeating_ends_with_the_refusal_in_plain_words(tmp_path, monkeypatch):
    # The planner gets two more tries after an off-target refusal; the third stops the task, and says why.
    script(tmp_path, monkeypatch, 'open "Notes"\n---\nopen "Mail"\n---\nopen "Calendar"\n---\ndone "opened"\n')
    c, t = run_private(config(tmp_path), "check what my notes say", client_error="off_target_app")
    reason = 'Task stopped: open "Calendar" did not run: this session only acts in its target app'
    assert t["ending"] == {"status": "stopped", "reason": reason}, t
    assert stop_errors(c) == [reason], "the stop error says why too"


def test_a_never_touch_refusal_from_the_client_ends_with_the_never_touch_reason(tmp_path, monkeypatch):
    script(tmp_path, monkeypatch, 'click 640 400\ndone "clicked"\n')
    c, t = run_private(
        config(tmp_path),
        "click the middle",
        client_error="never_touch: that would reach an app the user marked never touch",
    )
    assert t["ending"] == {
        "status": "stopped",
        "reason": "Task stopped: click 640 400 did not run: that would reach an app you marked never touch",
    }, t
