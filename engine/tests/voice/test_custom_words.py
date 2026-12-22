"""Custom words for speech-to-text (T9.4, upstream #146)."""

import asyncio
import json
import math
import struct

import httpx
import pytest

from skydive.system.config import Config, ConfigError, load_config
from skydive.voice import stt as stt_mod
from skydive.voice.voice import VoicePipeline
from skydive.voice.words import MAX_WORDS, checked_words, correct

WORDS = ["Kubernetes", "Jev", "Anna Lee", "SkyDive", "Postgres"]


@pytest.mark.parametrize(
    "heard, fixed",
    [
        ("deploy it to kubernetes", "deploy it to Kubernetes"),  # case
        ("deploy it to kubernetis", "deploy it to Kubernetes"),  # a near mishearing
        ("tell jev hi", "tell Jev hi"),
        ("email anna lee now", "email Anna Lee now"),  # two words
        ("open sky dive", "open SkyDive"),  # heard split in two
        ("restart postgress please", "restart Postgres please"),
        ("ask jeff about it", "ask jeff about it"),  # a short word is never guessed
        ("the posters are up", "the posters are up"),  # two edits on an 8-letter word: left alone
        ("annual leave", "annual leave"),
        ("open sky. dive in", "open sky. dive in"),  # never across punctuation
        ("", ""),
    ],
)
def test_only_near_matches_change(heard, fixed):
    assert correct(heard, WORDS) == fixed


def test_no_words_no_change():
    assert correct("deploy to kubernetis", []) == "deploy to kubernetis"


def test_the_list_is_checked():
    assert checked_words(["  Jev ", "jev", "Anna   Lee", ""]) == ["Jev", "Anna Lee"]
    with pytest.raises(ValueError, match="at most 100"):
        checked_words([f"word{i}" for i in range(MAX_WORDS + 1)])
    with pytest.raises(ValueError, match="printable"):
        checked_words(["x" * 41])
    with pytest.raises(ValueError, match="list of strings"):
        checked_words("Jev")


def test_the_config_takes_and_checks_them(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('custom_words = ["Jev", "jev", "Kubernetes"]\n')
    assert load_config(path).custom_words == ["Jev", "Kubernetes"]
    path.write_text("custom_words = [" + ", ".join(f'"w{i}"' for i in range(101)) + "]\n")
    with pytest.raises(ConfigError, match="at most 100"):
        load_config(path)


def pcm():
    return struct.pack("<1600h", *(int(8000 * math.sin(i / 3)) for i in range(1600)))


def test_the_words_reach_an_openai_compatible_request(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = req.content
        return httpx.Response(200, json={"text": "deploy to kubernetis"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            monkeypatch.setattr(stt_mod, "client", lambda _: mock_client)
            rec = stt_mod.make_stt("openai:whisper-1", Config(custom_words=["Kubernetes", "Jev"]))
            return await rec.transcribe(pcm(), 16000), rec

    text, rec = asyncio.run(run())
    assert rec.last_request["prompt"] == "Kubernetes, Jev"
    assert b'name="prompt"' in seen["body"] and b"Kubernetes, Jev" in seen["body"]
    assert text == "deploy to kubernetis"  # the backend's words; the pipeline corrects them


def test_without_words_no_prompt_is_sent():
    rec = stt_mod.make_stt("openai:whisper-1", Config())
    assert "prompt" not in rec.form()


def test_gemini_names_them_in_its_instructions(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    rec = stt_mod.make_stt("gemini:gemini-3.5-flash-lite", Config(custom_words=["Jev"]))
    assert "spell them exactly so: Jev." in rec.prompt
    body = {}

    def handler(req: httpx.Request) -> httpx.Response:
        body.update(json.loads(req.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "hi"}]}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            monkeypatch.setattr(stt_mod, "client", lambda _: mock_client)
            await rec.transcribe(pcm(), 16000)

    asyncio.run(run())
    assert "Jev" in body["contents"][0]["parts"][1]["text"]


def test_a_backend_without_a_prompt_ignores_them():
    rec = stt_mod.make_stt("fake:hello", Config(custom_words=["Jev"]))
    assert not hasattr(rec, "words") or rec.words == []


def test_the_pipeline_corrects_what_it_hears():
    rate = 16_000
    speech = struct.pack(f"<{rate}h", *(int(8000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(rate)))

    async def run():
        async def chunks():
            yield bytes(rate * 2), rate
            for i in range(0, len(speech), 960):
                yield speech[i : i + 960], rate
            yield bytes(rate * 2), rate

        finals = []
        pipe = VoicePipeline(
            stt_mod.FakeSTT("restart postgress now"),
            None,
            partial_every_s=60,
            on_final=finals.append,
            words=["Postgres"],
        )
        await pipe.run(chunks())
        return finals

    assert asyncio.run(run()) == ["restart Postgres now"]
