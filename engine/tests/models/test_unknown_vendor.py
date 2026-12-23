"""A typo in the provider's vendor (opnai:gpt) says "unknown provider", not
"No key for opnai": the vendor is checked before its key, everywhere a key
is checked (a session's task start, skydive serve's notes, skydive doctor,
the planner's fallback chain)."""

import asyncio

import pytest
from test_firstrun import _session

from skydive.gateway.wire import MissingKey, ModelUnavailable
from skydive.interfaces.commands.doctor import selected_key_report
from skydive.interfaces.commands.serve import serve_notes
from skydive.models.providers import VENDORS, get_provider, unknown_vendor
from skydive.models.providers.router import get_planner
from skydive.system.config import Config

TYPO = "opnai:gpt-4o"


def test_unknown_vendor_names_the_typo_and_the_known_vendors():
    why = unknown_vendor(TYPO)
    assert why.startswith("unknown provider vendor 'opnai'; known: ")
    assert all(v in why for v in ("openai", "anthropic", "openrouter"))
    assert unknown_vendor("openai:gpt-4o") == "" and unknown_vendor("fake:demo") == ""
    with pytest.raises(ValueError, match="unknown provider vendor 'opnai'"):
        get_provider(TYPO, Config())


def test_a_preset_from_the_config_is_a_known_vendor():
    cfg = Config(presets={"mygw": {"base_url": "https://gw.example/v1", "key_env": "MYGW_API_KEY"}})
    assert unknown_vendor("mygw:model", cfg) == ""
    assert unknown_vendor("mygw:model") != ""  # only that config knows it


def test_a_session_says_unknown_provider_before_any_key(monkeypatch):
    for env in ("OPNAI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(env, raising=False)

    async def run():
        async with _session(Config(provider=TYPO, decider="local"), "dry-run") as (_, s):
            with pytest.raises(ModelUnavailable) as e:
                await s.call("run_task", text="write a long poem about my cat")
            assert not isinstance(e.value, MissingKey)
            assert str(e.value).startswith(f"Cannot use the model {TYPO}: unknown provider vendor 'opnai'; known: ")
            assert "No key" not in str(e.value)
            assert s.job is None

    asyncio.run(run())


def test_serve_notes_say_unknown_provider_not_missing_key(monkeypatch):
    monkeypatch.delenv("OPNAI_API_KEY", raising=False)
    notes = serve_notes(Config(provider=TYPO, decider="local", stt="fake:search"))
    model = [n for n in notes if n.startswith(f"model {TYPO}")]
    assert model == [
        f"model {TYPO} is refused: {unknown_vendor(TYPO)}: tasks will fail until you pick another model"
    ], notes
    assert not any("needs" in n and TYPO in n for n in notes)


def test_doctor_says_unknown_provider_not_missing_key():
    lines = selected_key_report(Config(provider=TYPO), None, None)
    assert lines[0] == f"Selected model: {TYPO}. FAIL: {unknown_vendor(TYPO)}.", lines
    assert "NOT set" not in " ".join(lines)


def test_a_misspelt_fallback_is_named_not_left_out_for_a_missing_key(monkeypatch):
    monkeypatch.delenv("OPNAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match=r"fallback opnai:gpt-4o: unknown provider vendor 'opnai'"):
        get_planner("fake:demo", Config(fallback=[TYPO]))


def test_every_known_vendor_passes_the_check():
    assert all(unknown_vendor(f"{v}:m") == "" for v in VENDORS)


def test_a_spoken_request_says_unknown_provider_like_a_typed_one(monkeypatch, tmp_path):
    from gateway_client import gateway

    from skydive.gateway.session import HEADER

    speech = HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 400  # not silence: it is transcribed

    class Hears:
        async def transcribe(self, pcm, rate):
            return "draft the report"

    cfg = Config(provider=TYPO, decider="fake", data_dir=str(tmp_path))

    async def run():
        async with gateway(cfg) as connect:
            c = await connect(mode="dry-run")
            monkeypatch.setattr("skydive.gateway.voice.make_stt", lambda *a: Hears())
            await c.ws.send(speech)
            await c.send("input.audio.end")
            spoken = await c.wait("error")
            c.events.clear()
            await c.send("input.text.append", text="draft the report")
            typed = await c.wait("error")
            assert spoken == typed and spoken["code"] == "task", spoken
            assert "unknown provider vendor 'opnai'" in spoken["message"] and "No key" not in spoken["message"]

    asyncio.run(run())
