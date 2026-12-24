"""Before and after pictures on a receipt (P-25, upstream #144).

With `receipt_pictures` on (off by default), a task keeps two small
pictures on this machine: the screen before its first action and after its
last. They are owner-only, at most MAX_WIDTH pixels wide, written
atomically, and pruned by their own retention. A frame that could show a
password field is never kept. The receipt names them by id, and so does
the client's task.receipt (P-25, macOS half), so the app can show them; the
model and everything else off the machine never see them.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import stat
import time
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image
from test_brain import DISPLAY, make

from skydive.agent.input_state import SECURE_FOCUS
from skydive.agent.receipt import receipt_text
from skydive.storage import pictures
from skydive.system.config import CWD_CONFIG_UNTRUSTED, Config
from skydive.system.types import Frame

WIDTH, HEIGHT = 1280, 831


def jpeg(color="white", size=(WIDTH, HEIGHT)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", quality=80)
    return buf.getvalue()


def mean(data: bytes) -> float:
    with Image.open(BytesIO(data)) as im:
        g = im.convert("L")
        return sum(i * n for i, n in enumerate(g.histogram())) / (g.width * g.height)


def brain_with_pictures(tmp_path, script, *, after_color="black", meta=None, after_meta=None, **cfg):
    """A brain whose first frame is white and whose screen turns
    `after_color` once the first acting line runs. `meta`: the first frame's
    meta; `after_meta`: the new frame's."""
    folder = tmp_path / "data" / pictures.FOLDER
    brain, provider, backend, decider = make(
        script,
        dry_run=False,
        pictures_dir=str(folder),
        pictures_settle_s=0.05,
        **cfg,
    )
    brain.cfg.app_response_timeout_s = 0.01
    brain.cfg.early_done_threshold = None
    first = brain.ring.newest()
    first.jpeg = jpeg("white")
    first.meta.update(meta or {})
    execute = brain.executor.execute
    pushed = []

    async def execute_and_change(cmd, frame=None):
        res = await execute(cmd, frame)
        if not pushed:
            f = Frame(jpeg(after_color), WIDTH, HEIGHT, brain.clock.now(), display=DISPLAY, meta=dict(after_meta or {}))
            pushed.append(brain.ring.push(f))
        return res

    brain.executor.execute = execute_and_change
    return brain, provider, folder, pushed


def run(brain, task="open my notes"):
    return asyncio.run(brain.run(task))


SCRIPT = ["click 10 10\n", 'done "opened"\n']


# ------------------------------------------------- saved, sized, owner-only


def test_before_and_after_are_kept_small_owner_only_and_atomically(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    result = run(brain)
    p = result.receipt["pictures"]
    assert p["before"] and p["after"] and p["before"] != p["after"]
    assert "not_kept" not in p
    before, after = folder / p["before"], folder / p["after"]
    for path in (before, after):
        with Image.open(path) as im:
            assert im.format == "JPEG"
            assert im.width <= pictures.MAX_WIDTH and im.width == 640
            assert abs(im.height - round(HEIGHT * 640 / WIDTH)) <= 1  # aspect kept
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    # The screen before the first action (white) and after the last (black).
    assert mean(before.read_bytes()) > 200 and mean(after.read_bytes()) < 50
    # Atomic writes leave no temporary file behind.
    assert sorted(x.name for x in folder.iterdir()) == sorted([p["before"], p["after"]])


def test_an_existing_folder_others_can_read_is_made_owner_only(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    folder.mkdir(parents=True, mode=0o755)
    os.chmod(folder, 0o755)
    run(brain)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_write_that_fails_half_way_leaves_no_file_and_the_receipt_stands(tmp_path, monkeypatch):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)

    def broken_fsync(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pictures.os, "fsync", broken_fsync)
    result = run(brain)
    p = result.receipt["pictures"]
    assert p["before"] is None and p["after"] is None
    assert set(p["not_kept"]) == {"before", "after"}
    assert result.status == "done"
    assert list(folder.iterdir()) == []  # no partial picture, no temporary file


def test_a_run_that_never_acts_keeps_no_pictures(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, ['say "hello"\ndone "said hello"\n'])
    p = run(brain).receipt["pictures"]
    assert p["before"] is None and p["after"] is None
    assert not folder.exists() or list(folder.iterdir()) == []


def test_downscale_never_enlarges_and_drops_metadata():
    small = jpeg("white", (320, 200))
    out = pictures.downscale(small)
    with Image.open(BytesIO(out)) as im:
        assert im.size == (320, 200) and "exif" not in im.info


# ------------------------------------------------------- password fields


def test_a_frame_with_a_password_field_is_never_kept(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT, meta={"secure_rects": [(100, 100, 300, 130)]})
    p = run(brain).receipt["pictures"]
    assert p["before"] is None and "password" in p["not_kept"]["before"]
    assert p["after"] and (folder / p["after"]).exists()
    assert [x.name for x in folder.iterdir()] == [p["after"]]


def test_a_password_field_reported_after_the_frame_still_counts(tmp_path):
    """The client reads password fields at most every half second: the
    report can come with the next frame, or as meta sent again for the
    same frame while the brain waits."""
    brain, _, _, pushed = brain_with_pictures(tmp_path, SCRIPT, after_meta={"secure_rects": [(1, 1, 5, 5)]})
    p = run(brain).receipt["pictures"]
    assert p["before"] is None  # the next frame reported a field
    assert p["after"] is None  # and the after frame has one too
    assert "password" in p["not_kept"]["before"] and "password" in p["not_kept"]["after"]

    brain, _, folder, pushed = brain_with_pictures(tmp_path / "late", SCRIPT)

    async def late_report():
        # Meta sent again for the newest frame during the settle wait.
        for _ in range(100):
            if pushed:
                break
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.02)
        pushed[0].meta["secure_rects"] = [(1, 1, 5, 5)]

    async def go():
        reporter = asyncio.create_task(late_report())
        result = await brain.run("open my notes")
        await reporter
        return result

    brain.cfg.pictures_settle_s = 0.2
    p = asyncio.run(go()).receipt["pictures"]
    assert p["after"] is None and "password" in p["not_kept"]["after"]


def test_focus_in_a_password_field_keeps_no_picture(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    brain.client_focus = lambda: {"role": "AXSecureTextField", "title": "Password"}
    p = run(brain).receipt["pictures"]
    assert p["before"] is None and p["after"] is None
    assert not folder.exists() or list(folder.iterdir()) == []


def test_planned_focus_on_a_password_field_keeps_no_after_picture(tmp_path):
    brain, _, _, _ = brain_with_pictures(tmp_path, SCRIPT)
    execute = brain.executor.execute

    async def focus_secure(cmd, frame=None):
        res = await execute(cmd, frame)
        brain.input.focus = dict(SECURE_FOCUS)
        return res

    brain.executor.execute = focus_secure
    p = run(brain).receipt["pictures"]
    assert p["before"] and p["after"] is None


def test_a_stopped_run_waits_for_no_report_and_keeps_no_unchecked_frame(tmp_path):
    """Stop pressed: the run ends at once, without waiting for the password
    field reports; a frame they have not cleared yet is not kept."""
    brain, _, folder, _ = brain_with_pictures(tmp_path, ["click 10 10\n", "click 20 20\n" + "x" * 2000 + "\n"])
    brain.cfg.pictures_settle_s = 30.0
    brain.provider.delay_s = 0.01

    async def go():
        task = asyncio.create_task(brain.run("open my notes"))
        await asyncio.sleep(0.3)
        brain.killswitch.trigger("Esc twice")
        started = time.monotonic()
        result = await task
        return result, time.monotonic() - started

    result, took = asyncio.run(go())
    assert result.status == "stopped"
    assert took < 5
    p = result.receipt["pictures"]
    assert p["before"] is None and p["after"] is None
    assert p["not_kept"] == {"before": pictures.UNCHECKED, "after": pictures.UNCHECKED}
    assert not folder.exists() or list(folder.iterdir()) == []


def test_a_client_frame_whose_meta_never_came_is_not_kept(tmp_path):
    """A client frame is checked for password fields only once its
    media.frame.meta arrived."""
    brain, _, _, _ = brain_with_pictures(tmp_path, SCRIPT, meta={"client_ts": 1.0}, after_meta={"client_ts": 2.0})
    p = run(brain).receipt["pictures"]
    assert p["before"] is None and p["after"] is None
    brain, _, _, _ = brain_with_pictures(
        tmp_path / "seen",
        SCRIPT,
        meta={"client_ts": 1.0, "meta_received": True},
        after_meta={"client_ts": 2.0, "meta_received": True},
    )
    p = run(brain).receipt["pictures"]
    assert p["before"] and p["after"]


def test_the_session_marks_a_frame_whose_meta_arrived():
    from skydive.gateway.session import Session

    async def go():
        s = Session(Config())
        try:
            s.ring.push(Frame(jpeg(size=(128, 96)), 128, 96, 0.0, meta={"client_ts": 0.5}), seq=17)
            assert not s.ring.newest().meta.get("meta_received")
            await s._on_frame_meta({"seq": 17, "display": 1}, "media.frame.meta")
            return s.ring.newest().meta
        finally:
            await s.close()

    assert asyncio.run(go())["meta_received"] is True


# ------------------------------------------------------------- retention


def picture(folder: Path, name: str, age_days: float, size: int = 1000) -> Path:
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / name
    path.write_bytes(b"\xff\xd8" + b"x" * (size - 2))
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


def name(n: int, which="before") -> str:
    return f"20260101-0000{n:02d}-{n:012x}-{which}.jpg"


def test_retention_removes_old_pictures_and_keeps_recent_ones_and_other_files(tmp_path):
    folder = tmp_path / pictures.FOLDER
    old = picture(folder, name(1), 40)
    recent = picture(folder, name(2), 3)
    other = picture(folder, "notes.txt", 400)
    removed = pictures.prune(folder, keep_days=30, keep_mb=0)
    assert removed == [old]
    assert not old.exists() and recent.exists() and other.exists()


def test_retention_removes_only_files_named_like_a_picture(tmp_path):
    folder = tmp_path / pictures.FOLDER
    old = picture(folder, name(1), 40)
    others = [picture(folder, n, 400) for n in ("holiday.jpg", "s_" + "ab" * 16 + ".jsonl", name(2) + ".old")]
    assert pictures.prune(folder, keep_days=30, keep_mb=0) == [old]
    assert all(p.exists() for p in others)


def test_retention_by_size_removes_the_oldest_first(tmp_path):
    folder = tmp_path / pictures.FOLDER
    mib = 1024 * 1024
    a = picture(folder, name(1), 5, mib)
    b = picture(folder, name(2), 4, mib)
    c = picture(folder, name(3), 3, mib)
    assert pictures.prune(folder, keep_days=0, keep_mb=2) == [a]
    assert not a.exists() and b.exists() and c.exists()


def test_keeping_new_pictures_prunes_old_ones(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT, pictures_keep_days=30)
    old = picture(folder, name(1), 40)
    p = run(brain).receipt["pictures"]
    assert not old.exists()
    assert (folder / p["before"]).exists() and (folder / p["after"]).exists()


def test_a_brain_start_expires_pictures_even_with_pictures_off(tmp_path):
    cfg = Config(data_dir=str(tmp_path), receipt_pictures=False, receipt_pictures_keep_days=30)
    folder = pictures.folder(cfg.data_dir)
    old, recent = picture(folder, name(1), 40), picture(folder, name(2), 2)
    assert pictures.expire(cfg) == [old]
    assert recent.exists()
    assert pictures.expire(Config(data_dir=str(tmp_path / "none"))) == []  # no folder: nothing to do


def test_the_hub_expires_pictures_when_the_brain_starts(tmp_path, monkeypatch):
    from skydive.gateway import hub

    seen = []
    monkeypatch.setattr(hub.pictures, "expire", lambda cfg: seen.append(cfg.data_dir) or [])

    class Stop(Exception):
        pass

    def stop(*_a, **_k):
        raise Stop

    monkeypatch.setattr(hub, "Hub", stop)
    cfg = Config(data_dir=str(tmp_path), audit_log=False, cost_log=False)
    with pytest.raises(Stop):
        asyncio.run(hub.serve("127.0.0.1", 0, cfg, token="0" * 64))
    assert seen == [str(tmp_path)]


# ----------------------------------------------------------------- setting


def test_pictures_are_off_by_default_and_a_repo_config_cannot_turn_them_on():
    cfg = Config()
    assert cfg.receipt_pictures is False
    assert {"receipt_pictures", "receipt_pictures_keep_days", "receipt_pictures_keep_mb"} <= CWD_CONFIG_UNTRUSTED


def test_with_pictures_off_nothing_is_written_and_the_receipt_has_no_pictures(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    brain.cfg.pictures_dir = ""
    result = run(brain)
    assert "pictures" not in result.receipt
    assert not folder.exists()


@pytest.mark.parametrize(
    ("on", "caps", "local", "capture", "kept"),
    [
        (True, {"secure_rects"}, False, "app", True),
        (False, {"secure_rects"}, False, "app", False),
        # A client that does not report password fields: no frame can be cleared.
        (True, set(), False, "app", False),
        # Frames the brain captures itself carry no password-field report either.
        (True, {"secure_rects"}, True, "app", False),
        # Whole screen: other windows' password fields are not reported.
        (True, {"secure_rects"}, False, "screen", False),
    ],
)
def test_a_session_keeps_pictures_only_when_on_private_and_the_client_reports_password_fields(
    tmp_path, on, caps, local, capture, kept
):
    from skydive.gateway.session import Session

    async def go():
        s = Session(Config(data_dir=str(tmp_path), receipt_pictures=on, receipt_pictures_keep_days=9))
        try:
            s.capabilities = caps
            s.local = local
            s.target_app = "FixtureApp"
            s.capture_mode = capture
            return s._brain_config(guide=False)
        finally:
            await s.close()

    bc = asyncio.run(go())
    assert bc.pictures_dir == (str(pictures.folder(str(tmp_path))) if kept else "")
    if kept:
        assert bc.pictures_keep_days == 9
    # Only the whole-screen case says why on the receipt: the user turned
    # pictures on and this session is the reason none are kept.
    assert bool(bc.pictures_off_reason) == (on and capture == "screen" and not local and bool(caps))


def test_a_whole_screen_session_keeps_nothing_and_says_why(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    brain.cfg.pictures_dir = ""
    brain.cfg.pictures_off_reason = pictures.WHOLE_SCREEN
    p = run(brain).receipt["pictures"]
    assert p == {
        "before": None,
        "after": None,
        "not_kept": {"before": pictures.WHOLE_SCREEN, "after": pictures.WHOLE_SCREEN},
    }
    assert "Private" in pictures.WHOLE_SCREEN and "password" in pictures.WHOLE_SCREEN
    assert not folder.exists()


@pytest.mark.parametrize("key", ["receipt_pictures_keep_days", "receipt_pictures_keep_mb"])
def test_negative_picture_limits_are_refused(monkeypatch, key):
    from skydive.system import config as config_mod

    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv(f"SKYDIVE_{key.upper()}", "-1")
    with pytest.raises(config_mod.ConfigError, match=key):
        config_mod.load_config()


def test_the_setting_turns_on_from_the_environment(monkeypatch):
    from skydive.system import config as config_mod

    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv("SKYDIVE_RECEIPT_PICTURES", "true")
    assert config_mod.load_config().receipt_pictures is True


# ----------------------------------------------------- nothing to the model


def test_pictures_never_reach_the_model_or_the_decider(tmp_path):
    brain, provider, folder, _ = brain_with_pictures(tmp_path, [*SCRIPT, "click 20 20\n", 'done "again"\n'])
    seen_text: list[str] = []
    seen_images: list[bytes] = []
    stream = provider.stream

    def spy(messages, *a, images=(), **k):
        seen_text.extend(m.content for m in messages)
        seen_images.extend(f.jpeg for f in images)
        return stream(messages, *a, images=images, **k)

    provider.stream = spy
    for name_ in ("step_done", "risk", "decide"):
        if hasattr(brain.decider, name_):
            original = getattr(brain.decider, name_)

            def wrap(*a, _orig=original, **k):
                for v in [*a, *k.values()]:
                    if isinstance(v, Frame):
                        seen_images.append(v.jpeg)
                    elif isinstance(v, (list, tuple)):
                        seen_images.extend(x.jpeg for x in v if isinstance(x, Frame))
                    elif isinstance(v, str):
                        seen_text.append(v)
                return _orig(*a, **k)

            setattr(brain.decider, name_, wrap)
    first = run(brain, "open my notes").receipt["pictures"]
    second = run(brain, "do it again").receipt["pictures"]  # an earlier task's receipt is history now
    assert seen_text and seen_images
    stored = [(folder / i).read_bytes() for p in (first, second) for i in (p["before"], p["after"]) if i]
    assert len(stored) >= 3
    ids = [i for p in (first, second) for i in (p["before"], p["after"]) if i]
    text = "\n".join(seen_text)
    assert pictures.FOLDER not in text and not any(i in text for i in ids)
    assert not any(img in stored for img in seen_images)
    assert not any(str(folder) in t for t in brain.hints + brain.feedback + brain.confirmed)


def _receipt_validator():
    from jsonschema import Draft202012Validator

    spec = json.loads((Path(__file__).parents[3] / "spec" / "skydive-protocol.v1.json").read_text())
    return Draft202012Validator({**spec, "$ref": "#/$defs/Receipt"})


def _sent_receipts(pictures_, capabilities=("receipts", "secure_rects")):
    """What a session emits as task.receipt for a run whose receipt has `pictures_`."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from skydive.agent import RunResult
    from skydive.gateway.session import Session

    async def go():
        session = Session(Config())
        session.capabilities = set(capabilities)
        session.emit = AsyncMock()
        task = session.tasks.add("open my mail", activate=True)
        session.task_service.current = task.id
        result = RunResult("done", summary="opened Mail")
        result.receipt = {
            "request": "open my mail",
            "mode": "background",
            "planner": "fake",
            "status": "done",
            "reason": "Done: opened Mail",
            "turns": 1,
            "commands": 1,
            "lines": [],
            "lines_left_out": 0,
            "confirmations": {"asked": 0, "approved": 0},
            "done_check": None,
            "evidence": [],
        }
        if pictures_ is not None:
            result.receipt["pictures"] = pictures_

        async def fake_run(_):
            return result

        try:
            await session.plan(SimpleNamespace(run=fake_run, cfg=SimpleNamespace(guide=False), said=[]), task)
            return [c.kwargs for c in session.emit.await_args_list if c.args == ("task.receipt",)]
        finally:
            await session.close()

    return asyncio.run(go())


@pytest.mark.parametrize(
    "shots",
    [
        {"before": name(1), "after": name(1, "after")},
        {"before": None, "after": name(1, "after"), "not_kept": {"before": pictures.PASSWORD}},
        {"before": None, "after": None, "not_kept": dict.fromkeys(pictures.WHICH, pictures.WHOLE_SCREEN)},
    ],
)
def test_the_clients_receipt_names_the_pictures_and_says_why_one_was_not_kept(shots):
    """P-25, macOS half: task.receipt carries the picture ids (file names,
    never bytes or a path) and each `not_kept` reason, so the app can show
    them in History. It fits the spec's Receipt."""
    sent = _sent_receipts(shots)
    assert len(sent) == 1
    receipt = sent[0]["receipt"]
    assert receipt["pictures"] == shots
    assert not list(_receipt_validator().iter_errors(receipt))
    assert pictures.FOLDER not in json.dumps(sent)


def test_a_client_that_reports_no_password_fields_never_gets_picture_ids():
    """Such a client never has pictures kept; an older one (a Rust client
    refuses unknown fields) never sees the field either."""
    sent = _sent_receipts({"before": name(1), "after": None}, capabilities=("receipts",))
    assert sent and "pictures" not in sent[0]["receipt"]


def test_a_receipt_without_pictures_sends_none():
    sent = _sent_receipts(None)
    assert sent and "pictures" not in sent[0]["receipt"]
    assert not list(_receipt_validator().iter_errors(sent[0]["receipt"]))


@pytest.mark.parametrize(
    "shots",
    [
        {"before": "../secret.jpg", "after": None},  # a path, not an id
        {"before": name(1, "after"), "after": None},  # an after picture in the before slot
        {"before": None},  # both are always named
        {"before": None, "after": None, "not_kept": {"during": "x"}},
        {"before": None, "after": None, "extra": 1},
        {"before": b"\xff\xd8".hex(), "after": None},  # bytes are never sent
    ],
)
def test_the_spec_refuses_anything_but_picture_ids(shots):
    from copy import deepcopy

    receipt = deepcopy(_sent_receipts(None)[0]["receipt"])
    receipt["pictures"] = shots
    assert list(_receipt_validator().iter_errors(receipt))


def test_ids_the_brain_writes_fit_the_spec_pattern():
    spec = json.loads((Path(__file__).parents[3] / "spec" / "skydive-protocol.v1.json").read_text())
    props = spec["$defs"]["ReceiptPictures"]["properties"]
    stem = pictures.new_stem()
    import re

    for which in pictures.WHICH:
        pattern = next(t["pattern"] for t in [props[which]] if "pattern" in t)
        assert re.search(pattern, f"{stem}-{which}{pictures.SUFFIX}")
        assert pictures._ID.fullmatch(f"{stem}-{which}{pictures.SUFFIX}")


# ------------------------------------------------- damaged or missing files


def test_a_missing_or_damaged_picture_never_breaks_a_receipt(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    receipt = run(brain).receipt
    p = receipt["pictures"]
    assert pictures.load(folder, p["before"]) is not None
    (folder / p["before"]).unlink()
    (folder / p["after"]).write_bytes(b"not a jpeg at all")
    assert pictures.load(folder, p["before"]) is None
    assert pictures.load(folder, p["after"]) is None
    text = receipt_text(receipt, pictures_dir=folder)
    assert "before: missing" in text and "after: damaged" in text
    assert receipt_text(receipt)  # without the folder too
    assert receipt_text({**receipt, "pictures": {"before": None, "after": "../../etc/passwd"}}, pictures_dir=folder)


def test_a_picture_id_never_leaves_the_pictures_folder(tmp_path):
    folder = tmp_path / pictures.FOLDER
    good = picture(folder, name(1), 0)
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(jpeg(size=(10, 10)))
    assert pictures.path_of(folder, good.name) == good
    for bad in ("../secret.jpg", str(outside), "secret.jpg", "", None, 7, name(1) + "/x", "..", name(1)[:-4]):
        assert pictures.path_of(folder, bad) is None
        assert pictures.load(folder, bad) is None
    link = folder / name(2)
    link.symlink_to(outside)
    assert pictures.path_of(folder, link.name) is None  # a link is not one of ours


def test_a_pictures_folder_that_cannot_be_made_costs_the_pictures_not_the_task(tmp_path):
    brain, _, folder, _ = brain_with_pictures(tmp_path, SCRIPT)
    folder.parent.mkdir(parents=True)
    folder.write_text("a file where the folder should be")
    result = run(brain)
    assert result.status == "done"
    p = result.receipt["pictures"]
    assert p["before"] is None and p["after"] is None and set(p["not_kept"]) == {"before", "after"}


# ------------------------------------------------- a real session end to end


@pytest.mark.parametrize(("secure", "capture", "kept"), [(False, "app", 2), (True, "app", 0), (False, "screen", 0)])
def test_a_session_over_the_socket_keeps_pictures_and_names_them(tmp_path, monkeypatch, secure, capture, kept):
    """The whole path: a client that reports password fields, a task the
    user typed (fake planner, Background, shared app), and the client's
    task.receipt, which names the pictures kept (ids only: no bytes, no
    path) and says why any was not. With a password field reported for the
    frame, nothing is kept; nor in a whole-screen session."""
    from brain_host import as_brain_host
    from test_server import frame, send, until
    from ws_test_server import socket_dir, ws_connection

    from skydive.gateway.hub import Hub
    from skydive.models.providers.fake import FakeProvider

    monkeypatch.setenv("SKYDIVE_FAKE_ANSWERS", json.dumps({"risk": 0.1, "step_done": 1.0}))
    as_brain_host(monkeypatch, "macos")
    planner = FakeProvider(script=['click 10 10\ndone "x"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    runs = tmp_path / "runs"
    cfg = Config(
        provider="fake",
        decider="fake",
        stt="fake:search",
        data_dir=str(tmp_path),
        receipt_pictures=True,
        log_sessions=True,
        runs_dir=str(runs),
    )
    folder = pictures.folder(str(tmp_path))

    async def go():
        hub = Hub(cfg)
        seen: list[dict] = []
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(
                    ws,
                    "session.create",
                    mode="background",
                    modes=["dry-run", "background"],
                    platform="macos",
                    target_app="FixtureApp",
                    capture=capture,
                    capabilities=["receipts", "secure_rects"],
                )
                await until(ws, "session.created")
                await ws.send(frame())
                meta = {"secure_rects": [[10, 10, 40, 12]]} if secure else {}
                await send(ws, "media.frame.meta", seq=17, display=7, **meta)
                s = next(iter(hub.sessions))
                await s.ring.wait_first()
                await send(ws, "client.state", held=[], frontmost_app="FixtureApp", pointer=dict(x=1, y=1))
                await asyncio.sleep(0.05)
                async with asyncio.timeout(10):
                    await s.start("Open it.", user=True)
                    job = s.job
                    while True:
                        event = json.loads(await ws.recv())
                        seen.append(event)
                        if event["type"] == "computer.commands":
                            results = [dict(cmd_id=c["cmd_id"], at=1, ok=True) for c in event["data"]["cmds"]]
                            await send(ws, "computer.command.results", results=results)
                        if event["type"] == "task.receipt":
                            break
                    await job
        return seen

    seen = asyncio.run(go())
    receipts = [e["data"]["receipt"] for e in seen if e["type"] == "task.receipt"]
    files = sorted(folder.iterdir()) if folder.exists() else []
    assert len(files) == kept, files
    assert receipts and not list(_receipt_validator().iter_errors(receipts[0]))
    sent = receipts[0]["pictures"]
    assert sorted(v for v in (sent["before"], sent["after"]) if v) == [f.name for f in files]
    if kept:
        assert sent["before"].endswith("-before.jpg") and sent["after"].endswith("-after.jpg")
    wire = json.dumps(seen)
    assert pictures.FOLDER not in wire and str(tmp_path) not in wire
    assert not any(base64.b64encode(f.read_bytes()[:48]).decode() in wire for f in files)  # never the bytes
    planner_text = "\n".join(m.content for call in planner.calls for m in call["messages"])
    assert pictures.FOLDER not in planner_text and not any(f.name in planner_text for f in files)
    logged = [
        json.loads(line)
        for log in runs.glob("*.jsonl")
        for line in log.read_text().splitlines()
        if '"type": "receipt"' in line
    ]
    assert len(logged) == 1
    shots = logged[0]["pictures"]
    assert shots == sent  # the client gets what the run log keeps
    if capture == "screen":
        assert shots["not_kept"] == {"before": pictures.WHOLE_SCREEN, "after": pictures.WHOLE_SCREEN}
    elif not secure:
        assert shots["before"] and shots["after"] and "not_kept" not in shots


def test_a_first_line_the_client_refuses_for_a_password_field_keeps_no_before_picture(tmp_path):
    """The run's first acting line is refused by the client (S-16
    `secure_field`): keyboard focus was in a password field when the before
    picture was taken, though the brain learned it only from the refusal.
    That picture is not kept, as for focus the brain knew of."""
    from skydive.control.executor import ExecResult

    brain, _, folder, _ = brain_with_pictures(tmp_path, ['type "hunter2"\n', 'done "signed in"\n'])
    execute = brain.executor.execute
    sent = []

    async def refuse_unflagged(cmd, frame=None):
        if cmd.verb == "type":
            sent.append(dict(cmd.args))
        if cmd.verb == "type" and not cmd.args.get("secure_ok"):
            return ExecResult(cmd, error="secure_field: the focused field is a password field; nothing was typed")
        return await execute(cmd, frame)

    async def yes(cmd, verdict):
        return True

    brain.executor.execute = refuse_unflagged
    brain.gate.confirm, brain.gate.live = yes, True
    p = run(brain).receipt["pictures"]
    assert [a.get("secure_ok") for a in sent] == [None, True]  # refused, asked, sent again
    assert p["before"] is None and "password" in p["not_kept"]["before"]
    assert p["after"] is None  # focus is planned in the password field now
    assert not folder.exists() or list(folder.iterdir()) == []
