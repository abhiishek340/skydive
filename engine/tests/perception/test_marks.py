"""T7.2: set-of-mark overlay on the planner's copy of the frame (#125)."""

from __future__ import annotations

import asyncio
from io import BytesIO

from PIL import Image
from test_elements import H, W, client, payload
from test_server import send, until

from skydive.perception.marks import MARK, draw_marks, marked_frame, place
from skydive.system.types import Frame


def jpeg(w=320, h=200, color="white") -> bytes:
    out = BytesIO()
    Image.new("RGB", (w, h), color).save(out, "JPEG", quality=95)
    return out.getvalue()


def near(px, rgb, tol=60):
    return all(abs(a - b) <= tol for a, b in zip(px, rgb, strict=False))


def test_badge_goes_above_the_element_when_there_is_room():
    assert place((50, 50, 100, 70), (20, 12), (320, 200), []) == (50, 38, 70, 50)


def test_badge_goes_below_at_the_top_edge_and_never_on_a_taken_spot():
    assert place((50, 0, 100, 20), (20, 12), (320, 200), []) == (50, 20, 70, 32)
    first = place((50, 50, 100, 70), (20, 12), (320, 200), [])
    second = place((50, 50, 100, 70), (20, 12), (320, 200), [first])
    assert second != first and second == (50, 70, 70, 82)


def test_badge_stays_on_the_frame():
    x0, y0, x1, y1 = place((310, 190, 320, 200), (20, 12), (320, 200), [])
    assert 0 <= x0 and x1 <= 320 and 0 <= y0 and y1 <= 200


def test_marks_draw_an_outline_and_a_numbered_badge():
    rows = [(7, dict(x=100, y=80, w=60, h=24))]
    out = draw_marks(jpeg(), rows)
    with Image.open(BytesIO(out)) as im:
        assert im.size == (320, 200)
        assert near(im.getpixel((130, 80)), MARK)  # top edge of the outline
        assert near(im.getpixel((101, 70)), MARK)  # inside the badge above it
        assert near(im.getpixel((130, 92)), (255, 255, 255), 20)  # the element itself stays visible


def test_the_frame_itself_is_never_marked():
    f = Frame(jpeg(), 320, 200, 1.0, seq=3, meta={"display": 1})
    m = marked_frame(f, [(1, dict(x=10, y=10, w=20, h=20))])
    assert f.jpeg == jpeg() and "marked" not in f.meta
    assert m.jpeg != f.jpeg and m.meta["marked"] and m.seq == 3 and m.meta["display"] == 1


def _run(monkeypatch, marks: bool):
    from skydive.models.providers.fake import FakeProvider

    class Recording(FakeProvider):
        def stream(self, messages, *, images=(), **kw):
            self.seen = list(images)
            return super().stream(messages, images=images, **kw)

    planner = Recording(script=['done "seen"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    els = [dict(n=1, role="AXButton", title="Search", x=40, y=30, w=40, h=20)]

    async def run():
        async with client(decider="fake") as (ws, s):
            s.cfg.marks = marks
            await send(ws, "ax.elements", **payload(*els, size=(W, H)))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="search")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
            await until(ws, "task.updated", state="done")
            return dict(planner.calls[0], images=planner.seen), s.ring.newest()

    return asyncio.run(run())


def test_planner_sees_marks_only_when_asked(monkeypatch):
    call, ring_frame = _run(monkeypatch, marks=True)
    img = call["images"][-1]
    assert img.jpeg != ring_frame.jpeg and img.meta.get("marked")
    assert "marks are SkyDive's" in call["messages"][1].content
    assert "marked" not in ring_frame.meta  # the gate, verifier and copy keep the client's frame

    call, ring_frame = _run(monkeypatch, marks=False)
    assert call["images"][-1].jpeg == ring_frame.jpeg
    assert "magenta" not in call["messages"][1].content
