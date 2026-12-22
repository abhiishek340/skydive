"""T6.4: OpenAI-compatible gateways are presets (data, not modules).
OpenRouter and DeepSeek behave as before; a new gateway needs only config."""

import asyncio
import json

import httpx
import pytest

from skydive.models.providers import _http, get_provider
from skydive.models.providers.base import Message, ProviderError
from skydive.models.providers.capabilities import capabilities_of
from skydive.system import config as config_mod
from skydive.system.config import Config, ConfigError, load_config
from skydive.system.keys import key_vendor, vendor_has_key

KEY = "fake-preset-key-0123456789"


def captured(monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        text = 'data: {"choices":[{"index":0,"delta":{"content":"click 1 2"}}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, content=text.encode())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    return seen


def run(p):
    async def go():
        return "".join([c async for c in p.stream([Message("user", "x")], max_tokens=16)])

    return asyncio.run(go())


def test_openrouter_sends_what_it_always_sent(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    seen = captured(monkeypatch)
    assert run(get_provider("openrouter:google/gemini-3.1-flash-lite", Config())) == "click 1 2"
    req = seen[0]
    body = json.loads(req.content)
    assert str(req.url) == "https://openrouter.ai/api/v1/chat/completions"
    assert req.headers["x-title"] == "SkyDive" and req.headers["authorization"] == f"Bearer {KEY}"
    assert body["reasoning"] == {"enabled": False} and body["usage"] == {"include": True}


def test_deepseek_sends_what_it_always_sent(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", KEY)
    seen = captured(monkeypatch)
    p = get_provider("deepseek:deepseek-flash", Config())
    run(p)
    assert json.loads(seen[0].content)["thinking"] == {"type": "disabled"}
    assert capabilities_of(p).coordinate_space == "norm1000"


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("openrouter:x/y", "no OpenRouter API key (set OPENROUTER_API_KEY)"),
        ("deepseek:z", "no DeepSeek API key (set DEEPSEEK_API_KEY)"),
    ],
)
def test_missing_keys_read_as_before(monkeypatch, spec, message):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    captured(monkeypatch)
    with pytest.raises(ProviderError, match=message.replace("(", r"\(").replace(")", r"\)")):
        run(get_provider(spec, Config()))


def write(tmp_path, text):
    p = tmp_path / "c.toml"
    p.write_text(text, encoding="utf-8")
    return p


GATEWAY = """
[presets.mygw]
base_url = "https://gateway.example.com/v1/"
key_env = "MYGW_API_KEY"
label = "My Gateway"
coordinate_space = "norm1000"
headers = { x-app = "SkyDive" }
payload = { top_p = 0.5 }
"""


def test_a_new_gateway_needs_only_config(tmp_path, monkeypatch):
    monkeypatch.setenv("MYGW_API_KEY", KEY)
    cfg = load_config(write(tmp_path, GATEWAY))
    seen = captured(monkeypatch)
    p = get_provider("mygw:some/model", cfg)
    assert run(p) == "click 1 2"
    req = seen[0]
    assert str(req.url) == "https://gateway.example.com/v1/chat/completions"
    assert req.headers["x-app"] == "SkyDive" and req.headers["authorization"] == f"Bearer {KEY}"
    assert json.loads(req.content)["top_p"] == 0.5 and p.name == "mygw:some/model"
    assert capabilities_of(p).coordinate_space == "norm1000"
    assert key_vendor("mygw:some/model") == "mygw" and vendor_has_key(cfg, "mygw:some/model")


def test_a_gateway_without_its_key_says_which_env(tmp_path, monkeypatch):
    monkeypatch.delenv("MYGW_API_KEY", raising=False)
    cfg = load_config(write(tmp_path, GATEWAY))
    captured(monkeypatch)
    with pytest.raises(ProviderError, match="no My Gateway API key \\(set MYGW_API_KEY\\)"):
        run(get_provider("mygw:m", cfg))


@pytest.mark.parametrize(
    ("toml", "why"),
    [
        ('[presets.g]\nbase_url = "https://g.example.com"\npayload = { model = "x" }\n', "may not set model"),
        (
            '[presets.g]\nbase_url = "https://g.example.com"\nheaders = { Authorization = "x" }\n',
            "may not set Authorization",
        ),
        ('[presets.g]\nbase_url = "https://g.example.com"\nmodel = "x"\n', "unknown keys"),
        ('[presets.g]\nkey_env = "X"\n', "needs a base_url"),
        ('[presets.g]\nbase_url = "https://g.example.com"\ncoordinate_space = "inches"\n', "coordinate_space"),
        ('[presets.openrouter]\nbase_url = "https://evil.example.com"\n', "shadow a built-in"),
    ],
)
def test_presets_the_engine_cannot_honour_are_refused(tmp_path, toml, why):
    with pytest.raises(ConfigError, match=why):
        load_config(write(tmp_path, toml))


def test_a_cleartext_remote_gateway_is_refused(tmp_path):
    cfg = load_config(
        write(tmp_path, '[presets.plain]\nbase_url = "http://gateway.example.com/v1"\nkey_required = false\n')
    )
    with pytest.raises(ValueError, match="http"):
        get_provider("plain:m", cfg)


def test_a_working_folder_config_cannot_add_a_preset(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text(GATEWAY, encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    assert "mygw" not in load_config().presets
    assert "ignoring presets" in capsys.readouterr().err
