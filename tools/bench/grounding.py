"""Offline grounding benchmark for M7 (T7.6): what each perception change does.

    .venv/bin/python tools/bench/grounding.py                       # everything, seed 1
    .venv/bin/python tools/bench/grounding.py --fixture-app macos/.build/debug/FixtureApp --json out.json

No model, no network, no screen capture. Four parts:

  ranking      Element ranking (T7.1) on seeded synthetic tables shaped like
               a mail client's (150 rows, the client's cap). For each case,
               is the row the request needs among the rows the prompt
               carries, and where: the client's order cut at the budget
               (what a plain cap would do) against the ranked rows. A quarter
               of the requests name the row with another word ("remove" for
               Delete) on purpose: ranking helps those only through its small
               table of related control words (P-13).
  ocr          Text recognition (T7.3, Apple Vision on this Mac) on FixtureApp
               rendered by its own --render mode (the real SwiftUI view,
               light and dark, at 2x and at 1x) and on synthetic labels from
               10 to 24 px: share of the expected labels read, and time per
               frame.
  marks        Set-of-mark legibility (T7.2): numbers drawn on FixtureApp's
               controls, read back by Vision at their badges, per badge size.
               Vision is a conservative stand-in for a vision model, not one.
  never_touch  A never-touch window's leak after the CLI capture's black-out
               (T7.4): lit pixels and words Vision still reads inside it.

The all-displays stale check (T7.5) is pure logic and is covered by tests.
Every number this prints comes from running it; nothing is estimated.
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "engine"))

from skydive.perception.backends import black_out  # noqa: E402
from skydive.perception.marks import badge_size, draw_marks  # noqa: E402
from skydive.perception.ranking import rank, rank_texts  # noqa: E402
from skydive.system.types import DisplayGeometry  # noqa: E402

# ------------------------------------------------------------------ ranking
TOOLBAR = ["Reply", "Reply All", "Forward", "Archive", "Delete", "Junk", "Flag", "Mark as Unread", "Move", "Print"]
SIDEBAR = ["Inbox", "Drafts", "Sent", "Archive Mailbox", "Trash", "Junk Mailbox", "Flagged", "VIP", "Notes", "Outbox"]
SENDERS = [
    "Alex Kim",
    "Billing",
    "Calendar",
    "Dana Ortiz",
    "Example Bank",
    "Facilities",
    "GitHub",
    "HR Team",
    "Jamie Lee",
]
SUBJECTS = [
    "Invoice for November",
    "Team lunch on Friday",
    "Your order has shipped",
    "Quarterly report draft",
    "Password reset request",
    "Weekly status update",
    "Conference travel plans",
    "Re: budget questions",
    "Welcome aboard",
    "Server maintenance window",
]
# (request, the row it needs, how the request names it)
TASKS = [
    ("archive this email", "Archive", "same word"),
    ("reply to this message", "Reply", "same word"),
    ("forward it to Dana", "Forward", "same word"),
    ("flag this one", "Flag", "same word"),
    ("print this email", "Print", "same word"),
    ("open the drafts folder", "Drafts", "inflected"),
    ("show me what I sent", "Sent", "same word"),
    ("go to the flagged mail", "Flagged", "same word"),
    ("mark it unread", "Mark as Unread", "same word"),
    ('open "Weekly status update"', "Weekly status update", "quoted"),
    ('click "Invoice for November"', "Invoice for November", "quoted"),
    ("open the invoise email", "Invoice for November", "typo in request"),
    ("archived it please", "Archive", "inflected"),
    ("remove this message", "Delete", "other word"),
    ("put it in the bin", "Trash", "other word"),
    ("answer the sender", "Reply", "other word"),
    ("this is spam", "Junk", "other word"),
]


WINDOW_TOOLBAR = ["New Message", "Get Mail", "Filter", "Search"]
BODY = ["Hi team,", "Please see the attached file.", "Thanks,", "View in browser", "Unsubscribe", "Download attachment"]


def mail_table(rng: random.Random, n: int = 150, layout: str = "viewer") -> dict[int, dict]:
    """A mail window's table in accessibility-tree order, as the client sends
    it (actionable rows first, then tree order). Rects are on a 1280x1000
    frame. `layout`:
      toolbar  the message actions (Reply, Archive, Delete...) are in the
               window toolbar, first in the tree (as in Apple Mail)
      viewer   they are in the message viewer, after the message list in the
               tree (as in many web and Electron mail clients)"""
    rows: list[dict] = []
    for i, t in enumerate(WINDOW_TOOLBAR):
        rows.append({"role": "AXButton", "title": t, "x": 220 + i * 90, "y": 12, "w": 80, "h": 24})
    if layout == "toolbar":
        for i, t in enumerate(TOOLBAR):
            rows.append({"role": "AXButton", "title": t, "x": 580 + i * 68, "y": 12, "w": 60, "h": 24})
    for i, t in enumerate(SIDEBAR):
        rows.append({"role": "AXRow", "title": t, "x": 10, "y": 60 + i * 28, "w": 170, "h": 24})
    viewer = (
        [
            {"role": "AXButton", "title": t, "x": 830 + (i % 5) * 88, "y": 60 + (i // 5) * 30, "w": 80, "h": 24}
            for i, t in enumerate(TOOLBAR)
        ]
        if layout == "viewer"
        else []
    )
    head = len(rows)
    body_rows: list[dict] = []
    while len(rows) + len(viewer) + len(body_rows) < n:
        if len(body_rows) < len(BODY) * 3 and rng.random() < 0.25:
            t = rng.choice(BODY)
            body_rows.append(
                {
                    "role": "AXStaticText" if "," in t or "." in t else "AXLink",
                    "title": t,
                    "x": 840,
                    "y": 160 + (len(body_rows) * 24) % 800,
                    "w": 400,
                    "h": 18,
                }
            )
            continue
        row_y = 60 + ((len(rows) - head) // 2) * 22
        if row_y > 970:
            body_rows.append(
                {
                    "role": "AXStaticText",
                    "title": rng.choice(BODY),
                    "x": 840,
                    "y": 160 + (len(body_rows) * 24) % 800,
                    "w": 400,
                    "h": 18,
                }
            )
            continue
        rows.append({"role": "AXCell", "title": rng.choice(SENDERS), "x": 200, "y": row_y, "w": 160, "h": 20})
        rows.append({"role": "AXCell", "title": rng.choice(SUBJECTS), "x": 370, "y": row_y, "w": 440, "h": 20})
    rows = (rows + viewer + body_rows)[:n]
    return {i + 1: r for i, r in enumerate(rows)}


def run_ranking(seed: int, cases: int, budgets: list[int], layout: str = "viewer") -> dict:
    rng = random.Random(seed)
    out: dict = {"layout": layout, "cases": cases, "rows": 150, "budgets": {}}
    per_kind: dict[str, dict] = {}
    samples = []
    for _ in range(cases):
        table = mail_table(rng, layout=layout)
        request, target, kind = rng.choice(TASKS)
        ids = [n for n, r in table.items() if r["title"] == target]
        if not ids:  # the subject was not drawn into this table: put it in
            n = rng.choice(list(table))
            table[n] = dict(table[n], title=target)
            ids = [n]
        samples.append((table, request, set(ids), kind))
    for budget in budgets:
        base_hits = rank_hits = 0
        base_pos, rank_pos = [], []
        for table, request, ids, kind in samples:
            order = list(table)
            base = order[:budget]
            ranked = rank(table, rank_texts(request), budget=budget).shown
            bh, rh = bool(ids & set(base)), bool(ids & set(ranked))
            base_hits += bh
            rank_hits += rh
            if bh:
                base_pos.append(min(base.index(i) for i in ids if i in base) + 1)
            if rh:
                rank_pos.append(min(ranked.index(i) for i in ids if i in ranked) + 1)
            k = per_kind.setdefault(kind, {}).setdefault(budget, [0, 0, 0])
            k[0] += 1
            k[1] += bh
            k[2] += rh
        out["budgets"][budget] = {
            "client_order_recall": round(base_hits / cases, 3),
            "ranked_recall": round(rank_hits / cases, 3),
            "client_order_median_position": statistics.median(base_pos) if base_pos else None,
            "ranked_median_position": statistics.median(rank_pos) if rank_pos else None,
        }
    out["by_kind"] = {
        kind: {
            b: {"cases": v[0], "client_order_recall": round(v[1] / v[0], 3), "ranked_recall": round(v[2] / v[0], 3)}
            for b, v in d.items()
        }
        for kind, d in sorted(per_kind.items())
    }
    return out


# ---------------------------------------------------------------------- ocr
FIXTURE_LABELS = [
    "Fixture",
    "invoice",
    "Search",
    "Results for invoice",
    "invoice result 1",
    "invoice result 2",
    "invoice result 3",
    "Nothing opened",
    "Send",
    "Not sent",
]


def to_jpeg(im: Image.Image, quality: int = 70) -> bytes:
    out = BytesIO()
    im.convert("RGB").save(out, "JPEG", quality=quality)
    return out.getvalue()


def fixture_frames(app: Path | None) -> dict[str, Image.Image]:
    if app is None or not app.exists():
        return {}
    frames = {}
    with tempfile.TemporaryDirectory() as tmp:
        for theme in ("light", "dark"):
            path = Path(tmp) / f"{theme}.png"
            args = [str(app), "--render", str(path)] + (["--dark"] if theme == "dark" else [])
            subprocess.run(args, check=True, timeout=60, capture_output=True)
            with Image.open(path) as im:
                full = im.convert("RGB")
            frames[f"fixture-{theme}-2x"] = full
            frames[f"fixture-{theme}-1x"] = full.resize((full.width // 2, full.height // 2), Image.LANCZOS)
    return frames


def norm(s: str) -> str:
    return " ".join(s.lower().split())


def run_ocr(reader, frames: dict[str, Image.Image], seed: int) -> dict:
    out: dict = {"fixture": {}, "synthetic": {}}
    for name, im in frames.items():
        jpeg = to_jpeg(im)
        t0 = time.perf_counter()
        boxes = reader.read(jpeg, im.width, im.height)
        ms = (time.perf_counter() - t0) * 1000
        got = {norm(b.text) for b in boxes}
        read = [lbl for lbl in FIXTURE_LABELS if norm(lbl) in got]
        out["fixture"][name] = {
            "size": [im.width, im.height],
            "labels": len(FIXTURE_LABELS),
            "read": len(read),
            "missed": [lbl for lbl in FIXTURE_LABELS if lbl not in read],
            "ms": round(ms, 1),
        }
    rng = random.Random(seed)
    words = [
        "Export",
        "Cancel",
        "Save as PDF",
        "Share",
        "Settings",
        "Rename",
        "Duplicate",
        "Open Recent",
        "Undo",
        "Help",
    ]
    for px in (10, 12, 14, 18, 24):
        hits = total = 0
        ms_all = []
        for theme in ("light", "dark"):
            bg, fg = ((236, 236, 236), (30, 30, 30)) if theme == "light" else ((40, 40, 42), (225, 225, 225))
            im = Image.new("RGB", (1280, 800), bg)
            d = ImageDraw.Draw(im)
            font = ImageFont.load_default(size=px)
            placed = []
            for i, w in enumerate(rng.sample(words, len(words))):
                x, y = 60 + (i % 3) * 400, 80 + (i // 3) * 160
                d.text((x, y), w, fill=fg, font=font)
                placed.append(w)
            jpeg = to_jpeg(im)
            t0 = time.perf_counter()
            boxes = reader.read(jpeg, im.width, im.height)
            ms_all.append((time.perf_counter() - t0) * 1000)
            got = {norm(b.text) for b in boxes}
            hits += sum(norm(w) in got for w in placed)
            total += len(placed)
        out["synthetic"][f"{px}px"] = {
            "labels": total,
            "read": hits,
            "ms_per_1280x800": round(statistics.mean(ms_all), 1),
        }
    return out


# -------------------------------------------------------------------- marks
def run_marks(reader, frames: dict[str, Image.Image]) -> dict:
    out: dict = {}
    for name, im in frames.items():
        jpeg = to_jpeg(im)
        boxes = [b for b in reader.read(jpeg, im.width, im.height) if b.w > 4 and b.h > 4]
        rows = [(i, {"x": b.x, "y": b.y, "w": b.w, "h": b.h}) for i, b in enumerate(boxes, 1)]
        if not rows:
            continue
        sizes = sorted({badge_size(im.height), 14, 18, 22})
        out[name] = {"marks": len(rows)}
        for size in sizes:
            placed: list = []
            marked = draw_marks(jpeg, rows, size=size, placed=placed)
            with Image.open(BytesIO(marked)) as m:
                w, h = m.size
            seen = reader.read(marked, w, h)
            read = 0
            for n, (x0, y0, x1, y1) in placed:
                for b in seen:
                    cx, cy = b.x + b.w / 2, b.y + b.h / 2
                    if b.text.strip() == str(n) and x0 - 2 <= cx <= x1 + 2 and y0 - 2 <= cy <= y1 + 2:
                        read += 1
                        break
            out[name][f"{size}px" + (" (default)" if size == badge_size(im.height) else "")] = round(
                read / len(rows), 3
            )
    return out


# -------------------------------------------------------------- never touch
def run_never_touch(reader) -> dict:
    im = Image.new("RGB", (1280, 800), (236, 236, 236))
    d = ImageDraw.Draw(im)
    secret = (700, 200, 460, 300)  # x, y, w, h in frame pixels (= points at scale 1)
    d.rectangle((secret[0], secret[1], secret[0] + secret[2], secret[1] + secret[3]), fill=(255, 255, 255))
    font = ImageFont.load_default(size=22)
    for i, line in enumerate(["Example Bank", "Account 4417 0000", "Balance 1,234.56", "Transfer"]):
        d.text((secret[0] + 30, secret[1] + 30 + i * 60), line, fill=(20, 20, 20), font=font)
    d.text((60, 80), "Notes: buy milk", fill=(20, 20, 20), font=font)
    display = DisplayGeometry(1, 0.0, 0.0, 1280.0, 800.0, 1.0)
    before = reader.read(to_jpeg(im), 1280, 800) if reader else []
    black_out(im, display, [(float(secret[0]), float(secret[1]), float(secret[2]), float(secret[3]))])
    x, y, w, h = secret
    region = im.crop((x, y, x + w, y + h)).convert("L")
    lit = region.point(lambda v: 255 if v > 24 else 0).histogram()[255] / (w * h)
    after = reader.read(to_jpeg(im), 1280, 800) if reader else []

    def inside(b) -> bool:
        cx, cy = b.x + b.w / 2, b.y + b.h / 2
        return x <= cx < x + w and y <= cy < y + h

    return {
        "lit_share_inside": round(lit, 4),
        "words_inside_before": sum(inside(b) for b in before),
        "words_inside_after": sum(inside(b) for b in after),
        "words_outside_after": sum(not inside(b) for b in after),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--cases", type=int, default=400)
    p.add_argument("--fixture-app", type=Path, default=ROOT / "macos/.build/debug/FixtureApp")
    p.add_argument("--json", type=Path)
    args = p.parse_args(argv)

    from skydive.perception.ocr import make_reader

    reader = make_reader("auto")
    result: dict = {
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": platform.python_version(),
        "seed": args.seed,
        "ranking": {
            layout: run_ranking(args.seed, args.cases, [20, 40, 80], layout) for layout in ("toolbar", "viewer")
        },
    }
    frames = fixture_frames(args.fixture_app)
    if reader is None:
        result["ocr"] = result["marks"] = "not run: no text recognizer on this host (Apple Vision needs macOS)"
    else:
        result["ocr"] = run_ocr(reader, frames, args.seed)
        result["marks"] = run_marks(reader, frames) if frames else "not run: FixtureApp not built"
    result["never_touch"] = run_never_touch(reader)
    text = json.dumps(result, indent=2)
    print(text)
    if args.json:
        args.json.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
