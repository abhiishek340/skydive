"""Decider registry.

Specs:
  local                          offline heuristics (default, no network)
  openai:gpt-6-luna              OpenAI Decisions API
  structured:<provider spec>     JSON answers from any provider, e.g.
                                 structured:openrouter:google/gemini-2.5-flash
  jev[:<model>]                  TypeSafe Jev (optional)
  jev:openrouter:<model>         Jev through OpenRouter's Decisions API,
                                 e.g. jev:openrouter:typesafe/jev-1.14
  nemotron[:<model>]             NVIDIA Nemotron 3.5 Decision on your own
                                 vLLM or SGLang server (text only, no key)
"""

from __future__ import annotations

import importlib

from skydive.models.deciders.base import Answer, Decider, Question
from skydive.models.providers import instantiate
from skydive.system.config import Config, split_spec

__all__ = ["get_decider", "unknown_decider", "Answer", "Decider", "Question", "DECIDERS"]

DECIDERS: dict[str, str] = {
    "local": "local",
    "heuristic": "local",
    "none": "local",
    "fake": "fake",
    "openai": "openai_decisions",
    "openai-decisions": "openai_decisions",
    "decisions": "openai_decisions",
    "structured": "structured",
    "jev": "jev",
    "typesafe": "jev",
    "nemotron": "nemotron",
}


def unknown_decider(spec: str, config: Config | None = None) -> str:
    """Why `spec` names no decider ("unknown provider 'nope' for the safety
    checker; known: ..."), or "" when it names one. Checked before any key,
    like providers.unknown_vendor: a typo such as nope:x is not a missing key,
    and a planner vendor (anthropic:...) is no decider even with its key set."""
    from skydive.models.providers import unknown_vendor

    kind, rest = split_spec(spec)
    if kind not in DECIDERS:
        return f"unknown provider {kind!r} for the safety checker; known: {', '.join(sorted(DECIDERS))}"
    if kind == "structured" and rest:
        return unknown_vendor(rest, config)
    return ""


def get_decider(spec: str, config: Config | None = None) -> Decider:
    config = config or Config()
    kind, rest = split_spec(spec)
    mod_name = DECIDERS.get(kind)
    if mod_name is None:
        raise ValueError(f"unknown decider {kind!r}; known: {', '.join(sorted(DECIDERS))}")
    try:
        module = importlib.import_module(f"{__name__}.{mod_name}")
    except ModuleNotFoundError as exc:
        raise ValueError(f"decider {kind!r} is not available in this build ({exc.name})") from exc
    return instantiate(module, "Decider", rest, config)
