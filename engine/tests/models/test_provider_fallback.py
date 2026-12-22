"""T6.5: the planner falls back on 429, 5xx, timeouts and refused
connections, before its first token only, proven with mocked failures."""

import asyncio

import httpx
import pytest

from skydive.models.providers import _http
from skydive.models.providers.base import Message, ProviderError, StreamTiming
from skydive.models.providers.router import FallbackProvider, get_planner, retryable
from skydive.system import config as config_mod
from skydive.system.config import Config, load_config


class Scripted:
    """A provider that fails with `error` (after `before` chunks) or replies."""

    supports_images, supports_audio_in, coordinate_space = True, False, "pixels"

    def __init__(self, name, reply="click 1 2", error=None, before=0):
        self.name, self.reply, self.error, self.before = name, reply, error, before
        self.calls = 0
        self.timing = StreamTiming()

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.calls += 1
        self.timing = StreamTiming()
        for _ in range(self.before):
            yield 'say "partial"\n'
        if self.error is not None:
            raise self.error
        self.timing.output_tokens = 5
        yield self.reply


def run(p):
    async def go():
        return "".join([c async for c in p.stream([Message("user", "x")])])

    return asyncio.run(go())


@pytest.mark.parametrize(
    "error",
    [
        ProviderError("HTTP 429 from x: slow down", status=429),
        ProviderError("HTTP 503 from x: down", status=503),
        httpx.ReadTimeout("read timed out"),
        httpx.ConnectError("refused"),
        TimeoutError(),
    ],
    ids=["429", "503", "read-timeout", "refused", "timeout"],
)
def test_these_failures_fall_back(error, capsys):
    a, b = Scripted("a:m", error=error), Scripted("b:m")
    p = FallbackProvider([a, b])
    assert run(p) == "click 1 2"
    assert (a.calls, b.calls) == (1, 1) and p.active is b and p.timing.output_tokens == 5
    assert p.fallbacks and p.fallbacks[0][0] == "a:m"
    assert "trying b:m" in capsys.readouterr().err


@pytest.mark.parametrize(
    "error",
    [ProviderError("HTTP 400 from x: bad request", status=400), ProviderError("no key"), ValueError("bug")],
    ids=["400", "no-status", "other"],
)
def test_other_failures_are_raised(error):
    a, b = Scripted("a:m", error=error), Scripted("b:m")
    with pytest.raises(type(error)):
        run(FallbackProvider([a, b]))
    assert b.calls == 0


def test_never_after_a_token():
    a = Scripted("a:m", error=ProviderError("HTTP 503", status=503), before=1)
    b = Scripted("b:m")
    with pytest.raises(ProviderError):
        run(FallbackProvider([a, b]))
    assert b.calls == 0


def test_when_every_provider_fails_the_last_error_is_raised():
    errors = [ProviderError("HTTP 503", status=503), ProviderError("HTTP 429", status=429)]
    with pytest.raises(ProviderError, match="429"):
        run(FallbackProvider([Scripted("a:m", error=errors[0]), Scripted("b:m", error=errors[1])]))


def test_a_cancelled_run_does_not_fall_back():
    a, b = Scripted("a:m", error=asyncio.CancelledError()), Scripted("b:m")
    with pytest.raises(asyncio.CancelledError):
        run(FallbackProvider([a, b]))
    assert b.calls == 0


def test_retryable():
    assert retryable(ProviderError("x", status=502)) and not retryable(ProviderError("x", status=401))
    assert not retryable(RuntimeError("x"))


def test_http_errors_carry_their_status(monkeypatch):
    # The shared client sets ProviderError.status, so a real adapter's 503 falls back.
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503, json={})))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key")
    from skydive.models.providers import get_provider

    with pytest.raises(ProviderError) as err:
        run(get_provider("openrouter:x/y", Config()))
    assert err.value.status == 503 and retryable(err.value)


# ------------------------------------------------------------ the chain
def test_without_a_fallback_the_planner_is_unwrapped():
    p = get_planner("fake:demo", Config())
    assert not isinstance(p, FallbackProvider)


def test_the_chain_follows_the_config(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    p = get_planner("anthropic:claude-x", Config(fallback=["openrouter:openai/gpt-x", "ollama:llava"]))
    assert isinstance(p, FallbackProvider)
    assert [q.name for q in p.chain] == ["anthropic:claude-x", "openrouter:openai/gpt-x", "ollama:llava"]


def test_a_fallback_without_its_key_is_left_out(monkeypatch, capsys):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    p = get_planner("anthropic:claude-x", Config(fallback=["deepseek:deepseek-flash", "ollama:llava"]))
    assert [q.name for q in p.chain] == ["anthropic:claude-x", "ollama:llava"]
    assert "deepseek:deepseek-flash left out" in capsys.readouterr().err


def test_a_chain_that_points_two_ways_is_refused(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
    with pytest.raises(ValueError, match="writes coordinates as norm1000"):
        get_planner("anthropic:claude-x", Config(fallback=["gemini:gemini-x"]))
    # Pinned by the config, every provider writes the same way.
    pinned = get_planner("anthropic:claude-x", Config(fallback=["gemini:gemini-x"], coordinate_space="pixels"))
    assert isinstance(pinned, FallbackProvider)


def test_a_working_folder_config_cannot_set_fallbacks(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "repo"
    folder.mkdir()
    (folder / "skydive.toml").write_text('fallback = ["openrouter:x/y"]\n', encoding="utf-8")
    monkeypatch.chdir(folder)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    assert load_config().fallback == []
    assert "ignoring fallback" in capsys.readouterr().err


def test_an_app_session_plans_through_the_chain(monkeypatch):
    from skydive.gateway.session import Session

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")
    s = Session(Config(provider="anthropic:claude-x", decider="fake", fallback=["ollama:llava"]))
    assert isinstance(s.brain().provider, FallbackProvider)
    plain = Session(Config(provider="anthropic:claude-x", decider="fake"))
    assert not isinstance(plain.brain().provider, FallbackProvider)
