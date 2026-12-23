"""Live mode for one session: starting and stopping its agent, and its `act`
tool, which takes the session's one acting turn like any task."""

from __future__ import annotations

import sys
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from skydive.gateway.wire import DryRunOnly, check_picture, scripted
from skydive.models.deciders import get_decider
from skydive.policy.redaction import redact
from skydive.system.config import split_spec
from skydive.voice.stt import voice_stays_local

if TYPE_CHECKING:
    from skydive.gateway.session import Session

AUDIO_RATE = 24000


class LiveStartError(ValueError):
    """Live mode did not start, and the client already got a live.state saying why."""


def disconnect_reason(agent: Any) -> str:
    """What the client shows when the Live model went away: the backend's
    last error, scrubbed, when it reported one."""
    errors = getattr(getattr(agent, "metrics", None), "errors", None) or []
    last = " ".join(redact(str(errors[-1])).split())[:120] if errors else ""
    return f"Live mode ended: {last}" if last else "Live mode ended"


class LiveService:
    def __init__(self, session: Session):
        self.s = session
        self.agent: Any = None  # the running LiveAgent, if any
        self.tool_results: list[str] = []  # what the user's MCP tools returned in the last act (P-29)

    async def start(self, provider: object = None, speak: bool = False) -> None:
        s = self.s
        if self.agent is not None or s.guard_tripped():
            return
        if provider is not None and not isinstance(provider, str):
            raise ValueError("invalid live provider")
        spec = provider or s.cfg.live_provider
        if voice_stays_local(s.cfg) and split_spec(spec)[0] != "fake":
            # Live streams the microphone to its model; "voice stays on this
            # Mac" (stt = whisper-local) rules that out, so refuse in code.
            await s.emit(
                "live.state",
                on=False,
                provider=spec,
                error="Live mode streams your voice: turn off Voice stays on this Mac to use it",
            )
            raise ValueError("live mode is off while voice stays on this Mac")
        agent = await self._make(spec, speak)
        self.agent = agent
        s.voice.reset()
        if s.voice.busy() and s.voice.transcription is not None:
            # A push to talk still being transcribed would start a task beside Live.
            s.voice.transcription.cancel()
        backend = agent.backend
        await s.emit("live.state", on=True, provider=backend.name, fps=backend.max_fps, audio_rate=AUDIO_RATE)
        await s.label("Listening")

    async def _make(self, spec: str, speak: bool) -> Any:
        """A started LiveAgent for `spec`, or LiveStartError after telling the client why."""
        from skydive.live import LiveAgent, ProviderGrounder, Resolver, make_backend

        s, cfg = self.s, self.s.cfg
        backend = None
        try:
            backend = make_backend(spec, cfg, silence_ms=cfg.live_silence_ms)
            if s.meter is not None:
                # Like a new task: refused past today's cap, or with the cap set
                # and this model's price unknown (models/costs.py).
                s.meter.check_budget(backend.name)
            grounder = None
            if cfg.grounder:
                try:
                    grounder = ProviderGrounder(cfg.grounder, cfg)
                except Exception:
                    grounder = None
            ax = s.ax_query if "ax.query" in s.capabilities else None
            decider = get_decider(cfg.decider, cfg)
            elements = s.elements if s.target_app and not s.local else None
            resolver = Resolver(
                ax, grounder, s.ring.newest, chooser=decider, elements=elements, fresh=lambda: check_picture(s)
            )
            agent = LiveAgent(s, backend, resolver, decider, speak=speak)
            await agent.start()
            return agent
        except Exception as exc:
            # Say why (no key, a dead proxy) instead of a bare "cannot start".
            # redact() scrubs URL credentials and the proxy passwords in use.
            reason = " ".join(redact(f"{type(exc).__name__}: {exc}").split())[:300]
            print(f"Live startup failed: {reason}", file=sys.stderr, flush=True)
            if backend is not None:
                with suppress(Exception):  # keep the original startup error
                    await backend.close()
            name = backend.name if backend is not None else spec
            await s.emit("live.state", on=False, provider=redact(name), error=reason)
            raise LiveStartError(reason) from None

    async def stop(self, notify: bool = True, *, disconnected: bool = False) -> None:
        agent, self.agent = self.agent, None
        if agent is None:
            return
        try:
            await agent.close()
        finally:
            # A replacement may have started while the old backend was closing.
            if notify and self.agent is None:
                detail = {"error": disconnect_reason(agent)} if disconnected else {}
                await self.s.emit("live.state", on=False, provider=agent.backend.name, **detail)

    def take_tool_results(self) -> list[str]:
        """What the user's MCP tools returned in the last act, once."""
        out, self.tool_results = self.tool_results, []
        return out

    async def act(self, lines: list[str]) -> list[str]:
        """Live tool `act`: the same path as MCP act (safety gate, modes).

        Takes the one acting turn before the first await. Otherwise a typed
        task, an instant command, or `task` delegate can start while this
        click is in flight: both share `cmd_id`, the first acknowledgement is
        dropped, and the model retries an action that already ran.
        """
        s = self.s
        self.tool_results = []
        if s.turn_busy():
            return ["busy: a delegated task is running (task stop to cancel it)"]
        s.acting = True
        try:
            s.validate_mode(s.mode)
            if self.agent is not None and scripted(self.agent.backend.name) and not s.scripted_ok(s.mode):
                return ["denied: " + DryRunOnly.MESSAGE]
            await s.fresh()
            try:
                brain = s.brain()
                out = await brain.raw(lines)
                self.tool_results = list(brain.tool_results)  # P-29: handed to the Live model
                return out
            finally:
                await s.label("Listening")
        finally:
            s.acting = False
            agent = self.agent
            if agent is None or not agent.act_lock.locked():
                # A request made during the act waited for this turn. A Live
                # tool runs its lines a batch at a time under act_lock and
                # starts the queue once its last batch is done.
                s.queue_next()
