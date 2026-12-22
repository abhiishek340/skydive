"""One Decisions request per shared observation."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from time import perf_counter
from typing import TYPE_CHECKING, Any

import httpx

from skydive.models.deciders.base import Answer, MalformedDecision, Question
from skydive.models.deciders.structured import answers, levels, validate
from skydive.models.providers._http import client
from skydive.models.providers.openai_responses import image_part
from skydive.system.types import Frame

if TYPE_CHECKING:
    from skydive.system.config import Config


def question(q: Question) -> dict[str, Any]:
    item: dict[str, Any] = {"name": q.name, "type": q.kind, "instructions": q.instructions}
    if q.kind == "choice":
        item["choices"] = [{"value": option} for option in q.options or []]
    elif q.kind == "score":
        item["levels"] = [{"label": str(i), "description": label} for i, label in enumerate(levels(q))]
    return item


def _reason(exc: BaseException) -> str:
    """A shape check's fixed message; never a JSON parser's (it quotes the body)."""
    if isinstance(exc, json.JSONDecodeError) or not isinstance(exc, ValueError):
        return "Decision reply is not JSON"
    return str(exc)


class OpenAIDecisions:
    name = "openai:gpt-6-luna"

    def __init__(self, *, api_key: str | None = None, base_url: str = "https://api.openai.com/v1") -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def decide(
        self, questions: list[Question], *, text: str = "", images: Sequence[Frame] = (), state: dict | None = None
    ) -> list[Answer]:
        if not questions:
            return []
        validate(questions)
        start = perf_counter()
        parts: list[dict[str, Any]] = [{"type": "input_text", "text": text}] if text else []
        if state is not None:
            parts.append({"type": "input_json", "data": state})
        parts.extend(image_part(frame) for frame in images)
        body = {
            "model": "gpt-6-luna",
            "input": [{"role": "user", "content": parts}],
            "questions": [question(q) for q in questions],
        }
        key = self.api_key or os.environ["OPENAI_API_KEY"]
        # Pooled per base URL: risk, step_done and replan questions reuse one
        # warm TLS connection instead of a fresh handshake per call.
        response = await client(self.base_url).post(
            f"{self.base_url}/decisions",
            json=body,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        # An error status or an unusable reply fails closed: the safety gate
        # asks instead of falling back to the offline check. No body or URL.
        if response.status_code >= 400:
            raise MalformedDecision(f"Decisions API answered HTTP {response.status_code}")
        try:
            data = response.json()
            if not isinstance(data, dict) or "answers" not in data:
                raise ValueError("Decision reply is not a JSON answers object")
            return answers(questions, data["answers"], self.name, start)
        except (ValueError, RecursionError) as exc:
            # JSONDecodeError is a ValueError; so is every shape check.
            raise MalformedDecision(_reason(exc)) from None


def create(model: str, config: Config) -> OpenAIDecisions:
    if model and model != "gpt-6-luna":
        raise ValueError("Decisions requires gpt-6-luna")
    return OpenAIDecisions(
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
