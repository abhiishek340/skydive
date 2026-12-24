"""Model cost per task and a daily cap (M6, T6.6; P-06).

Prices are never guessed. A model's price comes from, in order:
1. the user's config: `[costs."vendor:model"]` with `input` and `output` in USD
   per million tokens. Specs are compared in one canonical form (`canonical`):
   a price under `claude:x` counts for `anthropic:x`, the name a provider
   reports, and the other way round;
2. the OpenRouter catalog the engine already cached (`skydive models`), whose
   own pricing fields state it (models/catalog.py). Nothing is fetched here;
3. `LISTED_PRICES` below: the default models SkyDive offers, each with the
   vendor pricing page it was copied from and the date it was checked.
Otherwise the price is not listed: tokens are still recorded, the cost is not.
Listed prices are the standard tier with no prompt-cache discount, so a call
that hit a vendor's cache is charged as if it had not.

Every model call that states its tokens goes to the ledger
(data_dir/costs.jsonl, one line per call: day, task, kind, provider, tokens,
USD or null). `kind` is "planner" (a planner turn), "decider" (a structured
decider's question set, run inside a task: `metering` names the task) or
"live" (one Live mode usage report; the task is "<session>:live"). Lines
written before P-06 have no kind: they are planner turns. A task's cost is
the sum of its lines; today's spend is the sum of today's lines. With
`daily_budget_usd` > 0 a new task or Live session is refused once today's
spend reaches it, and also when its model's price is unknown (the cap could
not be kept).

Not metered: the Decisions API (`openai:`, `jev:openrouter:`) and System One
(`jev:`, `nemotron`) deciders, whose replies carry no token counts this code
reads, and speech-to-text. A Live session is checked against the cap when it
starts, not stopped when it crosses it.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from skydive.system.config import Config


class BudgetExceeded(ValueError):
    """A new task would exceed (or cannot be checked against) the daily cap."""


def _windows_locks() -> ModuleType | None:
    try:  # Windows only: a lock for appends from two brains at once
        return importlib.import_module("msvcrt")
    except ImportError:
        return None


_msvcrt = _windows_locks()
_BINARY = getattr(os, "O_BINARY", 0)  # Windows: no \r\n translation
LEDGER_LOCK_WAIT_S = 10.0


def _append_line(path: Path, data: bytes) -> None:
    """Append one whole line, even with two brains writing at once. One
    O_APPEND write keeps lines whole on macOS and Linux; Windows does not
    append atomically across processes, so there the write holds a lock on
    a lock file next to the ledger (as app-notes.json does)."""
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | _BINARY, 0o600)
    try:
        if _msvcrt is None:
            os.write(fd, data)
            return
        lock = os.open(path.with_name(path.name + ".lock"), os.O_CREAT | os.O_RDWR | _BINARY, 0o600)
        try:
            deadline = time.monotonic() + LEDGER_LOCK_WAIT_S
            while True:
                os.lseek(lock, 0, os.SEEK_SET)
                try:
                    _msvcrt.locking(lock, _msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.01)
            try:
                os.lseek(fd, 0, os.SEEK_END)
                os.write(fd, data)
            finally:
                os.lseek(lock, 0, os.SEEK_SET)
                _msvcrt.locking(lock, _msvcrt.LK_UNLCK, 1)
        finally:
            os.close(lock)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Rate:
    input_per_mtok: float
    output_per_mtok: float
    source: str  # "config", "openrouter catalog" or "price list, checked <date>"
    # A long-prompt tier: a call with more than `long_above` input tokens pays
    # the long rates for all its tokens (the vendor prices each request alone).
    long_above: int | None = None
    long_input_per_mtok: float | None = None
    long_output_per_mtok: float | None = None

    def usd(self, input_tokens: int, output_tokens: int) -> float:
        rin, rout = self.input_per_mtok, self.output_per_mtok
        if (
            self.long_above is not None
            and input_tokens > self.long_above
            and self.long_input_per_mtok is not None
            and self.long_output_per_mtok is not None
        ):
            rin, rout = self.long_input_per_mtok, self.long_output_per_mtok
        return (input_tokens * rin + output_tokens * rout) / 1_000_000


@dataclass(frozen=True)
class ListedPrice:
    """A vendor's published standard-tier price, USD per million tokens."""

    input: float
    output: float
    source: str  # the vendor's official pricing page
    checked: str  # the date the page was read, YYYY-MM-DD
    long_above: int | None = None
    long_input: float | None = None
    long_output: float | None = None

    def rate(self) -> Rate:
        return Rate(
            self.input,
            self.output,
            f"price list, checked {self.checked}",
            self.long_above,
            self.long_input,
            self.long_output,
        )


_ANTHROPIC_PRICES = "https://platform.claude.com/docs/en/about-claude/pricing"  # docs.anthropic.com redirects here
_OPENAI_PRICES = "https://developers.openai.com/api/docs/pricing"  # platform.openai.com/docs/pricing redirects here
_GEMINI_PRICES = "https://aistudio.google.com/docs/pricing"  # ai.google.dev/gemini-api/docs/pricing redirects here
_OPENROUTER_PRICES = "https://openrouter.ai/api/v1/models"  # OpenRouter's own catalog, "pricing" fields

# The models SkyDive offers by default (the app's provider list, the config
# defaults, doctor's ping models) and the Claude planners people pick in
# Settings (Sonnet 5.5, Opus 5.5), keyed by canonical spec. Only prices read
# on the vendor's own page; a model whose price could not be read there is
# left out and reads "price not listed". Not listed on purpose: Live models
# (gemini-live, openai-realtime), priced per modality while a Live usage
# report sums its tokens; DeepSeek, priced by time of day (peak and off-peak).
LISTED_PRICES: dict[str, ListedPrice] = {
    # Up to 100,000 prompt tokens; over that, every token of the request pays more.
    "anthropic:claude-haiku-5-5": ListedPrice(
        0.10, 0.50, _ANTHROPIC_PRICES, "2026-12-22", long_above=100_000, long_input=0.50, long_output=2.50
    ),
    # One rate across the whole 1M window: no long-prompt tier.
    "anthropic:claude-sonnet-5-5": ListedPrice(2.00, 10.00, _ANTHROPIC_PRICES, "2026-12-24"),
    "anthropic:claude-opus-5-5": ListedPrice(4.00, 20.00, _ANTHROPIC_PRICES, "2026-12-24"),
    # Short context up to 272,000 input tokens; Long rates above that.
    "openai:gpt-6-luna": ListedPrice(
        0.10, 0.50, _OPENAI_PRICES, "2026-12-22", long_above=272_000, long_input=0.20, long_output=0.75
    ),
    # Paid tier, text / image / video input.
    "gemini:gemini-3.1-flash-lite": ListedPrice(0.25, 1.50, _GEMINI_PRICES, "2026-12-22"),
    "gemini:gemini-3.5-flash-lite": ListedPrice(0.30, 2.50, _GEMINI_PRICES, "2026-12-22"),
    "gemini:gemini-4-neon": ListedPrice(3.00, 15.00, _GEMINI_PRICES, "2026-12-22"),
    "openrouter:google/gemini-3.1-flash-lite": ListedPrice(0.25, 1.50, _OPENROUTER_PRICES, "2026-12-22"),
}
# Vendors that bill a model at the plain Gemini API price of the same name.
_LISTED_AS = {"gemini-computer-use": "gemini"}


def listed_price(spec: str) -> Rate | None:
    """The `LISTED_PRICES` rate of provider `spec`, or None when it is not listed."""
    vendor, _, model = canonical(spec).partition(":")
    row = LISTED_PRICES.get(f"{_LISTED_AS.get(vendor, vendor)}:{model}")
    return row.rate() if row else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


# Vendor aliases the provider registry accepts, to the name the provider
# reports (providers/__init__.py VENDORS and each adapter's `name`).
_VENDOR_NAMES = {
    "claude": "anthropic",
    "google": "gemini",
    "openai-responses": "openai",
    "realtime": "openai-realtime",
    "codex": "chatgpt",
}
_GEMINI_VENDORS = ("gemini", "gemini-live", "gemini-computer-use")


def canonical(spec: str) -> str:
    """`spec` as the provider names itself: "claude:x" -> "anthropic:x",
    "google:models/x" -> "gemini:x", "codex:" -> "chatgpt:default". The cap
    check prices the spec as typed and the ledger prices the provider's name;
    both go through here so one price serves both."""
    vendor, sep, model = spec.partition(":")
    if not sep:
        return spec
    vendor, model = vendor.strip().lower(), model.strip()
    vendor = _VENDOR_NAMES.get(vendor, vendor)
    if vendor in _GEMINI_VENDORS:
        model = model.removeprefix("models/")
    elif vendor == "chatgpt" and model in ("", "default"):
        model = "default"
    return f"{vendor}:{model}"


def price_for(spec: str, config: Config) -> Rate | None:
    """The price of provider `spec` ("vendor:model"), or None when no source states it."""
    spec = canonical(spec)
    row = config.costs.get(spec)
    if row is None:
        # A table set without checked_costs (tests, code) may hold an alias.
        row = next((r for key, r in reversed(config.costs.items()) if canonical(key) == spec), None)
    if isinstance(row, dict):
        rin, rout = _number(row.get("input")), _number(row.get("output"))
        if rin is not None and rout is not None:
            return Rate(rin, rout, "config")
    vendor, _, model = spec.partition(":")
    if vendor == "openrouter" and model:
        from skydive.models import catalog

        cached = catalog._read_cache(catalog.cache_path(config, "openrouter"))
        for m in cached[1] if cached else []:
            if m.id == model and m.input_usd_per_mtok is not None and m.output_usd_per_mtok is not None:
                return Rate(m.input_usd_per_mtok, m.output_usd_per_mtok, "openrouter catalog")
    return listed_price(spec)


def checked_costs(value: Any) -> dict[str, dict[str, float]]:
    """The `[costs]` table: "vendor:model" -> {input, output} USD per million
    tokens, keyed by the canonical spec so a later config layer's alias
    overrides an earlier one's name."""
    if not isinstance(value, dict):
        raise ValueError(f"config 'costs' must be a table of models, got {value!r}")
    out: dict[str, dict[str, float]] = {}
    for spec, row in value.items():
        if not isinstance(spec, str) or ":" not in spec:
            raise ValueError(f"config 'costs' keys are provider specs (vendor:model), got {spec!r}")
        if not isinstance(row, dict) or set(row) != {"input", "output"}:
            raise ValueError(f"config 'costs.\"{spec}\"' needs input and output (USD per million tokens)")
        rin, rout = _number(row["input"]), _number(row["output"])
        if rin is None or rout is None:
            raise ValueError(f"config 'costs.\"{spec}\"' prices must be numbers of at least 0")
        key = canonical(spec)
        if key in out:
            raise ValueError(f"config 'costs' prices {key} twice (as {spec!r} and another name for it)")
        out[key] = {"input": rin, "output": rout}
    return out


class CostMeter:
    """Thread-safe: one brain's sessions share it."""

    def __init__(self, config: Config, path: str | Path, clock: Any = time.time):
        self.config = config
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._clock = clock

    def _day(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self._clock()))

    def turn(
        self,
        task: str | None,
        provider: str,
        input_tokens: int | None,
        output_tokens: int | None,
        *,
        kind: str = "planner",
    ) -> None:
        """`task`: a key unique across runs ("<session>:<task id>"): app sessions
        number their tasks from 1. `kind`: planner, decider or live."""
        if not input_tokens and not output_tokens:
            return
        tin, tout = int(input_tokens or 0), int(output_tokens or 0)
        rate = price_for(provider, self.config)
        row = {
            "t": round(self._clock(), 3),
            "day": self._day(),
            "task": task,
            "kind": kind,
            "provider": provider,
            "input_tokens": tin,
            "output_tokens": tout,
            "usd": None if rate is None else round(rate.usd(tin, tout), 6),
            "price_source": None if rate is None else rate.source,
        }
        with self._lock:
            _append_line(Path(self.path), (json.dumps(row) + "\n").encode("utf-8"))

    def _rows(self) -> list[dict[str, Any]]:
        """The ledger's lines, each with `usd` a finite number of at least 0 or
        None (unpriced) and token counts whole numbers of at least 0. A line
        that is not a JSON object (cut off by a crash, damaged bytes) is
        skipped and a value of the wrong type (a hand edit) read as unpriced or
        0 tokens: the ledger never fails the task that reads it."""
        try:
            lines = self.path.read_bytes().splitlines()
        except OSError:
            return []
        rows = []
        for line in lines:
            try:
                row = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue  # a cut-off last line from a crash: skip it, keep the rest
            if isinstance(row, dict):
                row["usd"] = _number(row.get("usd"))
                for k in ("input_tokens", "output_tokens"):
                    n = _number(row.get(k))
                    row[k] = int(n) if n is not None else 0
                rows.append(row)
        return rows

    def task_total(self, task: str) -> tuple[float | None, int, int]:
        """(USD or None when any turn was unpriced, input tokens, output tokens) of `task`."""
        rows = [r for r in self._rows() if r.get("task") == task]
        usd = [r["usd"] for r in rows]
        total = None if any(u is None for u in usd) else round(sum(u for u in usd if u is not None), 6)
        return total, sum(r["input_tokens"] for r in rows), sum(r["output_tokens"] for r in rows)

    def spent_today(self) -> float:
        today = self._day()
        return round(sum(r["usd"] for r in self._rows() if r.get("day") == today and r["usd"] is not None), 6)

    def check_budget(self, planner: str) -> None:
        """Raise BudgetExceeded when a new task must not start: today's spend
        has reached the cap, or the cap is set and `planner`'s price is unknown."""
        cap = self.config.daily_budget_usd
        if cap <= 0:
            return
        if price_for(planner, self.config) is None:
            raise BudgetExceeded(
                f"A daily budget of ${cap:.2f} is set, but the price of {planner} is unknown, so the budget could not "
                f'be kept. Add it under [costs."{planner}"] in the config (input and output, USD per million tokens).'
            )
        spent = self.spent_today()
        if spent >= cap:
            raise BudgetExceeded(f"Today's model spend ${spent:.2f} reached the daily budget of ${cap:.2f}.")


# The meter and task of the run in progress: set by `metering` around a task,
# inherited by every asyncio task it starts, read by `report`.
_running: ContextVar[tuple[CostMeter, str | None] | None] = ContextVar("skydive_cost_meter", default=None)


@contextmanager
def metering(meter: CostMeter | None, task: str | None) -> Iterator[None]:
    """Charge `report` calls made inside to `task` on `meter` (None: nothing)."""
    token = _running.set((meter, task) if meter is not None else None)
    try:
        yield
    finally:
        _running.reset(token)


def report(provider: Any, input_tokens: int | None, output_tokens: int | None, *, kind: str) -> None:
    """Record a model call's tokens for the run in progress, if it is metered.
    `provider`: a spec string, or a provider (a router charges the one that
    answered). Never raises: a ledger that cannot be written does not fail the
    call that was already made."""
    running = _running.get()
    if running is None:
        return
    meter, task = running
    name = provider if isinstance(provider, str) else getattr(getattr(provider, "active", provider), "name", None)
    if not name:
        return
    try:
        meter.turn(task, name, input_tokens, output_tokens, kind=kind)
    except OSError as exc:
        import sys

        print(f"cost ledger write failed: {exc.strerror}", file=sys.stderr, flush=True)


def describe(total: float | None, tin: int, tout: int) -> str:
    """The task note: `cost: $0.0123 (1200 in, 300 out tokens)`, or `cost:
    price not listed (...)` when a turn's model has no price in any source."""
    usd = "price not listed" if total is None else f"${total:.4f}"
    return f"cost: {usd} ({tin} in, {tout} out tokens)"
