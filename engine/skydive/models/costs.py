"""Model cost per task and a daily cap (M6, T6.6; P-06).

Prices are never guessed. A model's price comes from, in order:
1. the user's config: `[costs."vendor:model"]` with `input` and `output` in USD
   per million tokens. Specs are compared in one canonical form (`canonical`):
   a price under `claude:x` counts for `anthropic:x`, the name a provider
   reports, and the other way round;
2. the OpenRouter catalog the engine already cached (`skydive models`), whose
   own pricing fields state it (models/catalog.py). Nothing is fetched here.
Otherwise the price is unknown: tokens are still recorded, the cost is not.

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
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from skydive.system.config import Config


class BudgetExceeded(ValueError):
    """A new task would exceed (or cannot be checked against) the daily cap."""


@dataclass(frozen=True)
class Rate:
    input_per_mtok: float
    output_per_mtok: float
    source: str  # "config" or "openrouter catalog"

    def usd(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1_000_000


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
    return None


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
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")

    def _rows(self) -> list[dict[str, Any]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        rows = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a cut-off last line from a crash: skip it, keep the rest
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def task_total(self, task: str) -> tuple[float | None, int, int]:
        """(USD or None when any turn was unpriced, input tokens, output tokens) of `task`."""
        rows = [r for r in self._rows() if r.get("task") == task]
        usd = [r.get("usd") for r in rows]
        total = None if any(u is None for u in usd) else round(sum(u for u in usd if u is not None), 6)
        return (
            total,
            sum(int(r.get("input_tokens") or 0) for r in rows),
            sum(int(r.get("output_tokens") or 0) for r in rows),
        )

    def spent_today(self) -> float:
        today = self._day()
        return round(
            sum(r["usd"] for r in self._rows() if r.get("day") == today and isinstance(r.get("usd"), (int, float))), 6
        )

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
    """The task note: `cost: $0.0123 (1200 in, 300 out tokens)`."""
    usd = "price unknown" if total is None else f"${total:.4f}"
    return f"cost: {usd} ({tin} in, {tout} out tokens)"
