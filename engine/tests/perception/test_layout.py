"""T7.5: every display in one frame (#126): metadata checked, displays named
in the prompt, staleness judged per display."""

from __future__ import annotations

import asyncio

import pytest
from test_elements import client
from test_server import frame, send, until

from skydive.agent.prompts import build_context
from skydive.control.grammar import parse_line
from skydive.perception.layout import LayoutError, checked_displays, display_at, displays_line, elsewhere, touched
from skydive.system.types import Frame

LAPTOP = {"id": 1, "rect": [0, 75, 1128, 732], "pointer": True}
MONITOR = {"id": 2, "rect": [1128, 0, 1432, 806]}


def test_displays_are_checked():
    got = checked_displays([LAPTOP, MONITOR], 2560, 807)
    assert got == [LAPTOP, dict(MONITOR, pointer=False)]


@pytest.mark.parametrize(
    "bad",
    [
        [],
        "x",
        [{"id": 1}],
        [{"id": 1, "rect": [0, 0, 10]}],
        [{"id": 1, "rect": [0, 0, 0, 10]}],
        [{"id": -1, "rect": [0, 0, 1, 1]}],
        [{"id": 1, "rect": [0, 0, 1, 1]}, {"id": 1, "rect": [1, 0, 1, 1]}],
        [{"id": 1, "rect": [0, 0, 3000, 10]}],  # outside the frame
        [{"id": 1, "rect": [0, 0, 1, 1], "name": "Studio Display"}],
        [{"id": 1, "rect": [0, 0, 1, 1], "pointer": "yes"}],
        [{"id": i, "rect": [i, 0, 1, 1]} for i in range(17)],
    ],
)
def test_malformed_displays_are_refused(bad):
    with pytest.raises(ValueError):
        checked_displays(bad, 2560, 807)


@pytest.mark.parametrize(
    ("bad", "display", "region", "why"),
    [
        ([LAPTOP, dict(MONITOR, rect=[1000, 0, 1432, 806])], None, None, "overlap"),
        ([dict(MONITOR, rect=[0, 0, 2560, 807]), dict(LAPTOP, rect=[100, 100, 50, 50])], None, None, "overlap"),
        ([LAPTOP, dict(MONITOR, pointer=True)], None, None, "pointer"),
        ([LAPTOP, MONITOR], 9, None, "pointer"),  # the pointer's display is not in the picture
        ([LAPTOP, MONITOR], 2, None, "pointer"),  # display names one, the flag the other
        ([dict(LAPTOP, rect=[0, 75, -1128, 732]), MONITOR], None, None, "size"),
        ([dict(LAPTOP, rect=[0, 75, 1128, 0]), MONITOR], None, None, "size"),
        ([dict(LAPTOP, rect=[-5, 75, 1128, 732])], None, None, "outside"),
        ([LAPTOP, dict(MONITOR, rect=[1128, 0, 1433, 806])], None, None, "outside"),
        ([LAPTOP, MONITOR], None, [0, -100, 0, 1082], "region"),
        ([LAPTOP, MONITOR], None, [0, -100, 3432], "region"),
        ([LAPTOP, MONITOR], None, [0, float("nan"), 3432, 1082], "region"),
        ([{"id": i, "rect": [i, 0, 1, 1]} for i in range(17)], None, None, "16"),
    ],
)
def test_a_broken_layout_is_refused_in_plain_words(bad, display, region, why):
    with pytest.raises(LayoutError, match=why):
        checked_displays(bad, 2560, 807, display=display, region=region)


def test_what_the_spec_allows_is_kept():
    # Gaps between displays, a negative origin in global points, the pointer
    # on neither display (it sits in a gap), and the one-pixel sliver the Mac
    # app's rounding leaves between neighbours (DisplayLayout.of).
    gap = [dict(LAPTOP, pointer=False), dict(MONITOR, rect=[1200, 0, 1360, 806])]
    assert checked_displays(gap, 2560, 807, display=1, region=[-1512, -300, 3432, 1082]) == [
        dict(LAPTOP, pointer=False),
        dict(MONITOR, rect=[1200, 0, 1360, 806], pointer=False),
    ]
    sliver = [
        {"id": 1, "rect": [0, 0, 986, 616]},
        {"id": 2, "rect": [986, 0, 987, 616]},
        {"id": 3, "rect": [1972, 0, 986, 616]},  # one pixel over display 2's right edge
    ]
    assert len(checked_displays(sliver, 2958, 616, display=3)) == 3
    assert checked_displays([LAPTOP, MONITOR], 2560, 807, display=1, region=[0, -100, 3432, 1082])


def test_points_and_changes_find_their_display():
    ds = [LAPTOP, MONITOR]
    assert display_at(ds, 10, 100) == 1 and display_at(ds, 1500, 10) == 2 and display_at(ds, 10, 10) is None
    assert touched(ds, [1100, 100, 100, 10]) == {1, 2}


def test_the_prompt_names_the_displays_in_the_models_space():
    line = displays_line([LAPTOP, MONITOR], grid=False, width=2560, height=807)
    assert "all 2 displays" in line and "display 1 from 0,75 to 1127,806 (the pointer is here)" in line
    assert "display 2 from 1128,0 to 2559,805" in line
    grid = displays_line([LAPTOP, MONITOR], grid=True, width=2560, height=807)
    assert "display 2 from 441,0 to 1000,998" in grid


def test_build_context_carries_the_line_only_with_two_or_more_displays():
    f = Frame(b"", 2560, 807, 0.0, meta={"displays": [LAPTOP, MONITOR]})
    ctx = build_context(task="t", frame=f, turn=1, max_turns=5, held="none", confirmed=[], feedback=[])
    assert "all 2 displays" in ctx
    one = Frame(b"", 1128, 732, 0.0, meta={"displays": [dict(LAPTOP, rect=[0, 0, 1128, 732])]})
    assert "displays" not in build_context(
        task="t", frame=one, turn=1, max_turns=5, held="none", confirmed=[], feedback=[]
    )


def test_a_change_on_another_display_does_not_stale_the_plan():
    ds = [LAPTOP, MONITOR]
    on_monitor = [1500, 100, 50, 50]
    assert elsewhere(ds, on_monitor, [(100, 300)])  # lines aim at the laptop
    assert not elsewhere(ds, on_monitor, [(1600, 300)])  # one aims at the monitor
    assert not elsewhere(ds, on_monitor, [])  # no line yet: any change counts
    assert not elsewhere([LAPTOP], on_monitor, [(100, 300)])  # one display: nothing to tell apart
    assert not elsewhere(ds, None, [(100, 300)])  # unknown change


def test_the_planner_aims_pointer_lines_and_keys_land_anywhere():
    from skydive.agent.planner import Planner

    p = Planner.__new__(Planner)
    p._turn_points, p._turn_anywhere = [], False
    for line in ("click 100 300", "drag 10 400 1600 300", 'say "hi"'):
        p._aim(parse_line(line, width=2560, height=807))
    assert p._turn_points == [(100, 300), (10, 400), (1600, 300)] and not p._turn_anywhere
    p._aim(parse_line('type "x"', width=2560, height=807))
    assert p._turn_anywhere


def test_the_session_keeps_checked_displays_and_refuses_bad_ones():
    async def run():
        async with client() as (ws, s):
            await ws.send(frame(18, "red"))
            await send(
                ws,
                "media.frame.meta",
                seq=18,
                displays=[dict(LAPTOP, rect=[0, 0, 60, 96]), dict(MONITOR, rect=[60, 0, 68, 96])],
            )
            await asyncio.sleep(0.05)
            assert [d["id"] for d in s.ring.newest().meta["displays"]] == [1, 2]
            await send(ws, "media.frame.meta", seq=18, displays=[{"id": 1, "rect": [0, 0, 999, 1]}])
            err = await until(ws, "error")
            assert err["code"] == "bad_event"

    asyncio.run(run())
