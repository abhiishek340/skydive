"""skydive run: one task from --text or the microphone, in dry-run or
live, on the same brain, gate and task store the app sessions use."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from pathlib import Path
from typing import TYPE_CHECKING

from skydive import __version__
from skydive.interfaces.commands.args import config_from_args
from skydive.policy.redaction import redact
from skydive.system.config import AUDIT_FOLDER, Config, split_spec
from skydive.system.keys import KEY_ENV_FOR, usable_decider

if TYPE_CHECKING:
    from skydive.agent import Brain, Printer
    from skydive.models.deciders.base import Decider


def cmd_run(args: argparse.Namespace) -> int:
    cfg = config_from_args(args)
    if args.voice or args.voice_file:
        from skydive.voice import local_speech

        if local_speech.is_local(cfg.stt) and (why := local_speech.problem(cfg.stt)):
            print(f"error: {why}", file=sys.stderr)
            return 2
    if args.live:
        if split_spec(cfg.provider)[0] == "fake":
            print(
                f"refusing --live: {cfg.provider} is a scripted model that does not look at the screen, "
                "so it runs in dry-run only. Pick a real model for --live."
            )
            return 2
        if args.no_tap:
            # S-07: Esc-Esc and "your input pauses the agent" come from the
            # input monitor, on every OS.
            print("Live input requires the Esc and user-input hooks (Esc twice stops it). Remove --no-tap.")
            return 2
        if cfg.risk_check == "off":
            # S-07: in the terminal nobody sees an overlay; the risk check stays on.
            print('note: risk_check = "off" does not apply to skydive run --live; actions are checked ("mutating")')
            cfg.risk_check = "mutating"
    # Before the live confirmation and before capture starts.
    if not (args.voice or args.voice_file or (args.text or "").strip()):
        print("nothing to do: pass --text or --voice/--voice-file")
        return 2
    if args.live:
        cfg.dry_run = False
        if not args.yes_live:
            print("LIVE mode moves your mouse and types on this computer. Esc twice stops it.")
            try:
                answer = input("Type 'live' to continue: ")
            except EOFError:
                print("aborted: no terminal to type the confirmation in; use --yes-live to skip it")
                return 2
            if answer.strip() != "live":
                print("aborted")
                return 2
    try:
        return asyncio.run(_run_async(args, cfg))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


async def _run_async(args: argparse.Namespace, cfg: Config) -> int:
    try:
        return await _run_task(args, cfg)
    finally:
        from skydive.system.telemetry import prune_run_logs

        # The run is written: run log retention (this run's log is recent, so it stays).
        prune_run_logs(cfg)


async def _run_task(args: argparse.Namespace, cfg: Config) -> int:
    from skydive.agent import Brain, BrainConfig, Printer, timing_table
    from skydive.agent.external_tools import ExternalTools
    from skydive.agent.receipt import receipt_text
    from skydive.control.backend import make_input_backend
    from skydive.control.executor import Executor
    from skydive.models.costs import BudgetExceeded, CostMeter
    from skydive.models.costs import describe as describe_cost
    from skydive.models.deciders import get_decider, unknown_decider
    from skydive.models.providers import get_provider
    from skydive.models.providers._http import aclose_all
    from skydive.models.providers.router import get_planner
    from skydive.perception.backends import make_backend
    from skydive.perception.capturer import Capturer
    from skydive.perception.change_gate import ChangeGate
    from skydive.perception.displays import cursor_position, pick_display
    from skydive.perception.frame_ring import FrameRing
    from skydive.policy import KillSwitch, SafetyGate, terminal_confirm
    from skydive.policy.audit import AuditLog
    from skydive.policy.gate import decider_sees_screen
    from skydive.storage.tasks import TaskStore
    from skydive.system.clock import SessionClock
    from skydive.system.telemetry import Telemetry, prune_run_logs

    live = bool(args.live)
    clock = SessionClock()
    out = Printer(clock)
    tele = Telemetry(cfg.runs_path, clock)
    prune_run_logs(cfg)  # run log retention at the brain's start; this run's open log stays
    mode = "LIVE" if live else "dry-run (nothing is injected)"
    out(f"skydive {__version__} | mode={mode} | session {tele.session_id}")

    # With a fallback chain the router wraps the planner (router.py).
    try:
        provider = (get_planner if cfg.fallback else get_provider)(cfg.provider, cfg)
    except ValueError as exc:  # a typo (opnai:gpt) or a spec without a model: words, not a traceback
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        tele.close()
        return 2
    if why := unknown_decider(cfg.decider, cfg):  # a typo is not a missing key, as for the model above
        print(f"error: {redact(why)}", file=sys.stderr)
        tele.close()
        return 2
    decider_spec = usable_decider(cfg)
    if decider_spec != cfg.decider:
        from skydive.interfaces.commands.serve import decider_note

        out(decider_note(cfg.decider, decider_spec))
    try:
        decider = get_decider(decider_spec, cfg)
    except ValueError as exc:  # a spec without a model, or a decider missing from this build
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        tele.close()
        return 2
    if live and not decider_sees_screen(decider):
        # D-012: no model would see what --live clicks and types.
        out(
            f"refusing --live: the safety checker {getattr(decider, 'name', decider_spec)} cannot see the screen. "
            "Set up a safety model (for example OPENAI_API_KEY with --decider openai:gpt-6-luna), or run without "
            "--live (dry-run)."
        )
        tele.close()
        return 2
    meter = CostMeter(cfg, Path(cfg.data_dir) / "costs.jsonl") if cfg.cost_log else None
    if meter is not None:
        try:
            meter.check_budget(cfg.provider)  # before anything is captured
        except BudgetExceeded as exc:
            out(f"refusing to start: {exc}")
            tele.close()
            return 2
    out(f"provider={provider.name} decider={getattr(decider, 'name', decider_spec)}")
    tele.event(
        "session",
        version=__version__,
        live=live,
        provider=provider.name,
        decider=decider_spec,
        config={k: v for k, v in cfg.public_dict().items() if k not in {"key_envs", "base_urls"}},
    )

    try:
        display = pick_display(cfg.display)
        backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids, never_touch=cfg.never_touch)
    except Exception as exc:
        out(f"capture unavailable: {redact(str(exc))}")
        tele.close()
        return 2
    killswitch = KillSwitch()
    exec_backend = make_input_backend(live)
    executor = Executor(exec_backend, clock, killswitch, live=live)
    if live and cfg.never_touch:
        # Input that would reach a never-touch app is never posted (T7.4).
        from skydive.policy import never_touch as nt_mod

        barred = nt_mod.NeverTouch(cfg.never_touch)
        if sys.platform != "darwin":  # make_backend refuses this first
            out("never_touch needs macOS for skydive run --live: input could reach those apps")
            tele.close()
            return 2
        # A press, release or scroll without a point (`hold mouse`) acts where
        # the pointer is: the OS cursor (where Quartz posts it), else the last
        # point SkyDive posted. Neither known: refused.
        executor.refuse = lambda evs: nt_mod.local_refusal(
            evs,
            barred,
            nt_mod.mac_app_at,
            nt_mod.mac_frontmost,
            pointer=lambda: nt_mod.mac_pointer() or executor.pointer,
        )
    call_soon = asyncio.get_running_loop().call_soon_threadsafe

    def capture_lost() -> None:
        # Block new input immediately. Release held input on the planner
        # thread even if the model never sends another token.
        killswitch.trigger("screen capture failed")
        call_soon(executor.release_all)

    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend,
        display,
        clock,
        ring,
        fps=cfg.fps,
        max_edge=cfg.max_edge,
        jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
        on_capture_lost=capture_lost,
    )
    unit = "px" if sys.platform == "win32" else "pt"
    out(
        f"capture: {backend.name} display {display.display_id} {display.width_pt:.0f}x{display.height_pt:.0f} {unit} "
        f"@{display.scale:g}x, <= {cfg.max_edge} px, {cfg.fps:g} fps max, change-gated"
    )
    capturer.start()

    # P-04: the per-app policy needs the app in front; no client reports it
    # here, so it is read on this host, named as that host's client names apps.
    host_app: Callable[[], str | None] | None = None
    if sys.platform == "darwin":
        from skydive.policy.never_touch import mac_frontmost_app

        host_app = mac_frontmost_app
    else:
        import os

        from skydive.policy.front_app import host_reader

        host_app, unknown = host_reader(sys.platform, os.environ, cfg.never_touch, cfg.app_policy)
        if unknown and cfg.app_policy:
            out(f"warning: app_policy does not apply in skydive run: {unknown}")
    audit = (
        AuditLog(Path(cfg.data_dir) / AUDIT_FOLDER, keep_days=cfg.audit_keep_days, keep_mb=cfg.audit_keep_mb)
        if cfg.audit_log
        else None
    )
    # The user's MCP tools (T11.6), started on the first turn.
    external = ExternalTools(cfg.mcp_servers) if getattr(cfg, "mcp_servers", None) else None
    gate = SafetyGate(
        decider,
        threshold=cfg.risk_threshold,
        timeout_s=cfg.risk_timeout_s,
        mode=cfg.risk_check,
        confirm=terminal_confirm,
        live=live,
        confirmations=cfg.confirmations and not getattr(args, "no_confirm", False),
        fast_path=cfg.risk_fast_path,
        blind_check=live,  # D-012: a blind action the decider did not see (it failed) asks
        app_policy=cfg.app_policy,  # the app: host_app on macOS (P-04); app sessions report theirs
        never_touch=cfg.never_touch,
        trusted_tools=external.trusted if external is not None else (),
        app_name=host_app,
        audit=audit,
        audit_context={"session": tele.session_id, "mode": "drive" if live else "dry-run"},
    )
    tasks = TaskStore(Path(cfg.data_dir) / "tasks.sqlite", session=tele.session_id)
    from skydive.control.ax import element_chain

    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=executor,
        gate=gate,
        clock=clock,
        telemetry=tele,
        tasks=tasks,
        killswitch=killswitch,
        printer=out,
        cursor=cursor_position,
        cost_meter=meter,
        ax_chain=None if sys.platform == "win32" else element_chain,
        config=BrainConfig.for_mode(cfg, "drive" if live else "dry-run", show_events=not args.quiet),
    )
    brain.external_tools = external

    monitor = None
    if not args.no_tap:
        from skydive.control.interrupt import UserInputMonitor

        loop = asyncio.get_running_loop()
        monitor = UserInputMonitor(
            killswitch,
            on_user_input=(lambda kind: loop.call_soon_threadsafe(brain.interrupt, f"user {kind}")) if live else None,
            on_kill=lambda: loop.call_soon_threadsafe(out, "KILL SWITCH: Esc x2, stopping"),
        ).start()
        brain.user_idle = monitor.idle_for
        executor.user_event_count = lambda: monitor.user_events
        if monitor.error:
            out(f"warning: {monitor.error}; Esc x2 and user-input interruption are OFF")
            if live:
                out("refusing --live without the input monitor")
                monitor.stop()
                if audit is not None:
                    audit.close()
                tasks.close()
                tele.close()
                await aclose_all()
                capturer.stop()
                return 2
        else:
            out(
                "input tap on: Esc twice within 1 s stops everything"
                + ("; your input pauses the agent" if live else "")
            )

    task_text = args.text
    voice_task = None
    try:
        if args.voice or args.voice_file:
            from skydive.voice.voice import TranscriptionFailed, VoiceDecisionFailed

            try:
                task_text = await _voice_start(args, cfg, decider, brain, out)
            except TranscriptionFailed as exc:
                out(
                    f"speech-to-text failed: {exc}; check the speech-to-text service, its key and the network. Nothing to do"
                )
                return 3
            except VoiceDecisionFailed:
                out(
                    "voice decision failed: the safety model could not tell whether you were talking to "
                    "SkyDive. Check --decider and try again."
                )
                return 3
            except Exception as exc:
                out(f"voice input unavailable: {redact(str(exc))}")
                return 2
            if task_text is None:
                out("no utterance addressed to the agent; nothing to do")
                return 1
            voice_task = brain._voice_task  # type: ignore[attr-defined]
        if not task_text:
            out("nothing to do: pass --text or --voice/--voice-file")
            return 2
        # The database outlives this process. A new request owns its notes,
        # even if a previous command left an unfinished task active.
        request = tasks.add(task_text, activate=True)
        brain.note_task_id = request.id
        brain.cost_task = f"{tele.session_id}:{request.id}"
        out(f"task: {task_text}")
        result = await brain.run(task_text)
    except KeyboardInterrupt:
        killswitch.trigger("you pressed Ctrl+C")
        raise
    else:
        # The planner can activate another task or finish this one explicitly.
        if result.status == "done" and (record := tasks.get(request.id)) and record.status != "done":
            tasks.done(request.id)
    finally:
        executor.release_all()
        capturer.stop()
        if monitor:
            monitor.stop()
        if voice_task:
            voice_task.cancel()
        if audit is not None:
            audit.close()
        if external is not None:
            await external.close()
        await aclose_all()

    if result.status == "unverified":
        out(
            f"result: unverified after {result.turns} turn(s), {result.commands} command(s); "
            f"model claimed: {result.summary}"
        )
        out(f"  why: {result.error}")
    else:
        out(
            f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            + (f": {result.summary}" if result.summary else "")
            + (f" [{result.error}]" if result.error else "")
        )
    print(
        "\nPer-action clocks (ms): obs=observation net=transport inf=inference line=writing the line "
        "disp=dispatch app=app response fb=feedback"
    )
    print(timing_table(result.timings))
    if result.receipt is not None:
        print("\n" + receipt_text(result.receipt))
    cs = capturer.stats
    print(
        f"\ncapture: {cs['grabs']} grabs, {cs['kept']} kept by change gate, last grab {cs['grab_ms']} ms, "
        f"encode {cs['encode_ms']} ms" + (f", errors {cs['errors']} ({capturer.last_error})" if cs["errors"] else "")
    )
    if meter is not None and brain.cost_task is not None:
        total, tin, tout = meter.task_total(brain.cost_task)
        if tin or tout:
            note = describe_cost(total, tin, tout)
            tasks.note(note, request.id)
            print(f"\n{note}")
    print(f"log: {tele.path}")
    tele.close()
    tasks.close()
    ok = {"done", "asked", "max_turns"} | ({"unverified"} if not live else set())  # dry-run cannot verify
    return 0 if result.status in ok else 1


async def _voice_start(
    args: argparse.Namespace, cfg: Config, decider: Decider, brain: Brain, out: Printer
) -> str | None:
    """Start the voice pipeline; return the first utterance addressed to us
    (possibly a partial, before the user finished speaking)."""
    from skydive.voice import VoicePipeline, make_stt, mic_chunks, wav_chunks
    from skydive.voice.stt import missing_key
    from skydive.voice.voice import TranscriptionFailed, VoiceDecisionFailed

    try:
        stt = make_stt(cfg.stt, cfg)
    except ValueError as exc:  # unknown spec, or a local STT URL that is not loopback
        raise SystemExit(f"speech-to-text: {exc}") from None
    if missing_key(stt):
        # Listening without a key turns every utterance into a failure that a
        # live microphone never reports: refuse before recording anything.
        vendor = split_spec(stt.name)[0]
        raise SystemExit(
            f"No key for speech to text {stt.name}, so nothing was recorded. Set "
            f"{KEY_ENV_FOR.get(vendor, 'an API key for ' + vendor)}, pick another --stt, or run skydive doctor."
        )
    first: asyncio.Future[str | None] = asyncio.get_running_loop().create_future()

    def on_intent(text: str) -> None:
        out(f"voice intent: {text!r}")
        brain.task_from_partial = True
        if not first.done():
            first.set_result(text)

    def on_final(text: str) -> None:
        out(f"voice final: {text!r}")
        brain.add_utterance(text)

    pipe = VoicePipeline(
        stt,
        decider,
        partial_every_s=cfg.partial_every_s,
        on_intent=on_intent,
        on_final=on_final,
        words=getattr(cfg, "custom_words", ()),
    )
    source = wav_chunks(args.voice_file, realtime=True) if args.voice_file else mic_chunks()
    out(f"voice: {'file ' + args.voice_file if args.voice_file else 'microphone'} -> VAD -> {stt.name}")

    async def mic_with_feedback() -> AsyncIterator[tuple[bytes, int]]:
        # A microphone has no end of file. Report each kind of final failure
        # once while waiting for the first request, then let the user retry.
        warned_stt = warned_decision = False
        async for chunk in source:
            yield chunk
            if first.done():
                continue
            if not warned_stt and pipe.stt_failures:
                out(f"speech-to-text failed ({pipe.stt_failures[-1]}). Check --stt. Still listening.")
                warned_stt = True
            if not warned_decision and pipe.had_final_decision_failure:
                out(
                    "voice decision failed: SkyDive could not tell if you were talking to it. "
                    "Check --decider. Still listening."
                )
                warned_decision = True

    async def run_pipe() -> None:
        try:
            async with aclosing(source):
                await pipe.run(source if args.voice_file else mic_with_feedback())
        except asyncio.CancelledError:
            first.cancel()
            raise
        except Exception as exc:
            if not first.done():
                first.set_exception(exc)
            elif not first.cancelled():
                out(f"voice input stopped: {redact(str(exc))}")
        else:
            if not first.done():
                if pipe.stt_failures:
                    # Speech was heard and could not be transcribed: not the
                    # same as silence.
                    n, reasons = len(pipe.stt_failures), ", ".join(dict.fromkeys(pipe.stt_failures))
                    first.set_exception(
                        TranscriptionFailed(
                            f"{stt.name} could not transcribe {n} utterance{'s' if n > 1 else ''} ({reasons})"
                        )
                    )
                elif pipe.had_final_decision_failure:
                    first.set_exception(VoiceDecisionFailed())
                else:
                    first.set_result(None)

    worker = asyncio.create_task(run_pipe())
    brain._voice_task = worker  # type: ignore[attr-defined]
    try:
        return await first
    except asyncio.CancelledError:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        raise
