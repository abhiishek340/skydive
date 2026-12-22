"""Google Gemini `streamGenerateContent` (SSE) over httpx.

Native tool calls (P-07): when the brain passes tools, they go out as Gemini
`functionDeclarations` (mode AUTO), and each `functionCall` part comes back as
one command line (`click 120 340`) after the whole reply is in, written by the
same helper as the OpenAI-compatible adapter (openai_compatible.tool_call_line),
so it goes through the same parser and safety gate as text."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from skydive.models.providers._http import sse_json
from skydive.models.providers.base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from skydive.models.providers.openai_compatible import function_tools, tool_call_line

if TYPE_CHECKING:
    from skydive.system.config import Config

# Finish reasons that end a reply before the model finished it.
CUTOFF_REASONS = ("MAX_TOKENS",)
# Finish reasons that say a function call the model wrote was not delivered
# whole; only read when tools were offered.
BAD_CALL_REASONS = ("MALFORMED_FUNCTION_CALL",)
# The one reason for a reply the model ended itself. Any other (SAFETY,
# RECITATION, PROHIBITED_CONTENT, OTHER, ...) is a cut-off, and so is a stream
# that ends with no finish reason at all.
NORMAL_REASONS = ("STOP",)


def is_cutoff(reason: object, tools: bool) -> bool:
    """A candidate's finishReason ends the reply before the model finished it.
    MALFORMED_FUNCTION_CALL counts only when tools were offered."""
    if not reason or reason in NORMAL_REASONS:
        return False
    return tools or reason not in BAD_CALL_REASONS


def default_thinking(model: str) -> dict | None:
    """Lowest-latency thinking setting for a control loop.

    Gemini 2.x Flash takes `thinkingBudget: 0`; Gemini 3.x Flash (except 3.8)
    uses `thinkingLevel: minimal`; Gemini 4 models and `gemini-3.8-flash`
    reject `minimal` and support `low` as their lowest level. Gemini 2/3 Pro
    models keep defaults.
    """
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", model)
    major = int(m.group(1)) if m else 2
    minor = int(m.group(2)) if m and m.group(2) is not None else 0
    if major >= 4:
        if any(tag in model for tag in ("live", "image", "tts", "embedding", "decision")):
            return None
        return {"thinkingLevel": "low"}
    if "flash" not in model:
        return None
    if major < 3:
        return {"thinkingBudget": 0}
    if major == 3 and minor >= 8:
        return {"thinkingLevel": "low"}
    return {"thinkingLevel": "minimal"}


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def output_tokens(usage: Any) -> int | None:
    """Billed output tokens of a `usageMetadata`: the reply's
    candidatesTokenCount plus thoughtsTokenCount (thinking is billed as
    output). None when it states neither."""
    if not isinstance(usage, Mapping):
        return None
    reply, thoughts = _count(usage.get("candidatesTokenCount")), _count(usage.get("thoughtsTokenCount"))
    if reply is None and thoughts is None:
        return None
    return (reply or 0) + (thoughts or 0)


def function_declarations(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
    """ToolSpecs as Gemini `functionDeclarations`. The `x-` hints stay on this
    side (Gemini's Schema takes OpenAPI fields only), and a tool without
    properties is declared without `parameters`."""
    out = []
    for fn in (t["function"] for t in function_tools(tools)):
        decl: dict[str, Any] = {"name": fn["name"], "description": fn["description"]}
        if fn["parameters"].get("properties"):
            decl["parameters"] = fn["parameters"]
        out.append(decl)
    return out


def call_lines(calls: list[dict[str, Any]], tools: Sequence[ToolSpec]) -> list[str] | None:
    """Command lines for buffered `functionCall`s, in order; None when any
    named call's `args` is not an object."""
    lines = []
    for call in calls:
        name = call.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        args = call.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return None
        lines.append(tool_call_line(name, json.dumps(args), tools))
    return lines


def build_payload(
    messages: list[Message],
    images: Sequence[Frame],
    max_tokens: int,
    thinking: dict | None,
    tools: Sequence[ToolSpec] = (),
) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    contents: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        role = "model" if m.role == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m.content}]})
    if images:
        if not contents or contents[-1]["role"] != "user":
            contents.append({"role": "user", "parts": []})
        parts = [{"inline_data": {"mime_type": f.mime, "data": f.b64()}} for f in images]
        contents[-1]["parts"] = parts + contents[-1]["parts"]
    gen: dict = {"maxOutputTokens": max_tokens, "temperature": 0.2}
    if thinking:
        gen["thinkingConfig"] = dict(thinking)
    payload: dict = {"contents": contents, "generationConfig": gen}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    if tools:
        payload["tools"] = [{"functionDeclarations": function_declarations(tools)}]
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
    return payload


class GeminiProvider:
    supports_images = True
    supports_audio_in = True  # via inline audio parts; the MVP streams text only
    # Gemini writes points on a 0-1000 grid whatever the prompt asks; the brain
    # converts them to the frame's pixels (commands.grid_to_frame).
    coordinate_space = "norm1000"
    native_tools = True  # functionCall parts come back as command lines (capabilities.py)

    def __init__(self, model: str, api_key: str | None, base_url: str, thinking: dict | None | str = "auto"):
        self.model = model.removeprefix("models/")
        self.name = f"gemini:{self.model}"
        self._key = api_key
        self.base_url = base_url
        # Flash models think by default; for a control loop latency matters more.
        # Anything but a dict (or "auto") turns thinking settings off.
        self.thinking: dict | None = (
            default_thinking(self.model) if thinking == "auto" else thinking if isinstance(thinking, dict) else None
        )
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        while True:
            self.timing = StreamTiming()
            payload = build_payload(messages, images, max_tokens, self.thinking, tools)
            yielded = False
            finished = False
            calls: list[dict[str, Any]] = []
            try:
                async for ev in sse_json(
                    url, headers=headers, payload=payload, timing=self.timing, base_url=self.base_url
                ):
                    if "error" in ev:
                        raise ProviderError(f"Gemini error: {ev['error'].get('status', 'unknown')}")
                    for cand in ev.get("candidates", []):
                        reason = cand.get("finishReason")
                        finished = finished or bool(reason)
                        if is_cutoff(reason, bool(tools)):
                            self.timing.mark_truncated(str(reason))
                        for part in cand.get("content", {}).get("parts", []):
                            fc = part.get("functionCall")
                            if isinstance(fc, dict):
                                if tools:  # a call to a tool never offered is not run
                                    calls.append(fc)
                                continue
                            text = part.get("text")
                            if text and not part.get("thought"):
                                self.timing.mark_token()
                                yielded = True
                                yield text
                    usage = ev.get("usageMetadata")
                    if usage:
                        self.timing.input_tokens = usage.get("promptTokenCount")
                        self.timing.output_tokens = output_tokens(usage)
            except ProviderError as exc:
                # Some models reject a thinking setting with HTTP 400; drop it once and retry.
                if self.thinking and not yielded and "HTTP 400" in str(exc):
                    self.thinking = None
                    continue
                raise
            if not finished and not self.timing.truncated:
                # The stream ended without saying the reply was done.
                self.timing.mark_truncated("no_finish_reason")
            if calls:
                lines = [] if self.timing.truncated else call_lines(calls, tools)
                if lines is None:
                    self.timing.mark_truncated("incomplete_tool_call")
                    lines = []
                # As in openai_compatible: calls are sent only after the whole
                # reply is in, and none follow a cut-off reply.
                for line in lines:
                    self.timing.mark_token()
                    yield "\n" + line + "\n"
            self.timing.mark_done()
            return


def create(model: str, config: Config) -> GeminiProvider:
    return GeminiProvider(model, config.api_key("gemini"), config.base_url("gemini"))
