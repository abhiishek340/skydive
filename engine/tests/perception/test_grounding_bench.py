"""T7.6: the offline grounding benchmark (tools/bench/grounding.py). Its
ranking numbers are deterministic for a seed and are recorded in
docs/project/progress.md; a ranking change that moves them fails here until
the new numbers are recorded. The Vision parts run only on a Mac and are
recorded from real runs, not pinned."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "tools" / "bench" / "grounding.py"
pytestmark = pytest.mark.skipif(not SCRIPT.exists(), reason="needs tools/bench/grounding.py")

# Recorded 2026-12-22 (P-13, related words), seed 1, 400 cases: recall within
# the budget, (client order cut at the budget, ranked). Before P-13 the ranked
# recall at budget 20 was 0.953 in both layouts.
RECORDED = {
    "toolbar": {20: (0.743, 1.0), 40: (0.915, 1.0), 80: (0.99, 1.0)},
    "viewer": {20: (0.268, 1.0), 40: (0.338, 1.0), 80: (0.395, 1.0)},
}


@pytest.fixture(scope="module")
def bench():
    spec = importlib.util.spec_from_file_location("grounding_bench", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["grounding_bench"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("layout", ["toolbar", "viewer"])
def test_recorded_ranking_numbers_still_hold(bench, layout):
    got = bench.run_ranking(1, 400, [20, 40, 80], layout)["budgets"]
    assert {b: (v["client_order_recall"], v["ranked_recall"]) for b, v in got.items()} == RECORDED[layout]


def test_tables_are_the_clients_size_and_on_the_frame(bench):
    import random

    from skydive.perception.elements import parse_table

    for layout in ("toolbar", "viewer"):
        rows = bench.mail_table(random.Random(3), layout=layout)
        t = parse_table(
            dict(table="t", frame_seq=1, frame=[1280, 1000], elements=[dict(r, n=n) for n, r in rows.items()])
        )
        assert len(rows) == 150 and len(t) == 150  # none dropped as off-frame


def test_never_touch_leaks_nothing_even_without_a_reader(bench):
    r = bench.run_never_touch(None)
    assert r["lit_share_inside"] == 0.0
