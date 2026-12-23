"""T7.3: words read from the screen when the app exposes few elements (#123)."""

from __future__ import annotations

import asyncio
import sys
from io import BytesIO

import pytest
from PIL import Image, ImageDraw, ImageFont
from test_elements import H, W, client, payload
from test_server import send, until

from skydive.control.grammar import Command, LineParser, Rejected
from skydive.perception.elements import parse_table
from skydive.perception.ocr import MAX_TEXT_ROWS, TEXT_ID_BASE, TextBox, TextCache, text_rows

BUTTON = dict(n=1, role="AXButton", title="Export", x=10, y=10, w=40, h=16)


def box(text, x, y, w=30, h=10, c=0.9):
    return TextBox(text, x, y, w, h, c)


def test_rows_keep_confident_words_on_the_frame_in_reading_order():
    rows = text_rows(
        [box("Save", 60, 50), box("Open", 10, 50), box("faint", 10, 70, c=0.1), box("off", 500, 50)],
        {},
        W,
        H,
    )
    assert [r["title"] for r in rows.values()] == ["Open", "Save"]
    assert list(rows) == [TEXT_ID_BASE, TEXT_ID_BASE + 1]
    assert all(r["source"] == "text" and r["role"] == "text" for r in rows.values())


def test_words_an_element_already_names_are_left_out():
    rows = text_rows([box("Export", 15, 12), box("Export", 60, 60)], {1: BUTTON}, W, H)
    assert [(r["x"], r["y"]) for r in rows.values()] == [(60, 60)]  # the second one sits on no element


def test_rows_are_capped():
    rows = text_rows([box(f"w{i}", 1, 1) for i in range(MAX_TEXT_ROWS + 20)], {}, W, H)
    assert len(rows) == MAX_TEXT_ROWS


def test_cache_reads_each_frame_once():
    class Reader:
        name = "fake"
        calls = 0

        def read(self, jpeg, width, height):
            Reader.calls += 1
            return [box("Go", 5, 5)]

    c = TextCache(Reader())
    c.rows(b"x", 3, W, H, {}, "t1")
    c.rows(b"x", 3, W, H, {}, "t1")
    assert Reader.calls == 1
    c.rows(b"x", 4, W, H, {}, "t1")
    assert Reader.calls == 2


def test_a_read_in_flight_is_awaited_and_a_resent_picture_is_not_read_again():
    reader = FakeReader([box("Go", 5, 5)])

    async def run():
        c = TextCache(reader)
        early = asyncio.create_task(c.read(b"pic", 3, W, H, {}, "t1"))
        await asyncio.sleep(0)
        rows = await c.read(b"pic", 3, W, H, {}, "t1")  # the turn finds the early read
        assert reader.calls == 1 and await early == rows and rows
        # The client resent the same picture as a newer frame: same words.
        assert await c.read(b"pic", 4, W, H, {}, "t1") == rows and reader.calls == 1
        await c.read(b"pic", 5, W, H, {}, "t2")  # another table: read again
        await c.read(b"new", 6, W, H, {}, "t2")  # another picture: read again
        assert reader.calls == 3

    asyncio.run(run())


def test_a_failed_early_read_is_tried_again_by_the_turn():
    class Flaky(FakeReader):
        def read(self, jpeg, width, height):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("vision broke")
            return list(self.boxes)

    reader = Flaky([box("Go", 5, 5)])

    async def run():
        c = TextCache(reader)
        with pytest.raises(RuntimeError):
            await c.read(b"pic", 3, W, H, {}, "t1")
        assert await c.read(b"pic", 3, W, H, {}, "t1") and reader.calls == 2

    asyncio.run(run())


def test_a_spoken_request_reads_the_screen_while_the_user_speaks(monkeypatch):
    import array
    import math

    from skydive.gateway.session import HEADER
    from skydive.models.providers.fake import FakeProvider

    reader = FakeReader([box("Archive", 40, 60)])
    planner = FakeProvider(script=["press #1001\n", 'done "archived"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("skydive.agent.planner.shared_reader", lambda setting="auto": reader)
    voiced = array.array("h", (int(8000 * math.sin(i / 8)) for i in range(24000 // 2))).tobytes()

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(BUTTON, size=(W, H)))
            await asyncio.sleep(0.05)
            await ws.send(HEADER.pack(2, 0, 1) + voiced)  # the press starts
            async with asyncio.timeout(3):
                while reader.calls == 0:
                    await asyncio.sleep(0.01)
            assert s.tasks.list() == []  # read before any task exists
            await send(ws, "input.audio.end")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 55 65 left"
            assert reader.calls == 1  # the turn used the words read during the press
            assert '#1001 text "Archive"' in planner.calls[0]["messages"][1].content

    asyncio.run(run())


def test_no_early_read_for_a_full_table_or_without_a_reader(monkeypatch):
    import array
    import math

    from skydive.gateway.session import HEADER

    reader = FakeReader([box("Archive", 40, 60)])
    monkeypatch.setattr("skydive.agent.planner.shared_reader", lambda setting="auto": reader)
    voiced = array.array("h", (int(8000 * math.sin(i / 8)) for i in range(2400))).tobytes()
    els = [dict(BUTTON, n=i, title=f"B{i}", x=i, y=1, w=2, h=2) for i in range(1, 12)]

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(*els, size=(W, H)))
            await asyncio.sleep(0.05)
            await ws.send(HEADER.pack(2, 0, 1) + voiced)
            await asyncio.sleep(0.1)
            assert reader.calls == 0 and not s.text_reads
        async with client(decider="fake", target=None) as (ws, s):  # no target app: no tables, no words
            await ws.send(HEADER.pack(2, 0, 1) + voiced)
            await asyncio.sleep(0.1)
            assert reader.calls == 0 and not s.text_reads

    asyncio.run(run())


def table_with_text(rows):
    return parse_table(payload(BUTTON)).with_text(rows)


def test_press_on_a_text_row_is_a_pixel_click_with_its_words():
    t = table_with_text({1001: dict(role="text", title="Archive", x=40, y=60, w=30, h=10, source="text")})
    (cmd,) = LineParser(width=W, height=H, elements=t).feed("press #1001\n")
    assert isinstance(cmd, Command) and cmd.verb == "click"
    assert (cmd.args["x"], cmd.args["y"], cmd.args["screen_text"]) == (55, 65, "Archive")
    assert cmd.raw == "click 55 65 left" and cmd.as_written == "press #1001"
    assert "element" not in cmd.args and "table" not in cmd.args  # never sent to the client as an id


def test_text_row_click_is_in_frame_pixels_on_the_grid_too():
    t = table_with_text({1001: dict(role="text", title="Archive", x=40, y=60, w=30, h=10, source="text")})
    (cmd,) = LineParser(width=W, height=H, space="norm1000", elements=t).feed("press #1001\n")
    assert (cmd.args["x"], cmd.args["y"]) == (55, 65)


def test_type_focus_and_drawing_on_a_text_row_are_refused_and_point_points():
    t = table_with_text({1001: dict(role="text", title="Name", x=40, y=60, w=30, h=10, source="text")})
    p = LineParser(width=W, height=H, elements=t)
    typed, focused, pointed = p.feed('type #1001 "x"\nfocus #1001\npoint #1001\n')
    assert isinstance(typed, Rejected) and "text read from the screen" in typed.reason
    assert isinstance(focused, Rejected)
    assert pointed.verb == "point_at" and (pointed.args["x"], pointed.args["y"]) == (55, 65)


def test_table_lines_list_text_rows_after_the_elements():
    t = table_with_text({1001: dict(role="text", title="Archive", x=40, y=60, w=30, h=10, source="text")})
    assert t.lines()[-1] == '#1001 text "Archive" @55,65' and len(t) == 1


class FakeReader:
    name = "fake"

    def __init__(self, boxes):
        self.boxes = boxes
        self.calls = 0

    def read(self, jpeg, width, height):
        self.calls += 1
        if isinstance(self.boxes, Exception):
            raise self.boxes
        return list(self.boxes)


def run_task(monkeypatch, reader, script, *, elements=(BUTTON,), decider="fake", mode="background", ack=True):
    from skydive.models.providers.fake import FakeProvider

    planner = FakeProvider(script=script)
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    monkeypatch.setattr("skydive.agent.planner.shared_reader", lambda setting="auto": reader)
    seen: list[dict] = []

    async def run():
        async with client(decider=decider, mode=mode) as (ws, s):
            await send(ws, "ax.elements", **payload(*elements, size=(W, H)))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="archive it")
            while True:
                ev = await until(ws, "computer.commands") if ack else None
                if ev is None:
                    break
                c = ev["cmds"][0]
                seen.append(c)
                await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                if c["line"].startswith("done"):
                    break
            return planner.calls

    return asyncio.run(run()), seen


def test_thin_table_gets_screen_text_and_press_clicks_the_words(monkeypatch):
    reader = FakeReader([box("Archive", 40, 60)])
    calls, seen = run_task(monkeypatch, reader, ["press #1001\n", 'done "archived"\n'])
    ctx = calls[0]["messages"][1].content
    assert '#1001 text "Archive" @55,65' in ctx and "words read from the screen" in ctx
    assert seen[0]["line"] == "click 55 65 left" and "element" not in seen[0]
    assert reader.calls >= 1


def test_a_full_table_skips_text_recognition(monkeypatch):
    reader = FakeReader([box("Archive", 40, 60)])
    els = [dict(BUTTON, n=i, title=f"B{i}", x=i, y=1, w=2, h=2) for i in range(1, 12)]
    calls, _ = run_task(monkeypatch, reader, ['done "ok"\n'], elements=els)
    assert reader.calls == 0 and "#1001" not in calls[0]["messages"][1].content


def test_a_failed_read_leaves_the_turn_alone(monkeypatch):
    calls, seen = run_task(monkeypatch, FakeReader(RuntimeError("vision broke")), ['done "ok"\n'])
    assert seen[-1]["line"].startswith("done") and "#1001" not in calls[0]["messages"][1].content


def test_a_text_click_with_no_model_watching_asks_in_background(monkeypatch):
    """D-012: a click no model sees is blind; words from the screen do not change that."""
    from skydive.models.providers.fake import FakeProvider

    planner = FakeProvider(script=["press #1001\n", 'done "x"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    monkeypatch.setattr(
        "skydive.agent.planner.shared_reader", lambda setting="auto": FakeReader([box("Archive", 40, 60)])
    )

    async def run():
        async with client(decider="local") as (ws, s):
            await send(ws, "ax.elements", **payload(BUTTON, size=(W, H)))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="archive it")
            req = await until(ws, "confirm.request")
            assert "click 55 65" in req["summary"]

    asyncio.run(run())


def test_risky_screen_text_asks_and_is_named_as_app_text(monkeypatch):
    from skydive.models.providers.fake import FakeProvider

    planner = FakeProvider(script=["press #1001\n", 'done "x"\n'])
    monkeypatch.setattr("skydive.gateway.session.get_provider", lambda *_: planner)
    monkeypatch.setattr(
        "skydive.agent.planner.shared_reader", lambda setting="auto": FakeReader([box("Delete account", 40, 60)])
    )

    async def run():
        async with client(decider="fake") as (ws, s):
            await send(ws, "ax.elements", **payload(BUTTON, size=(W, H)))
            await asyncio.sleep(0.05)
            await send(ws, "input.text.append", text="tidy up")
            req = await until(ws, "confirm.request")
            assert "Delete account" in req["summary"] and "the app labels it" in req["summary"]

    asyncio.run(run())


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision runs on macOS only")
def test_vision_reads_words_on_a_real_frame():
    from skydive.perception.ocr import make_reader

    reader = make_reader("auto")
    assert reader is not None
    im = Image.new("RGB", (640, 240), "white")
    ImageDraw.Draw(im).text((40, 40), "Export", fill="black", font=ImageFont.load_default(size=28))
    out = BytesIO()
    im.save(out, "JPEG", quality=90)
    boxes = reader.read(out.getvalue(), 640, 240)
    hit = next(b for b in boxes if b.text == "Export")
    assert 30 <= hit.x <= 50 and 35 <= hit.y <= 55 and hit.w > 40


def test_off_means_no_reader():
    from skydive.perception.ocr import make_reader

    assert make_reader("off") is None
