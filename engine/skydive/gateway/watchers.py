"""Watchers: "tell me when the export finishes" (M11, T11.4; upstream #141).

A watch is a yes/no question about the screen. While it runs, changed
frames (the client already sends only those) go to the decider with that
question, at most `watch_checks_per_minute` times a minute; the planner is
not called. When the decider says yes, the client hears it once and the
watch ends. A watch never acts: it only tells.

At most MAX_WATCHES per session. Each ends after `watch_minutes`, on
cancel, or when the session closes, and is refused when no safety model
can see the screen (a text-only checker cannot answer a question about
it). The client lists watches from `watch.updated` events and cancels one
with `watch.cancel`.
"""

from __future__ import annotations

import asyncio
import itertools
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from skydive.models.deciders import base as dq
from skydive.models.deciders import get_decider
from skydive.models.deciders.base import Decider
from skydive.policy.gate import decider_sees_screen
from skydive.policy.redaction import redact
from skydive.system.types import Frame

if TYPE_CHECKING:
    from skydive.gateway.session import Session

MAX_WATCHES = 3
YES = 0.8  # the decider's probability that counts as seen
_ASK = re.compile(
    r"^\s*(?:please\s+)?(?:tell me|let me know|notify me|ping me|alert me)\s+(?:when|once|as soon as|if)\s+(?P<c>.+?)[.!?]?\s*$"
    r"|^\s*(?:please\s+)?watch\s+(?:for|until)\s+(?P<w>.+?)[.!?]?\s*$",
    re.IGNORECASE,
)
_ids = itertools.count(1)


def watch_condition(text: str) -> str | None:
    """The condition a request asks to watch for ("tell me when the export
    finishes" -> "the export finishes"), or None when it is not a watch."""
    m = _ASK.match(text or "")
    if not m:
        return None
    condition = (m["c"] or m["w"] or "").strip()
    # "tell me when ... and then click Open": acting is not what a watch does.
    if not condition or re.search(r"\b(?:and then|then click|and click|and press)\b", condition, re.IGNORECASE):
        return None
    return condition[:200]


def question(condition: str) -> dq.Question:
    return dq.Question(
        name="watch",
        kind="predicate",
        instructions=(
            "Look at the latest screenshot. Does it clearly show that the condition in the text has happened? "
            "Answer no if it is not visible or not certain."
        ),
    )


@dataclass
class Watch:
    id: str
    condition: str
    started: float
    checks: int = 0
    state: str = "watching"  # watching | seen | expired | cancelled
    task: asyncio.Task | None = field(default=None, repr=False)

    def view(self) -> dict:
        return {"watch_id": self.id, "condition": self.condition, "state": self.state, "checks": self.checks}


class Watchers:
    def __init__(self, session: Session):
        self.s = session
        self.watches: dict[str, Watch] = {}

    def decider(self) -> Decider | None:
        try:
            d = get_decider(self.s.cfg.decider, self.s.cfg)
        except Exception:
            return None
        return d if decider_sees_screen(d) else None

    async def start(self, condition: str) -> dict:
        live = [w for w in self.watches.values() if w.state == "watching"]
        if len(live) >= MAX_WATCHES:
            raise ValueError(f"{MAX_WATCHES} watches are already running: cancel one first")
        decider = self.decider()
        if decider is None:
            raise ValueError("watching needs a safety model that can see the screen (Settings > Models)")
        w = Watch(f"w{next(_ids)}", condition, self.s.clock.now())
        self.watches[w.id] = w
        w.task = asyncio.create_task(self._run(w, decider))
        await self._publish(w)
        return w.view()

    async def cancel(self, watch_id: str, state: str = "cancelled") -> None:
        w = self.watches.get(watch_id)
        if w is None or w.state != "watching":
            return
        w.state = state
        if w.task is not None and w.task is not asyncio.current_task():
            w.task.cancel()
            await asyncio.gather(w.task, return_exceptions=True)
        await self._publish(w)

    async def close(self) -> None:
        """Cancel every watch, even when telling the client about one fails."""
        failure: Exception | None = None
        for watch_id in list(self.watches):
            try:
                await self.cancel(watch_id)
            except Exception as exc:
                failure = failure or exc
        if failure is not None:
            raise failure

    async def _publish(self, w: Watch) -> None:
        if "watchers" in getattr(self.s, "capabilities", ()):
            await self.s.emit("watch.updated", **w.view())

    async def _run(self, w: Watch, decider: Decider) -> None:
        cfg = self.s.cfg
        gap = 60.0 / max(1, int(getattr(cfg, "watch_checks_per_minute", 6)))
        until = w.started + 60.0 * float(getattr(cfg, "watch_minutes", 30))
        ring = self.s.ring
        last_seq = -1
        try:
            while w.state == "watching":
                now = self.s.clock.now()
                if now >= until:
                    w.state = "expired"
                    await self._publish(w)
                    return
                frame = ring.newest()
                if frame is not None and frame.seq != last_seq:
                    last_seq = frame.seq
                    w.checks += 1
                    if await self._seen(w, decider, frame):
                        w.state = "seen"
                        await self._publish(w)
                        await self.s.emit("say", text=f"It happened: {w.condition}")
                        return
                # Wait for the next change, at most until the next check is allowed.
                await asyncio.sleep(gap)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            w.state = "expired"
            self.s.last_error = redact(f"watch failed: {type(exc).__name__}")
            await self._publish(w)

    async def _seen(self, w: Watch, decider: Decider, frame: Frame) -> bool:
        try:
            answers = await asyncio.wait_for(
                decider.decide([question(w.condition)], text=f"Condition: {w.condition}", images=[frame]), 10.0
            )
        except Exception:
            return False
        p = next((a.probability for a in answers if a.name == "watch"), None)
        return isinstance(p, (int, float)) and not isinstance(p, bool) and p >= YES
