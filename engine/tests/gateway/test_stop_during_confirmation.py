"""Esc twice while a confirmation shows: the task stops, the line never runs,
and the brain's next label is "Paused". The spec sends no confirm.closed
for this; the Mac client closes its prompt on any label but "Waiting for
you" (BuddyModel.set(state:), ClientTests.stopDuringAConfirmationClosesThePrompt).
A late Allow from the client changes nothing."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from brain_host import as_brain_host
from gateway_client import gateway

from skydive.models.providers.fake import FakeProvider
from skydive.system.config import Config


def test_esc_during_a_confirmation_stops_and_labels_paused(monkeypatch, tmp_path):
    as_brain_host(monkeypatch, "macos")
    cfg = Config(provider="fake", decider="fake", data_dir=str(tmp_path), max_seconds=10)

    async def run():
        script = 'press cmd+delete\ndone "ok"\n'
        with patch("skydive.gateway.session.get_provider", lambda *a, **k: FakeProvider(script=script)):
            async with gateway(cfg) as connect:
                c = await connect(mode="background")
                c.session.target_app = "App"
                await c.send("input.text.append", text="clear the draft")
                ask = await c.wait("confirm.request")
                await c.send("computer.input.nack", scope="escape", cmd_ids=[], released=[])
                await c.wait("computer.label.updated", label="Paused")
                await c.wait("task.updated", task_id=1, state="stopped")
                kinds = [(e["type"], e["data"].get("label")) for e in c.events]
                after = kinds[kinds.index(("confirm.request", None)) :]
                labels = [label for kind, label in after if kind == "computer.label.updated"]
                # Nothing says "Working" (or anything else) between the prompt and "Paused".
                assert labels[0] == "Paused", labels
                assert not c.of("confirm.closed")  # the spec sends none here
                # A late Allow for the closed prompt runs nothing.
                await c.send("confirm.reply", confirm_id=ask["confirm_id"], approved=True)
                await asyncio.sleep(0.2)
                assert not c.of("computer.commands")
                assert c.session.open_confirm is None and not c.session.pending

    asyncio.run(run())
