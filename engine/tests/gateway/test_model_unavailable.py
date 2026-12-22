"""A model that cannot be set up (a spec without its model, a provider setting
that does not hold) used to reach the user as "Invalid event or busy session"
(code bad_event). The error now says which model and why (code task), no
task is left running, and the session stays usable."""

import asyncio

import pytest
from protocol_client import brain, session

from skydive.system.config import Config


@pytest.mark.parametrize(
    ("provider", "env", "why"),
    [
        ("ollama:", None, "needs a model, e.g. ollama:<model>"),
        ("fake:scripted", "missing.txt", "SKYDIVE_FAKE_SCRIPT_FILE: cannot read"),
    ],
)
def test_a_model_that_cannot_be_set_up_says_which_and_why(tmp_path, monkeypatch, provider, env, why):
    if env:
        monkeypatch.setenv("SKYDIVE_FAKE_SCRIPT_FILE", str(tmp_path / env))

    async def run():
        cfg = Config(provider=provider, decider="fake", stt="fake:search", data_dir=str(tmp_path))
        async with brain(cfg) as (_, url, token):
            async with session(url, token) as c:
                await c.send("input.text.append", text="reply to the last email")
                err = await c.until("error")
                # Still usable: an instant command runs without the model.
                await c.send("input.text.append", text="scroll down")
                done = await c.until("task.updated", title="scroll down", state="done")
                return c, err, done

    c, err, done = asyncio.run(run())
    assert err["code"] == "task", err
    assert err["message"].startswith(f"Cannot use the model {provider}: "), err
    assert why in err["message"], err
    assert not any(t["title"] == "reply to the last email" for t in c.seen("task.updated"))
    assert done["ending"]["status"] == "done"
