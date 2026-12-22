"""What a planner provider can do (M6, T6.1), read the same way for every
adapter.

Adapters keep declaring the class attributes they always had
(`supports_images`, `supports_audio_in`, `coordinate_space`) and may add
`native_tools` (streamed tool calls come back as command lines),
`streams` and `context_tokens`. `capabilities_of` turns them into one
typed record, so the planner, the router and the cost meter ask one place.

Unknown stays unknown: `context_tokens` is None unless the adapter states
it; nothing here guesses a model's limits or prices (the cost meter, T6.6,
reads prices from the user's config or a public catalog).
"""

from __future__ import annotations

from dataclasses import dataclass

from skydive.control.grammar import coordinate_space


@dataclass(frozen=True)
class ProviderCapabilities:
    vision: bool  # takes screenshots
    tools: bool  # native tool calls, returned as command lines (T6.7)
    coordinate_space: str  # pixels or norm1000: how it writes X Y
    streaming: bool = True  # yields text deltas as they arrive
    audio_in: bool = False  # takes audio input
    context_tokens: int | None = None  # None: not stated by the adapter


def capabilities_of(provider: object) -> ProviderCapabilities:
    """The capabilities `provider` declares. Missing attributes take the
    safe reading: no images, no tools, pixels, streaming, no audio."""
    context = getattr(provider, "context_tokens", None)
    return ProviderCapabilities(
        vision=bool(getattr(provider, "supports_images", False)),
        tools=bool(getattr(provider, "native_tools", False)),
        coordinate_space=coordinate_space(provider),
        streaming=bool(getattr(provider, "streams", True)),
        audio_in=bool(getattr(provider, "supports_audio_in", False)),
        context_tokens=context if isinstance(context, int) and not isinstance(context, bool) and context > 0 else None,
    )
