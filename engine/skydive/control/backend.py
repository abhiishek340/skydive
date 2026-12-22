"""Choose the OS input backend: dry-run records events, live posts them."""

from __future__ import annotations

import sys

from skydive.control.events import InputBackend
from skydive.control.quartz import DryRunBackend


def live_backend() -> InputBackend:
    if sys.platform == "win32":
        from skydive.control.windows import WindowsBackend

        return WindowsBackend()
    from skydive.control.quartz import QuartzBackend

    return QuartzBackend()


def make_input_backend(live: bool) -> InputBackend:
    return live_backend() if live else DryRunBackend()
