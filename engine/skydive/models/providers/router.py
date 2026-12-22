"""The planner with a fallback chain (M6, T6.5).

`get_planner` builds the configured planner. With `fallback` in the config
(a list of provider specs), the planner is a `FallbackProvider`: when the
current provider fails before its first token with a rate limit (HTTP 429), a
server error (5xx), a timeout or a refused connection, the next one in the
chain gets the same request.

Never after a token: by then the brain may be acting on the lines it read,
and another model would start the reply over. Other errors (a bad request,
a missing key at stream time, a refusal) are raised as before.

The chain shares the coordinate space the brain fixed at the start of the run
(the config's coordinate_space, or the primary's own): a fallback that writes
X Y differently would click in the wrong place, so a chain that mixes spaces
is refused unless the config pins one. Fallbacks without their API key are
left out of the chain, with a note.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator, Sequence
from typing import TYPE_CHECKING

import httpx

from skydive.control.grammar import coordinate_space
from skydive.models.providers import get_provider, unknown_vendor
from skydive.models.providers.base import Frame, Message, Provider, ProviderError, StreamTiming, ToolSpec
from skydive.models.providers.capabilities import capabilities_of
from skydive.system.keys import vendor_has_key

if TYPE_CHECKING:
    from skydive.system.config import Config

RETRY_STATUSES = frozenset({429}) | frozenset(range(500, 600))


def retryable(exc: BaseException) -> bool:
    """A failure another provider may not have: rate limit, server error,
    timeout, a refused or dropped connection."""
    if isinstance(exc, ProviderError):
        return exc.status in RETRY_STATUSES
    return isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, TimeoutError))


def _note(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class FallbackProvider:
    """A planner that hands a failed request to the next provider in its chain."""

    def __init__(self, chain: Sequence[Provider]):
        if not chain:
            raise ValueError("a fallback chain needs at least one provider")
        self.chain = list(chain)
        self.active: Provider = self.chain[0]
        primary = self.chain[0]
        self.name = primary.name
        self.supports_images = primary.supports_images
        self.supports_audio_in = primary.supports_audio_in
        self.coordinate_space = getattr(primary, "coordinate_space", "pixels")
        # Tools go to whichever provider answers: offered only if all take them.
        self.native_tools = all(capabilities_of(p).tools for p in self.chain)
        self.fallbacks: list[tuple[str, str]] = []  # (provider that failed, why), newest last

    @property
    def timing(self) -> StreamTiming:
        return getattr(self.active, "timing", StreamTiming())

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        for i, provider in enumerate(self.chain):
            self.active = provider
            started = False
            try:
                async for chunk in provider.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                    started = True
                    yield chunk
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last = i == len(self.chain) - 1
                if started or last or not retryable(exc):
                    raise
                why = f"HTTP {exc.status}" if isinstance(exc, ProviderError) else type(exc).__name__
                self.fallbacks.append((provider.name, why))
                _note(f"planner {provider.name} failed before replying ({why}); trying {self.chain[i + 1].name}")


def get_planner(spec: str, config: Config) -> Provider:
    """The planner for `spec`, with the config's fallback chain when it has one."""
    primary = get_provider(spec, config)
    specs = [s for s in getattr(config, "fallback", []) if s and s != spec]
    if not specs:
        return primary
    space = coordinate_space(primary, config.coordinate_space)
    chain: list[Provider] = [primary]
    for fallback in specs:
        if why := unknown_vendor(fallback, config):
            raise ValueError(f"fallback {fallback}: {why}")  # a typo, not a missing key
        if not vendor_has_key(config, fallback):
            _note(f"fallback {fallback} left out: its API key is not set")
            continue
        provider = get_provider(fallback, config)
        if coordinate_space(provider, config.coordinate_space) != space:
            raise ValueError(
                f"fallback {fallback} writes coordinates as {coordinate_space(provider)}, the planner {spec} as "
                f"{space}: pick fallbacks that point the same way, or set coordinate_space in the config"
            )
        chain.append(provider)
    return FallbackProvider(chain) if len(chain) > 1 else primary
