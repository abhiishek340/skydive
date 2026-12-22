"""Vercel AI Gateway: one key (AI_GATEWAY_API_KEY), models from many labs.

Spec `vercel:<provider/model>`, e.g. `vercel:google/gemini-3.1-flash-lite`.
The gateway speaks OpenAI Chat Completions at https://ai-gateway.vercel.sh/v1,
so frames travel as `image_url` parts. There is no default model yet: the
spec must name one (`skydive models --provider vercel --vision --tools` lists the
models that take images and call tools).

SkyDive drives models with command lines (the brain grammar). When the brain passes
tools, they are sent as OpenAI function tools, and a streamed tool call comes
back as one command line (`click 120 340`), so it goes through the same parser
and safety gate as text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from skydive.models.providers.base import ProviderError
from skydive.models.providers.openai_compatible import (  # noqa: F401 (tool helpers, imported from here before)
    OpenAICompatibleProvider,
    complete_calls,
    tool_call_line,
)

if TYPE_CHECKING:
    from skydive.system.config import Config

BASE_URL = "https://ai-gateway.vercel.sh/v1"
KEY_ENV = "AI_GATEWAY_API_KEY"


class VercelProvider(OpenAICompatibleProvider):
    vendor = "vercel"
    native_tools = True  # streamed tool calls come back as command lines (openai_compatible.py)

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Vercel AI Gateway key (set {KEY_ENV})")
        return super().headers()


def create(model: str, config: Config) -> VercelProvider:
    return VercelProvider(model, config.api_key("vercel"), config.base_url("vercel") or BASE_URL)
