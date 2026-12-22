"""skydive bench (capture and provider latency, or Live vs the planner)
and skydive models (a provider's public model list)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from skydive.interfaces.commands.args import config_from_args
from skydive.interfaces.commands.doctor import ping_model
from skydive.policy.redaction import redact


def cmd_bench(args: argparse.Namespace) -> int:
    if args.target == "live" and sys.platform == "win32":
        print("bench live requires the macOS app", file=sys.stderr)
        return 2
    if args.target == "live":
        from skydive.interfaces.live_bench import bench_live

        cfg = config_from_args(args)
        try:
            return asyncio.run(bench_live(args, cfg))
        except KeyboardInterrupt:
            return 130
    from skydive.perception.backends import make_backend
    from skydive.perception.change_gate import encode_jpeg
    from skydive.perception.displays import pick_display

    cfg = config_from_args(args)
    try:
        display = pick_display(cfg.display)
        backend = make_backend(args.capture_backend, cfg.exclude_bundle_ids, never_touch=cfg.never_touch)
    except Exception as exc:
        print(f"capture unavailable: {redact(str(exc))}", file=sys.stderr)
        return 2
    grabs, encs, sizes = [], [], []
    for _ in range(args.n):
        t0 = time.perf_counter()
        img = backend.grab(display, cfg.max_edge)
        t1 = time.perf_counter()
        jpeg = encode_jpeg(img, cfg.jpeg_quality)
        t2 = time.perf_counter()
        grabs.append((t1 - t0) * 1000)
        encs.append((t2 - t1) * 1000)
        sizes.append(len(jpeg))
    med = lambda xs: sorted(xs)[len(xs) // 2]  # noqa: E731
    print(
        f"capture {backend.name}: {img.width}x{img.height}, grab median {med(grabs):.1f} ms, "
        f"jpeg q{cfg.jpeg_quality} median {med(encs):.1f} ms, {med(sizes) // 1024} KB"
    )
    if args.provider:
        for _ in range(args.provider_n):
            _, message = asyncio.run(ping_model(args.provider, cfg))
            print(f"{args.provider}: {message}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    """Public model list of OpenRouter or Vercel AI Gateway, no key sent."""
    from skydive.models import catalog

    cfg = config_from_args(args)
    try:
        cat = catalog.load(args.catalog_vendor, cfg, refresh=args.refresh)
    except (catalog.CatalogError, ValueError) as exc:
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        return 1
    models = cat.filtered(vision=args.vision, tools=args.tools)
    if args.json:
        print(json.dumps(catalog.to_json(cat, models), indent=1))
        return 0
    wants = " and ".join(w for w, on in (("take images", args.vision), ("call tools", args.tools)) if on)
    print(
        f"{cat.vendor} models{' that ' + wants if wants else ''}: {len(models)} of {len(cat.models)} "
        f"(catalog from {cat.date}, {cat.source})"
    )
    for m in models:
        mark = "  tested with SkyDive" if m.tested else ""
        caps = ",".join(c for c, on in (("images", m.vision), ("tools", m.tools)) if on) or "-"
        print(f"  {cat.vendor}:{m.id:<48} {caps:<13}{mark}")
    if not args.vision or not args.tools:
        print(f"SkyDive needs both: skydive models --provider {cat.vendor} --vision --tools")
    return 0
