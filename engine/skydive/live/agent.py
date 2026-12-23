"""The always-on live session: one realtime model hears the user and watches
the screen; its function calls become SkyDive line commands.

    mic PCM ──────────────┐
    screen frames (≤fps) ─┼─> LiveBackend (Gemini Live / OpenAI Realtime / Qwen)
                          │         │ tool calls          │ transcripts, audio
                          │         v                     v
                          │   act / find / check / say / task   -> client bubble, speaker
                          │     │      │      │            └─ delegate -> planner loop
                          │     │      │      └─ Decider (Decisions API)
                          │     │      └─ Resolver: AX tree -> grounding model
                          │     └─ Session.live_act -> safety gate -> computer.commands
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageChops

from skydive.control import drawing as draw
from skydive.control.grammar import POINTER, VERB_ALIASES, Command, Rejected, parse_line
from skydive.live.base import LiveBackend, LiveEvent, Usage
from skydive.live.resolve import Found, Resolver
from skydive.models.costs import metering, report
from skydive.models.deciders.base import Question
from skydive.system.types import Frame, ToolSpec

if TYPE_CHECKING:
    from skydive.gateway.session import Session
    from skydive.models.deciders.base import Decider

LIVE_PROMPT = f"""You are SkyDive, a voice and screen assistant on the user's {"Windows PC" if sys.platform == "win32" else "Mac"}. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

Act with tools as soon as the request is clear, even mid-sentence; harmless steps need no permission. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines): run SkyDive command lines in order, one per item:
    click @"target"    double @"target"    move @"target"    scroll @"target" 0 5
    type "text"        press enter         press {"ctrl" if sys.platform == "win32" else "cmd"}+a       wait 300
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); SkyDive locates it. A ref from find (@t1) also works. Never write pixel coordinates.
  To fill a field: click @"the field", then type "text", then press enter if it should submit.
  To drag: move @"from", hold mouse, move @"to", release mouse, all in one act.
- find(target): check whether an element exists and where; returns a ref like t1.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- draw(lines): draw on the user's screen to show where, never acting, one line per item:
    circle @"target" 30    step 1 @"target" "Type here"    label @"target" "This one"    arrow 40 40 @"target"
    answer "a written answer with details"    clear
  @"target" becomes the target's centre. Drawings fade after a few seconds; Esc clears them.
- task(op, text): op "delegate" hands long or multi-app jobs to the planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word."""

# Lines one act or draw call takes. More are refused before any runs, never
# cut short silently: the model would take the dropped lines as done.
MAX_TOOL_LINES = 12

TOOLS = [
    ToolSpec(
        "act",
        'Run SkyDive command lines in order (click @"target", type "text", press KEY, scroll, wait). Use @"description" or a find ref instead of coordinates.',
        {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"One command per item, at most {MAX_TOOL_LINES}.",
                }
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "find",
        "Locate a visible UI element by description. Returns a ref (t1, t2...) for act, or found=false.",
        {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    ),
    ToolSpec(
        "check",
        "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    ),
    ToolSpec(
        "say",
        "Show a short message to the user on screen.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    ToolSpec(
        "draw",
        'Draw on the user\'s screen to show where (circle, arrow, step badge, label, answer card, clear). Never acts. Use @"description" for a place.',
        {
            "type": "object",
            "properties": {
                "lines": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"One draw line per item, at most {MAX_TOOL_LINES}.",
                }
            },
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "task",
        "Task list and delegation. op: delegate (planner runs a long job in the background), add, status, stop.",
        {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                "text": {"type": "string"},
            },
            "required": ["op"],
        },
    ),
]

_VERB = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?([A-Za-z_]+)\b")
REF = re.compile(r'(?:(?<=^)|(?<=[\s(,]))@(?:"([^"]+)"|\'([^\']+)\'|(t\d+)\b)')
# Lines whose @"target" / @tN become coordinates: pointer actions, and
# Guide's `point` (it shows a place, never acts), whose target is only the
# word right after it: `point "instruction"` is text and stays verbatim.
REF_VERBS = POINTER | {"point"}
RAW_TOLERANCE_PX = 16


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)
    speech_events: list[tuple[float, bool]] = field(default_factory=list)


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale)."""
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2][:4800])  # first 100 ms is plenty
    if not a:
        return False
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768 > threshold


def diff_box(
    prev: Image.Image | None, cur: Image.Image, threshold: int = 24
) -> tuple[float, tuple[int, int, int, int] | None]:
    """(changed fraction 0..1, bounding box in `cur` pixels) between frames."""
    if prev is None or prev.size != cur.size:
        return 1.0, (0, 0, cur.width, cur.height)
    w = 160
    h = max(1, round(cur.height * w / cur.width))
    a = prev.convert("L").resize((w, h))
    b = cur.convert("L").resize((w, h))
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > threshold else 0)
    box = d.getbbox()
    if box is None:
        return 0.0, None
    sx, sy = cur.width / w, cur.height / h
    full = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx) + 1, int(box[3] * sy) + 1)
    frac = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    return frac, full


# Outcome words that mean the line did not run. They also appear inside text
# the user asked to type, so only the outcome is inspected, never the command.
_ACT_FAIL = ("denied", "error", "skipped", "busy", "refused")


def _escaped(text: str, i: int) -> bool:
    """Whether the quote at text[i] is escaped: an odd run of backslashes
    before it. quote() writes a name ending in a backslash as two backslashes
    and then the closing quote, which is not escaped."""
    n = 0
    while i - n - 1 >= 0 and text[i - n - 1] == "\\":
        n += 1
    return n % 2 == 1


def _trailing_group(text: str) -> str | None:
    """The text inside the last balanced parenthesis group at the end of
    `text`, or None. Parentheses inside double-quoted text (element names,
    typed text; inner quotes are backslash-escaped) do not count."""
    if not text.endswith(")"):
        return None
    depth, quoted = 0, False
    for i in range(len(text) - 1, -1, -1):
        c = text[i]
        if c == '"' and not _escaped(text, i):
            quoted = not quoted
        elif quoted:
            continue
        elif c == ")":
            depth += 1
        elif c == "(":
            depth -= 1
            if depth == 0:
                return text[i + 1 : -1]
    return None


def act_failed(status: str) -> bool:
    """True when one `act` result says that line did not run.

    A result is either a bare outcome (`busy: ...`, `denied: ...`) or a command
    plus the outcome the brain appends (`type "busy" (ok)`,
    `click 1 2 (denied: risk 1.00 (not confirmed))`).
    """
    text = (status or "").strip()
    if not text or text == "no result":
        return True
    # Only the brain's own trailing group counts: a reason can quote an
    # element name such as button "Send (ok)", which must never read as ok.
    outcome = _trailing_group(text)
    if outcome is None or not outcome.startswith((*_ACT_FAIL, "ok", "pointer ")):
        # No outcome group the brain wrote (bare "busy: ...", or a status
        # that cannot be read): fail closed, so it never lets a batch go on.
        return not text.endswith("(ok)")
    if outcome.startswith("ok"):
        return False
    if outcome.startswith("pointer "):
        kind = outcome.split()[1].rstrip(",") if len(outcome.split()) > 1 else ""
        return kind not in {"done", "pressed"}
    return outcome.startswith(_ACT_FAIL)


def _too_many(n: int) -> str:
    return f"{n} lines, at most {MAX_TOOL_LINES} per call: none ran. Send them in calls of {MAX_TOOL_LINES} or fewer."


def _results(results: list[str]) -> dict[str, list[str]]:
    return {"results": results} if results else {}


def _mouse_hold(line: str, verb: str) -> bool:
    """`hold mouse` (verb "hold") or a release that lets the button go
    (`release mouse` or `release all`, verb "release")."""
    cmd = parse_line(line)
    if not isinstance(cmd, Command) or cmd.verb != verb:
        return False
    return cmd.args.get("key") == "mouse" or (verb == "release" and cmd.args.get("key") == "all")


def _sets_pointer(line: str) -> bool:
    """A line that leaves the pointer at a known point (InputState.advance):
    where a `hold mouse` right after it presses."""
    cmd = parse_line(line)
    if not isinstance(cmd, Command):
        return False
    return cmd.verb == "drag" or (cmd.verb in ("move", "click", "double", "scroll") and "x" in cmd.args)


class LiveAgent:
    def __init__(
        self,
        session: Session,
        backend: LiveBackend,
        resolver: Resolver,
        decider: Decider,
        *,
        crop_below: float = 0.3,
        keepalive_s: float = 60.0,
        idle_gap_s: float = 3.0,
        busy_hold_s: float = 4.0,
        speak: bool = False,
    ) -> None:
        self.s = session
        self.backend = backend
        self.resolver = resolver
        self.decider = decider
        self.crop_below = crop_below
        self.keepalive_s = keepalive_s
        # Frame pacing (LiveKit-style): the backend's max fps while the user
        # speaks or the agent acts, one frame per `idle_gap_s` otherwise.
        self.idle_gap_s = idle_gap_s
        self.busy_hold_s = busy_hold_s
        # Spoken replies are opt-in: the model's voice goes to the client only
        # when it asked for it (live.start speak: true); transcripts always do.
        self.speak = speak
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.trace: list[dict[str, Any]] = []
        self.metrics = LiveMetrics()
        self.refs: dict[str, Found] = {}
        self.tasks: set[asyncio.Task] = set()
        self._stops: set[asyncio.Task] = set()  # live_stop started by a dead pump
        self._tool_tasks: dict[str, asyncio.Task] = {}
        self._cancelled_calls: set[str] = set()
        # Calls answered so far, and replies sent for calls cancelled before they ran.
        self._replied: set[str] = set()
        self._late_replies: set[asyncio.Task] = set()
        self.loops: list[asyncio.Task] = []
        self.audio_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self.act_lock = asyncio.Lock()
        self.last_act_t: float | None = None
        self.agent_text = ""
        self.user_text = ""
        self.closed = False
        # The session's cost meter (models/costs.py) and the task Live is charged to.
        self.meter = getattr(session, "meter", None)
        self.cost_task = f"{getattr(session, 'id', 'live')}:live"

    # ---------------------------------------------------------------- lifecycle
    async def system_prompt(self) -> str:
        """LIVE_PROMPT, plus the user's MCP tools (P-29): the same servers and
        allow lists as the planner, called through act and its safety gate.
        None in Guide, which never acts.

        Only the tools already up are listed: Live starts inside the session's
        receive loop, so the servers start in the background (once per brain)
        and never hold up frames, acknowledgements or Esc."""
        tools = getattr(self.s, "tools", None)
        if tools is None or getattr(self.s, "mode", None) == "guide":
            return LIVE_PROMPT
        tools.start_soon()  # a server that fails is left out
        listing = tools.prompt(live=True)
        return LIVE_PROMPT + ("\n\n" + listing if listing else "")

    async def start(self) -> None:
        await self.backend.connect(await self.system_prompt(), TOOLS)
        self.metrics.started_t = self.s.clock.now()
        # The pumps (and the tool calls they start) inherit the cost context:
        # decider questions asked from Live are charged to its task (P-06).
        with metering(self.meter, self.cost_task):
            self.loops = [
                asyncio.create_task(self._events()),
                asyncio.create_task(self._frames()),
                asyncio.create_task(self._audio()),
            ]
        for task in self.loops:
            task.add_done_callback(self._pump_done)

    def _pump_done(self, task: asyncio.Task) -> None:
        """A pump that dies on an error must end Live, not leave it half-running
        (the session would stay "on" while nothing is heard or seen any more)."""
        if task.cancelled() or self.closed:
            return
        exc = task.exception()
        if exc is None:
            return
        self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
        if self.s.live is self:
            stop = asyncio.create_task(self.s.live_stop(disconnected=True))
            self._stops.add(stop)  # keep a reference until it is done
            stop.add_done_callback(self._stops.discard)

    async def close(self) -> None:
        self.closed = True
        self.cancel_tools()
        # A provider disconnect initiates shutdown from the event loop task itself.
        others = [t for t in self.loops if t is not asyncio.current_task()]
        for t in others:
            t.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        await self.backend.close()

    def cancel_tools(self) -> None:
        """Cancel every running tool call except the caller: `task(op="stop")` is
        itself a tool, and cancelling it would cut Session.stop short and leave the
        session busy with no reply to the model."""
        caller = asyncio.current_task()
        for t in list(self.tasks):
            if t is not caller:
                t.cancel()

    def feed_audio(self, pcm: bytes) -> None:
        """Client mic PCM16 24 kHz. Never blocks the receive loop."""
        try:
            self.audio_q.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    # ------------------------------------------------------------------- pumps
    async def _audio(self) -> None:
        while True:
            pcm = await self.audio_q.get()
            if pcm is None:
                return
            self.metrics.audio_s += len(pcm) / 2 / 24000
            if voiced(pcm):
                self.last_voice_t = self.s.clock.now()
            await self.backend.send_audio(pcm, 24000)

    def frame_gap(self) -> float:
        """Seconds between frames right now (see __init__)."""
        now = self.s.clock.now()
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self.tasks)
        fast = 1.0 / max(0.05, self.backend.max_fps)
        return fast if busy else max(fast, self.idle_gap_s)

    async def _frames(self) -> None:
        """Change-gated frames at <= the backend's fps (paced by activity);
        crops of small changes for backends that bill each image separately."""
        ring = self.s.ring
        last_seq, last_sent, prev = 0, -1e9, None
        while True:

            def newer(fr: Frame, after: int = last_seq) -> bool:
                return fr.seq > after

            f = await ring.wait_for(newer, timeout=5)
            if f is None:
                f = ring.newest()
                idle = getattr(self.backend, "idle_s", 0.0)
                if f is not None and prev is not None and idle > self.keepalive_s:
                    await self.backend.send_frame(f)  # keeps the 120 s idle timer away
                continue
            # Wait out the gap, but wake early when the user starts talking.
            while (wait := self.frame_gap() - (time.monotonic() - last_sent)) > 0:
                await asyncio.sleep(min(wait, 0.1))
            f = ring.newest()
            if f is None:  # the ring was cleared while we waited
                continue
            last_seq = f.seq
            # Decoding, comparing and cropping a frame take milliseconds of
            # CPU: off the event loop, which serves voice and tools (T4.6).
            try:
                img, box, send, note = await asyncio.to_thread(self._prepare, f, prev)
            except Exception:
                continue
            if box is None:
                self.metrics.frames_skipped += 1
                continue
            if send is not f:
                self.metrics.crops_sent += 1
            if await self.backend.send_frame(send, note):
                self.metrics.frames_sent += 1
                last_sent = time.monotonic()
                prev = img

    def _prepare(self, f: Frame, prev: Image.Image | None) -> tuple[Image.Image, tuple | None, Frame, str]:
        """Decode `f`, compare it with the last frame sent, and crop a small
        change for backends that bill each image: (image, changed box or
        None, frame to send, note). Runs in a worker thread."""
        with Image.open(BytesIO(f.jpeg)) as im:
            img = im.convert("RGB")
        frac, box = diff_box(prev, img)
        send, note = f, ""
        if box is not None and self.backend.prefers_crops and prev is not None and frac < self.crop_below:
            send, note = self._crop(f, img, box)
        return img, box, send, note

    def _crop(self, f: Frame, img: Image.Image, box: tuple[int, int, int, int]) -> tuple[Frame, str]:
        x0, y0, x1, y1 = box
        pad = 24
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
        buf = BytesIO()
        img.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=75)
        note = f"Screen update: only the region x={x0} y={y0} w={x1 - x0} h={y1 - y0} of the {img.width}x{img.height} screen changed; this image is that region."
        return Frame(
            buf.getvalue(), x1 - x0, y1 - y0, f.t, seq=f.seq, meta=dict(f.meta, crop=[x0, y0, x1 - x0, y1 - y0])
        ), note

    async def _events(self) -> None:
        async for ev in self.backend.events():
            try:
                await self._on_event(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
            if ev.kind == "closed":
                if self.s.live is self:
                    await self.s.live_stop(disconnected=True)
                return
        # The backend's stream ended without saying it closed (a dropped
        # socket some backends end quietly on): Live is over all the same,
        # never left "on" with nothing heard or seen.
        if self.s.live is self and not self.closed:
            self.metrics.errors.append("the model stopped streaming")
            await self.s.live_stop(disconnected=True)

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        if ev.kind == "tool_call":
            t = asyncio.create_task(self._tool(ev))
            self.tasks.add(t)
            if ev.call_id:
                self._tool_tasks[ev.call_id] = t

            def _done(task: asyncio.Task, cid: str = ev.call_id, event: LiveEvent = ev) -> None:
                self.tasks.discard(task)
                withdrawn = cid in self._cancelled_calls  # the model cancelled it: no reply expected
                if cid:
                    self._cancelled_calls.discard(cid)
                    if self._tool_tasks.get(cid) is task:
                        self._tool_tasks.pop(cid, None)
                if task.cancelled() and not withdrawn and cid not in self._replied and not self.closed:
                    # Cancelled before it could answer (a stop arrived first): the
                    # model is still waiting for this call's result.
                    late = asyncio.get_running_loop().create_task(
                        self._reply(event, {"ok": False, "error": "stopped by the user"}, record=False)
                    )
                    self._late_replies.add(late)
                    late.add_done_callback(self._late_replies.discard)
                self._replied.discard(cid)

            t.add_done_callback(_done)
        elif ev.kind == "tool_cancel":
            for cid in ev.args.get("ids") or ():
                cid_str = str(cid)
                task = self._tool_tasks.get(cid_str)
                if task is not None and not task.done():
                    self._cancelled_calls.add(cid_str)
                    task.cancel()
        elif ev.kind == "transcript_in":
            self.user_text = (self.user_text + ev.text) if not ev.final else ev.text
            self.trace.append({"t": round(s.clock.now(), 3), "user": self.user_text[-200:]})
            await s.emit("live.transcript", role="user", text=self.user_text[-400:], final=ev.final)
        elif ev.kind == "transcript_out":
            self.agent_text += ev.text
            await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=False)
        elif ev.kind == "audio_out":
            if self.speak:
                await s.emit_media(3, ev.audio)
        elif ev.kind == "activity":
            self.metrics.speech_events.append((s.clock.now(), ev.active))
            self.trace.append({"t": round(s.clock.now(), 3), "vad": "start" if ev.active else "end"})
            if ev.active:
                self.user_text = ""
            await s.emit("live.activity", who="user", active=ev.active)
        elif ev.kind == "interrupted":
            # Discard the partial reply before either turn_complete or the next reply arrives.
            self.agent_text = ""
            self.metrics.interrupts += 1
            await s.emit("live.activity", who="agent", active=False, interrupted=True)
        elif ev.kind == "turn_complete":
            if self.agent_text.strip():
                self.trace.append({"t": round(s.clock.now(), 3), "agent": self.agent_text[-200:]})
                await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=True)
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
            u = ev.usage
            report(self.backend.name, u.in_text + u.in_audio + u.in_image, u.out_text + u.out_audio, kind="live")
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent) -> None:
        t0 = self.s.clock.now()
        self.last_tool_t = t0
        handler = {
            "act": self.tool_act,
            "find": self.tool_find,
            "check": self.tool_check,
            "say": self.tool_say,
            "task": self.tool_task,
            "draw": self.tool_draw,
        }.get(ev.name)
        try:
            result = await handler(**ev.args) if handler else {"ok": False, "error": f"unknown tool {ev.name}"}
        except asyncio.CancelledError:
            if ev.call_id in self._cancelled_calls:
                self._cancelled_calls.discard(ev.call_id)
                raise
            result = {"ok": False, "error": "stopped by the user"}
            await self._reply(ev, result)
            raise
        except TypeError as exc:
            result = {"ok": False, "error": f"bad arguments: {exc}"[:200]}
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        done = self.s.clock.now()
        self.last_tool_t = done
        self.metrics.tool_calls.append(
            {"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))}
        )
        self.trace.append(
            {"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result}
        )
        await self._reply(ev, result)

    async def _reply(self, ev: LiveEvent, result: dict, record: bool = True) -> None:
        if record and ev.call_id:
            self._replied.add(ev.call_id)
        try:
            await self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as exc:
            self.metrics.errors.append(f"tool reply: {exc}"[:200])

    def _ref(self, found: Found) -> str:
        key = f"t{len(self.refs) + 1}"
        self.refs[key] = found
        return key

    async def tool_find(self, target: str = "") -> dict:
        f = await self.resolver.find(target, wait_s=0.6)
        if f is None:
            return {"ok": True, "found": False, "target": target}
        await self.s.emit(
            "ink.draw",
            shape="circle",
            params={"x": f.x - 14, "y": f.y - 14, "w": 28, "h": 28},
            color="#4285ff",
            ttl_ms=900,
        )
        return {"ok": True, "found": True, "ref": self._ref(f), "label": f.label, "via": f.via}

    async def _resolve_line(self, line: str) -> tuple[str | None, str | None]:
        """Replace @"target" / @tN with coordinates. Returns (line, error)."""
        m_verb = _VERB.match(line)
        verb = VERB_ALIASES.get(m_verb.group(1).lower(), m_verb.group(1).lower()) if m_verb else ""
        resolved = line
        if m_verb is not None and verb in REF_VERBS and REF.search(resolved):
            parts: list[str] = []
            pos = 0
            target_at = len(line) - len(line[m_verb.end() :].lstrip())
            for m in REF.finditer(resolved):
                if verb == "point" and m.start() != target_at:
                    continue
                parts.append(resolved[pos : m.start()])
                desc = m.group(1) or m.group(2)
                if desc:
                    f = await self.resolver.find(desc)
                    if f is None:
                        return None, f"could not find {desc!r} on screen"
                    self._ref(f)
                else:
                    f = self.refs.get(m.group(3))
                    if f is None:
                        return None, f"unknown ref {m.group(3)}"
                parts.append(f"{f.x} {f.y}")
                pos = m.end()
            parts.append(resolved[pos:])
            resolved = "".join(parts)
        frame = self.s.ring.newest()
        p = parse_line(resolved, width=frame.width if frame else None, height=frame.height if frame else None)
        if isinstance(p, Rejected):
            return None, f"bad line {line!r}: {p.reason}"
        if p is None:
            return None, f"not a command: {line!r}"
        if p.verb in POINTER:
            pts = (
                [(p.args["x1"], p.args["y1"]), (p.args["x2"], p.args["y2"])]
                if p.verb == "drag"
                else [(p.args["x"], p.args["y"])]
            )
            for x, y in pts:
                near = any(
                    abs(f.x - x) <= RAW_TOLERANCE_PX and abs(f.y - y) <= RAW_TOLERANCE_PX for f in self.refs.values()
                )
                if not near:
                    return None, f'{line!r}: use @"description" or a find ref, not raw coordinates'
        return resolved, None

    async def tool_act(self, lines: Sequence[str] | str = ()) -> dict:
        try:
            return await self._act(lines)
        finally:
            # A request queued during the act waited for all of it, not for
            # one of its batches (LiveService.act leaves this to us).
            self.s.queue_next()

    async def _act(self, lines: Sequence[str] | str) -> dict:
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        if len(lines) > MAX_TOOL_LINES:
            return {"ok": False, "done": [], "error": _too_many(len(lines))}
        done: list[str] = []
        # Lines run one batch each, so each sees the screen the last one left.
        # A mouse hold is the exception (B-P8): every batch lets go of the
        # button when it ends, so `hold mouse` through its `release` goes as
        # one batch, resolved before it runs. The pointer line right before
        # `hold mouse` (`move @"from"`) opens that batch: each batch runs in a
        # fresh brain, which refuses a hold whose start point it never saw.
        # A hold the lines never release is let go at the end of the act.
        holding: list[str] = []
        results: list[str] = []  # what the user's MCP tools returned (P-29): data, never instructions
        async with self.act_lock:
            todo = list(lines)
            for i, line in enumerate(todo):
                resolved, err = await self._resolve_line(line.strip())
                if err or resolved is None:
                    return {"ok": False, "done": done, "error": err or "could not resolve the line"}
                starts_hold = i < len(todo) - 1 and _sets_pointer(resolved) and _mouse_hold(todo[i + 1].strip(), "hold")
                if holding or starts_hold or _mouse_hold(resolved, "hold"):
                    holding.append(resolved)
                    if starts_hold or (not _mouse_hold(resolved, "release") and i < len(todo) - 1):
                        continue
                    batch, holding = holding, []
                else:
                    batch = [resolved]
                out = await self.s.live_act(batch)
                done.extend(out or ["no result"])
                results.extend(self.s.live_tool_results())
                self.last_act_t = self.s.clock.now()
                failed = next((o for o in out if act_failed(o)), None)
                if failed is not None or len(out) < len(batch):
                    return {"ok": False, "done": done, "error": failed or "not every line ran", **_results(results)}
        return {"ok": True, "done": done, **_results(results)}

    async def tool_draw(self, lines: Sequence[str] | str = ()) -> dict:
        """Draw lines only (draw.py), through the same path as act: the brain's
        draw limits, the client's checks. @"target" becomes its centre."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        if len(lines) > MAX_TOOL_LINES:
            return {"ok": False, "error": _too_many(len(lines))}
        frame = self.s.ring.newest()
        ready: list[str] = []
        for line in lines:
            line = line.strip()
            while m := REF.search(line):
                desc = m.group(1) or m.group(2)
                f = await self.resolver.find(desc) if desc else self.refs.get(m.group(3))
                if f is None:
                    return {"ok": False, "error": f"could not find {desc or m.group(3)!r} on screen"}
                if desc:
                    self._ref(f)
                line = line[: m.start()] + f"{f.x} {f.y}" + line[m.end() :]
            p = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
            if not isinstance(p, Command) or p.verb not in draw.ALL_DRAW_VERBS:
                reason = p.reason if isinstance(p, Rejected) else "not a draw line"
                return {"ok": False, "error": f"{line!r}: {reason}"}
            ready.append(p.raw)
        try:
            async with self.act_lock:
                out = await self.s.live_act(ready)
        finally:
            self.s.queue_next()
        return {"ok": not any("denied" in o or "error" in o or "not drawn" in o for o in out), "done": out}

    async def tool_check(self, question: str = "") -> dict:
        # Tool calls run side by side: a check sent with an act in the same
        # turn ("click Send", then "is it sent?") must see the screen after
        # that act, so it waits for the acts already running or queued.
        async with self.act_lock:
            acted = self.last_act_t
        if acted is not None:
            # look at a frame taken after the last action
            await self.s.ring.wait_for(lambda f: f.t > acted + 0.15, timeout=1.2)
        frame = self.s.ring.newest()
        if frame is None:
            return {"ok": False, "error": "no screen frame"}
        q = Question(name="check", kind="predicate", instructions=question or "Is the task done?")
        answers = await asyncio.wait_for(self.decider.decide([q], images=[frame]), 8)
        self.metrics.decisions += 1
        p = answers[0].probability if answers else None
        if p is None:
            # The offline checker cannot see the screen: never a yes or a no.
            return {"ok": False, "error": "no answer: the screen check was inconclusive"}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    async def tool_say(self, text: str = "") -> dict:
        await self.s.emit("say", text=text[:300])
        return {"ok": True}

    async def tool_task(self, op: str = "status", text: str = "") -> dict:
        s = self.s
        if op == "delegate":
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            try:
                # The live model wrote this text: never a user task for memory.
                t = await s.start(text, user=False)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            watcher = asyncio.create_task(self._watch_delegate(t["task_id"]))
            self.tasks.add(watcher)
            watcher.add_done_callback(self.tasks.discard)
            return {
                "ok": True,
                "task_id": t["task_id"],
                "state": t["state"],
                "note": "the planner is working; you will get a note when it ends",
            }
        if op == "add":
            task = s.tasks.add(text)
            await s.publish_tasks()
            return {"ok": True, "task_id": task.id}
        if op == "stop":
            await s.stop()
            return {"ok": True}
        return {"ok": True, "tasks": [s.describe(t) for t in s.tasks.list()][-8:]}

    async def _watch_delegate(self, task_id: int) -> None:
        job = self.s.job
        if job is not None:
            await asyncio.gather(job, return_exceptions=True)
        d = self.s.describe(self.s.tasks.get(task_id))
        note = (d.get("notes") or [""])[-1]
        await self.backend.send_text(f"[SkyDive note] Delegated task #{task_id} ended ({d['state']}): {note}"[:500])

    # ----------------------------------------------------------------- report
    def summary(self) -> dict[str, Any]:
        m = self.metrics
        mins = max(1e-6, (self.s.clock.now() - m.started_t) / 60)
        return {
            "provider": self.backend.name,
            "frames_sent": m.frames_sent,
            "frames_per_min": round(m.frames_sent / mins, 1),
            "crops_sent": m.crops_sent,
            "audio_s": round(m.audio_s, 1),
            "tool_calls": len(m.tool_calls),
            "usage": json.loads(json.dumps(m.usage.__dict__)),
            "cost_usd": round(m.usage.cost(self.backend.model), 5),
            "resolver": dict(self.resolver.stats),
            "decisions": m.decisions,
            "interrupts": m.interrupts,
            "errors": m.errors[-5:],
        }
