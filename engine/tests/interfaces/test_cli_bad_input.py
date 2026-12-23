"""Bad command-line input gives one clear line and a non-zero exit, never a
traceback: `skydive mcp --http` and `skydive serve --port` (found by deep
testing of the command line)."""

import secrets

import pytest

from skydive.interfaces import cli, mcp_server


@pytest.mark.parametrize(
    "http, says",
    [
        ("8766", "127.0.0.1:PORT"),
        ("localhost:8766", "loopback only"),
        ("0.0.0.0:8766", "loopback only"),
        ("127.0.0.1:abc", "port from 1 to 65535"),
        ("127.0.0.1:0", "port from 1 to 65535"),
        ("127.0.0.1:70000", "port from 1 to 65535"),
        ("127.0.0.1:", "port from 1 to 65535"),
    ],
)
def test_mcp_http_needs_a_loopback_address_and_a_port(http, says, monkeypatch, capsys):
    monkeypatch.setenv("SKYDIVE_MCP_TOKEN", secrets.token_hex(32))
    monkeypatch.setattr(mcp_server, "build", lambda *a, **k: pytest.fail("the server must not start"))
    assert cli.main(["mcp", "--http", http]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and says in err and "Traceback" not in err


@pytest.mark.parametrize("token", [None, "short", "x" * 31, "has a space " + "x" * 40])
def test_mcp_http_needs_a_token_before_it_starts(token, monkeypatch, capsys):
    if token is None:
        monkeypatch.delenv("SKYDIVE_MCP_TOKEN", raising=False)
    else:
        monkeypatch.setenv("SKYDIVE_MCP_TOKEN", token)
    monkeypatch.setattr(mcp_server, "build", lambda *a, **k: pytest.fail("the server must not start"))
    assert cli.main(["mcp", "--http", "127.0.0.1:8899"]) == 2
    assert "error: Set SKYDIVE_MCP_TOKEN" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["mcp"], ["mcp", "--http", "127.0.0.1:8899"]])
def test_ctrl_c_ends_mcp_without_a_traceback(argv, monkeypatch):
    monkeypatch.setenv("SKYDIVE_MCP_TOKEN", secrets.token_hex(32))

    class Interrupted:
        def run(self):
            raise KeyboardInterrupt

        async def run_streamable_http_async(self):
            raise KeyboardInterrupt

    monkeypatch.setattr(mcp_server, "build", lambda *a, **k: Interrupted())
    assert cli.main(argv) == 0


@pytest.mark.parametrize("port", ["0", "65536", "99999", "-1", "abc"])
def test_serve_refuses_a_port_out_of_range(port, capsys):
    with pytest.raises(SystemExit) as exit:
        cli.main(["serve", "--port", port])
    assert exit.value.code == 2
    assert "argument --port" in capsys.readouterr().err


def test_serve_takes_the_highest_port():
    assert cli.build_parser().parse_args(["serve", "--port", "65535"]).port == 65535


@pytest.mark.parametrize("spec, says", [("nope:x", "unknown provider vendor 'nope'"), ("openai", "needs a model")])
def test_run_with_a_bad_model_spec_says_so(spec, says, tmp_path, monkeypatch, capsys):
    import skydive.perception.capturer as capturer

    monkeypatch.setattr(capturer.Capturer, "start", lambda self: pytest.fail("nothing may be captured"))
    argv = ["run", "--provider", spec, "--text", "hi", "--no-tap", "--runs-dir", str(tmp_path)]
    assert cli.main(argv) == 2
    err = capsys.readouterr().err
    assert says in err and "Traceback" not in err


@pytest.mark.parametrize("fps", ["0", "-3"])
def test_run_refuses_an_fps_of_zero_or_less(fps, capsys):
    assert cli.main(["run", "--provider", "fake:demo", "--text", "hi", "--fps", fps]) == 2
    assert "fps must be above 0" in capsys.readouterr().err


@pytest.mark.parametrize(
    "spec, says",
    [
        ("nope:x", "unknown provider 'nope' for the safety checker"),
        ("nope", "unknown provider 'nope' for the safety checker"),
        ("structured:nope:x", "unknown provider vendor 'nope'"),
        # A planner vendor whose key is set is still no decider: before, this
        # passed the key check and get_decider raised a traceback.
        ("anthropic:claude-x", "unknown provider 'anthropic' for the safety checker"),
    ],
)
def test_run_with_an_unknown_decider_says_unknown_provider(spec, says, tmp_path, monkeypatch, capsys):
    """Before: `run --decider nope:x` said the checker "has no key" and went on
    with the local one, though the problem was the vendor name."""
    import skydive.perception.capturer as capturer

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # a stand-in: never sent
    monkeypatch.setattr(capturer.Capturer, "start", lambda self: pytest.fail("nothing may be captured"))
    argv = ["run", "--provider", "fake:demo", "--decider", spec, "--text", "hi", "--no-tap"]
    assert cli.main([*argv, "--runs-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert says in err and "has no key" not in err and "Traceback" not in err


def test_run_with_a_known_decider_and_no_key_still_falls_back(tmp_path, monkeypatch, capsys):
    import skydive.perception.displays as displays

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    class Stop(BaseException):  # not an Exception: run's own capture handler must not catch it
        pass

    def pick_display(*_a, **_k):
        raise Stop

    # The first step after the decider on every system (Linux has no Quartz, so capture itself fails earlier).
    monkeypatch.setattr(displays, "pick_display", pick_display)
    argv = ["run", "--provider", "fake:demo", "--decider", "openai:gpt-6-luna", "--text", "hi", "--no-tap"]
    with pytest.raises(Stop):  # got past the decider: the run reached capture
        cli.main([*argv, "--runs-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert "safety checker openai:gpt-6-luna has no key, using the offline 'local' checker" in out
