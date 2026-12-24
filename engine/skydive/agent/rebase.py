"""The brain's Rebase role: a delayed pixel line goes out with the newest frame.

A click planned on one frame can wait for its confirmation, or be refused
by the client as `stale_target` because something else on the page moved
(perception/rebase.py). When the box around its point looks the same in the
newest frame, on the same layout, and the gate judges it the same there, the
line goes out once more with the newest frame. When the screen changed
there, it does not go out, and the planner is told where it changed.
"""

from __future__ import annotations

from dataclasses import dataclass

from skydive.agent.state import BrainState
from skydive.control.grammar import Command
from skydive.perception import rebase
from skydive.policy.gate import Verdict
from skydive.system.types import Frame

NOUNS = {"click": "click", "double": "double-click", "drag": "drag", "scroll": "scroll", "move": "move"}


@dataclass
class Rebased:
    """What `_rebase` decided: `frame` and `verdict` to send the line with
    (`outcome` "send"), or why it does not go out: "changed" (the screen
    changed around its point), "denied" (judged again and refused or
    declined) or "stopped" (a stop or takeover while it was judged)."""

    outcome: str
    frame: Frame
    verdict: Verdict


class Rebase(BrainState):
    """Only a brain whose client refuses lines on old frames rebases
    (`rebases_pixel_lines`, the session brain): a local run's executor aims
    every line itself."""

    def _rebase_due(self, cmd: Command, frame: Frame) -> bool:
        """Before a pixel line goes out: its frame is old enough for the
        client to refuse it, and a later frame changed near its point (or
        the ring no longer shows every later frame)."""
        points = rebase.line_points(cmd)
        if not self.rebases_pixel_lines or not points:
            return False
        newest = self.ring.newest()
        if newest is None or newest.seq <= frame.seq or self.clock.now() - frame.t <= rebase.REBASE_AFTER_S:
            return False
        later = [f for f in self.ring.latest(1 << 16) if f.seq > frame.seq]
        if len(later) < newest.seq - frame.seq:
            return True  # some later frames are gone from the ring: cannot tell
        return any(rebase.changed_near(f, points) for f in later)

    def _replan(self, cmd: Command) -> dict:
        """`gate.assess` keywords for a pixel line judged again before it is
        sent: what it lands on, as `_plan` says, without advancing the
        planned input (that already happened when it was planned). The keys
        held are the ones down by now: the gate adds its own and the client's."""
        a = cmd.args
        targets: list[dict | None] = []
        if cmd.verb in ("click", "double"):
            targets.append(self._hit(a["x"], a["y"]))
            if a.get("screen_text"):
                targets.append({"role": "text", "title": a["screen_text"], "source": "text"})
        elif cmd.verb == "drag":
            targets.append(self._hit(a["x2"], a["y2"]))
        plan: dict = {"targets": [t for t in targets if t]}
        if (check := self._recipient_check(cmd)) is not None:
            plan["recipient"] = check
        if unsure := self._unsure_about(cmd):
            plan["unsure"] = unsure
        return plan

    async def _rebase(
        self, cmd: Command, frame: Frame, verdict: Verdict, planned: tuple[str, tuple[str, ...]] | None
    ) -> Rebased:
        """Once per line. `planned`: the action and categories the gate gave
        the line on `frame` before anyone was asked. The newest frame must
        have the same layout, the same pixels around every point the line
        acts at, and the same password fields there. The gate then judges
        the line again on it: the same judgement keeps the user's answer (or
        the allow); another one is decided again, and asks again."""
        newest = self.ring.newest()
        points = rebase.line_points(cmd)
        if newest is None or newest.seq <= frame.seq:
            return Rebased("changed", frame, verdict)
        # A scroll moves an area, not one control: a page that keeps changing
        # under it (seen live on Wikipedia) is no reason to drop it. The
        # layout must still match, and it is judged again below.
        looks_same = (
            rebase.same_layout(frame, newest)
            if cmd.verb == "scroll"
            else rebase.region_unchanged(frame, newest, points)
        )
        same = looks_same and all(
            self._in_secure_field(frame, x, y) == self._in_secure_field(newest, x, y) for x, y in points
        )
        self._log("rebase", line=cmd.raw, from_seq=frame.seq, to_seq=newest.seq, unchanged=same)
        if not same:
            return Rebased("changed", newest, verdict)
        context = f"Task: {self.task}\nRecent: {'; '.join(self.confirmed[-4:])}"
        again = await self.gate.assess(cmd, newest, context, **self._replan(cmd))
        if self._stopping():
            return Rebased("stopped", newest, verdict)
        if planned is not None and (again.action, tuple(again.categories)) == planned:
            return Rebased("send", newest, verdict)
        self.print(f"  {cmd.raw}: judged differently on the newer screen, checking it again")
        self._log("rebase_recheck", line=cmd.raw, before=planned[0] if planned else None, after=again.action)
        await self._rechecking(cmd, newest)
        verdict = await self.gate.finalize(cmd, again)
        if verdict.action == "deny":
            return Rebased("denied", newest, verdict)
        if self._stopping():
            return Rebased("stopped", newest, verdict)
        return Rebased("send", newest, verdict)

    async def _rechecking(self, cmd: Command, frame: Frame) -> None:
        """The line is about to be judged again on `frame` (a session brain
        tells its client, which shows the check)."""

    @staticmethod
    def _changed_feedback(cmd: Command) -> str:
        """What the planner hears when a pixel line did not go out because
        the screen changed around its point."""
        x, y = rebase.line_points(cmd)[0]
        noun = NOUNS.get(cmd.verb, "action")
        return f"{cmd.as_written} did not run: the screen changed around ({x},{y}) before the {noun}; look again."
