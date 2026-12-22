"""Opt-in TypeSafe System One adapter. No network access until decide().

Talks to TypeSafe directly (`jev[:<model>]`, POST /systemone) or to the same
model through OpenRouter's Decisions API (`jev:openrouter:typesafe/jev-1.14`,
POST /decisions), so one OpenRouter key covers planner and decider.
"""

from __future__ import annotations

import base64
import json
import os
from collections.abc import Sequence
from time import perf_counter
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import httpx

from skydive.models.deciders.base import Answer, Question
from skydive.models.deciders.structured import answers, levels, validate
from skydive.system.types import Frame

if TYPE_CHECKING:
    from skydive.system.config import Config


def systemone_questions(questions: Sequence[Question]) -> dict[str, dict[str, Any]]:
    items: dict[str, dict[str, Any]] = {}
    for q in questions:
        item: dict[str, Any] = {"instructions": q.instructions, "type": q.kind}
        if q.kind == "predicate":
            item["type"] = "noul"
        elif q.kind == "choice":
            item["criteria"] = {option: option for option in q.options or []}
        else:
            item["criteria"] = levels(q)
        items[q.name] = item
    return items


def systemone_answers(questions: Sequence[Question], reply: object, backend: str, start: float) -> list[Answer]:
    """Answers from a System One reply; ValueError when it is malformed."""
    table = reply.get("answers") if isinstance(reply, dict) else None
    if not isinstance(table, dict):
        raise ValueError("System One reply has no answers object")
    rows = []
    for name, row in table.items():
        if not isinstance(row, dict):
            raise ValueError("Invalid decision answer")
        if row.get("type") == "noul":
            if "noul" not in row:
                raise ValueError("Missing noul in decision answer")
            row = {**row, "type": "predicate", "probability": row["noul"]}  # keeps confidence
        rows.append(dict(row, name=name))
    return answers(questions, rows, backend, start)


class JevDecider:
    def __init__(
        self,
        model: str = "jev-latest",
        *,
        api_key: str | None = None,
        base_url: str = "https://api.typesafe.ai/v1",
        openrouter: bool = False,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        # OpenRouter serves Jev as "typesafe/jev-x.y" on POST /decisions.
        self.openrouter = openrouter
        self.name = f"openrouter:{model}" if openrouter else f"typesafe:{model}"

    async def decide(
        self, questions: list[Question], *, text: str = "", images: Sequence[Frame] = (), state: dict | None = None
    ) -> list[Answer]:
        if not questions:
            return []
        validate(questions)
        key = self.api_key or os.environ["OPENROUTER_API_KEY" if self.openrouter else "TYPESAFE_API_KEY"]
        start = perf_counter()
        evidence: dict[str, Any] = {"text": text, "context": state or {}}
        body: dict[str, Any] = {"model": self.model, "state": evidence, "questions": systemone_questions(questions)}
        path = "systemone"
        if self.openrouter:
            # OpenRouter takes inline image parts in a `state` array.
            path = "decisions"
            body["state"] = [json.dumps(evidence)] + [
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(f.jpeg).decode("ascii")},
                }
                for f in images
            ]
        elif images:
            assets = {
                str(uuid4()): {
                    "type": "image",
                    "format": "jpg",
                    "data_base64": base64.b64encode(f.jpeg).decode("ascii"),
                }
                for f in images
            }
            evidence["frames"] = list(assets)
            body["assets"] = assets
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                f"{self.base_url}/{path}",
                json=body,
                headers={"Authorization": f"Bearer {key}"},
            )
            response.raise_for_status()
            return systemone_answers(questions, response.json(), self.name, start)


def create(model: str, config: Config) -> JevDecider:
    if model and model.startswith("openrouter:"):
        # jev:openrouter:typesafe/jev-1.14 -> OpenRouter Decisions API
        return JevDecider(
            model.split(":", 1)[1],
            api_key=config.api_key("openrouter"),
            base_url=config.base_url("openrouter") or "https://openrouter.ai/api/v1",
            openrouter=True,
        )
    return JevDecider(
        model or "jev-latest",
        api_key=config.api_key("typesafe"),
        base_url=config.base_url("typesafe") or "https://api.typesafe.ai/v1",
    )
