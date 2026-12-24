"""perception/rebase.py: when a pixel line may go out with a newer frame.

The box around the point (96 frame px, the client's 48 px radius) must look
the same in both frames, on the same layout. JPEG noise passes; a dropdown,
a changed word, a ticked checkbox, the pointer or a caret do not. Element lines and
lines without a screen point are never rebased.
"""

from __future__ import annotations

import time
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

# The conftest imports skydive.system.telemetry, which fails when it is the
# first of the package to load (policy -> gate -> audit -> telemetry).
import skydive.policy  # noqa: F401
from skydive.control.grammar import parse_line
from skydive.perception import rebase
from skydive.perception.elements import ElementTable
from skydive.system.types import Frame

W, H = 640, 400


def frame(draw=None, size=(W, H), quality=70, **meta) -> Frame:
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    d.rectangle((40, 20, 420, 50), fill="lightgray", outline="black")
    d.text((60, 28), "Search Amazon", fill="black")
    if draw:
        draw(d)
    buf = BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return Frame(buf.getvalue(), size[0], size[1], 0.0, meta={"display": 1, **meta})


def carousel(color):
    return lambda d: d.rectangle((60, 250, 600, 380), fill=color)


CLICK = parse_line("click 200 35", width=W, height=H)


def test_a_change_far_from_the_point_keeps_the_region_the_same():
    assert rebase.region_unchanged(frame(carousel("red")), frame(carousel("blue")), rebase.line_points(CLICK))


def test_jpeg_noise_still_counts_as_the_same():
    assert rebase.region_unchanged(frame(), frame(quality=90), [(200, 35)])


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.rectangle((40, 50, 420, 160), fill="navy"),  # a suggestion list opened
        lambda d: d.text((60, 28), "Search Amazon Fresh", fill="black"),  # the label changed
        lambda d: d.rectangle((190, 28, 202, 40), fill="black"),  # a checkbox was ticked
        lambda d: d.polygon([(200, 35), (200, 54), (205, 49), (209, 57), (212, 56), (208, 48), (214, 48)], "black"),
        lambda d: d.line((170, 26, 170, 44), fill="black", width=2),  # a caret: unsure, so not sent
    ],
)
def test_a_change_near_the_point_is_a_change(change):
    assert not rebase.region_unchanged(frame(), frame(change), [(200, 35)])


def test_never_across_a_size_display_scale_region_or_window_change():
    base = frame()
    assert not rebase.region_unchanged(base, frame(size=(W // 2, H // 2)), [(100, 30)])
    for key, value in (("display", 2), ("scale", 2.0), ("region", [0, 0, 10, 10]), ("windows", [{"id": 3}])):
        other = frame(**{key: value})
        assert not rebase.same_layout(base, other), key
        assert not rebase.region_unchanged(base, other, [(200, 35)]), key


def test_a_point_off_the_frame_or_a_broken_picture_is_a_change():
    assert not rebase.region_unchanged(frame(), frame(carousel("red")), [(W + 5, 35)])
    broken = Frame(b"not a jpeg", W, H, 0.0, meta={"display": 1})
    assert not rebase.region_unchanged(frame(), broken, [(200, 35)])
    assert not rebase.region_unchanged(frame(), frame(), [])


def test_which_lines_are_rebased_and_where():
    assert rebase.line_points(CLICK) == [(200, 35)]
    assert rebase.line_points(parse_line("drag 10 20 300 40", width=W, height=H)) == [(10, 20), (300, 40)]
    assert rebase.line_points(parse_line("scroll 100 200 0 -3", width=W, height=H)) == [(100, 200)]
    for line in ('type "white socks"', "press return", "copy 0 0 50 50", "inspect 0 0 50 50", "wait 100"):
        assert rebase.line_points(parse_line(line, width=W, height=H)) == [], line


def test_element_lines_are_never_rebased():
    el = {"role": "AXSearchField", "title": "Search", "x": 40, "y": 20, "w": 380, "h": 30}
    cmd = parse_line("click #1", width=W, height=H, elements=ElementTable("t1", 1, W, H, {1: el}))
    assert cmd.verb.startswith("el_") and rebase.line_points(cmd) == []


def test_the_clients_changed_rectangle_rule():
    pts = [(200, 35)]
    assert rebase.changed_near(Frame(b"", W, H, 0.0, meta={}), pts)  # unknown: changed
    assert not rebase.changed_near(Frame(b"", W, H, 0.0, meta={"changed_rect": []}), pts)  # a heartbeat
    assert rebase.changed_near(Frame(b"", W, H, 0.0, meta={"changed_rect": [0, 60, W, 340]}), pts)
    assert not rebase.changed_near(Frame(b"", W, H, 0.0, meta={"changed_rect": [60, 250, 540, 130]}), pts)


def test_the_comparison_is_fast():
    a, b = frame(carousel("red"), size=(1280, 800)), frame(carousel("blue"), size=(1280, 800))
    t0 = time.perf_counter()
    for _ in range(10):
        rebase.region_unchanged(a, b, [(200, 35), (600, 300)])
    assert (time.perf_counter() - t0) / 10 < 0.1
