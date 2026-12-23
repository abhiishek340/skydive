"""Scrub credentials from text before it is shown or logged.

Provider gateways sometimes echo the request back in an error: the key in a
`?key=` query, an `Authorization: Bearer ...` header, or the raw key in a
message. `redact` replaces every configured key value (the env vars the brain
reads keys from) and common token shapes with `[redacted]`, and keeps the rest
(status codes, error types, plain messages) so errors stay useful.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

MARK = "[redacted]"

# Env var names that hold keys, beyond the defaults in config.DEFAULT_KEY_ENVS.
# Config.set_key_env adds names chosen with --key-env or a config file.
_extra_envs: set[str] = set()
_SECRET_SUFFIXES = ("_API_KEY", "_KEY", "_TOKEN", "_SECRET")
_MIN_SECRET_LEN = 8  # shorter values are not keys and would scrub ordinary words

# Auth schemes beyond Bearer/Basic (compat gateways echo these back): after
# `Authorization:` the token is the word AFTER the scheme, not the scheme itself.
_AUTH_SCHEMES = (
    r"(?:Token|ApiKey|API-Key|OAuth|Digest|Negotiate|Hawk|Mutual|HOBA"
    r"|MAC|HMAC|AWS4-HMAC-SHA256|SCRAM-SHA-[0-9]+)"
)
# redact() looks at this much of a text and drops the rest: errors are cut to
# a few hundred characters by every caller, and a provider's whole error body
# must not cost the brain seconds.
MAX_SCAN = 64 * 1024
_TOKEN = re.compile(r"\S+")


def _scrub_url_credentials(match: re.Match[str]) -> str:
    """user:password@ in a URL (a proxy URL in a connection error). The
    password may hold "/" or "@", so scrub from the first :// to the last "@"
    of the whitespace-free token; the host and port after it stay readable.
    find/rfind keep this linear (the regex ://\\S*@ was quadratic)."""
    token = match.group(0)
    start = token.find("://")
    if start < 0:
        return token
    at = token.rfind("@")
    if at < start + 3:
        return token
    return token[:start] + "://" + MARK + token[at:]


_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization: Bearer <token>, Basic <token>
    # A colon may sit between token characters (`Bearer v1:abc...`) but never ends
    # the token, so "Basic usage: run" keeps its words.
    (
        re.compile(
            r"\b(Bearer|Basic)\s+(?=(?:[A-Za-z0-9._~+/=\-]|:(?=[A-Za-z0-9])){6,})"
            r"(?:[A-Za-z0-9._~+/=\-]|:(?=[A-Za-z0-9]))+",
            re.I,
        ),
        r"\1 " + MARK,
    ),
    # Authorization: <scheme> <token> — scrub the token, keep the scheme word, so
    # the value pattern below cannot eat the scheme and leave the token plain.
    (
        re.compile(r"((?:proxy-)?authorization[\"']?\s*[:=]\s*[\"']?" + _AUTH_SCHEMES + r"\s+)[^\s\"',;&}]{6,}", re.I),
        r"\1" + MARK,
    ),
    # Authorization: a scheme not listed above. An unknown scheme cannot be
    # told apart from the token, so nothing of the value survives (checking
    # only the first word let a long scheme be eaten and its token stay).
    (
        re.compile(
            # Possessive quantifiers: backing off the opening quote must not let
            # the value match only the space before it.
            r"((?:proxy-)?authorization[\"']?+\s*+[:=]\s*+[\"']?+)"
            r"(?!(?:(?:Bearer|Basic)|" + _AUTH_SCHEMES + r")\b)[^\r\n\"']+",
            re.I,
        ),
        r"\1" + MARK,
    ),
    # ?key=... &api_key=... &access_token=...
    (
        re.compile(
            r"([?&;](?:key|api[_-]?key|apikey|(?:access|refresh|auth|id)[_-]?token|token"
            r"|(?:client|api)[_-]?secret|secret|password)=)[^&\s\"'<>]+",
            re.I,
        ),
        r"\1" + MARK,
    ),
    # api-key: ..., x-api-key=..., "api_key": "...", Authorization: <raw token>
    (
        re.compile(
            r"((?:x-goog-api-key|x-api-key|x-auth-token|api[_-]?key|(?:access|refresh|auth|id)[_-]?token"
            r"|(?:client|api)[_-]?secret|(?:proxy-)?authorization)[\"']?\s*[:=]\s*[\"']?)"
            r"(?!Bearer\b|Basic\b|" + _AUTH_SCHEMES + r"\b)[^\s\"',;&}]{6,}",
            re.I,
        ),
        r"\1" + MARK,
    ),
    # OpenAI, OpenRouter, Anthropic, DashScope style: sk-..., sk-or-v1-..., sk-ant-...
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"), MARK),
    # Vercel AI Gateway keys
    (re.compile(r"\bvck_[A-Za-z0-9_\-]{16,}"), MARK),
    # Google API keys
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), MARK),
    # Passwords in echoed request bodies or config dumps: "password": "...", passwd=...
    (re.compile(r"((?:password|passwd)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;&}]+", re.I), r"\1" + MARK),
    # Credentials with distinctive prefixes (upstream contribution by prajwalsinha-ai):
    # GitHub (classic and fine-grained), Google OAuth client secrets, AWS access key
    # ids, Slack, GitLab, npm, PyPI and Docker Hub tokens; plus Groq and Hugging Face.
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})"), MARK),
    (re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{28,}"), MARK),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), MARK),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), MARK),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}"), MARK),
    (re.compile(r"\bnpm_[A-Za-z0-9]{36,}\b"), MARK),
    (re.compile(r"\bpypi-[A-Za-z0-9_-]{20,}"), MARK),
    (re.compile(r"\bdckr_(?:pat|oat)_[A-Za-z0-9_-]{27,}"), MARK),
    (re.compile(r"\bgsk_[A-Za-z0-9]{20,}"), MARK),
    (re.compile(r"\bhf_[A-Za-z0-9]{30,}"), MARK),
    # JWTs: three base64url segments, the first carrying the {"alg"... header (eyJ...)
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}"), MARK),
]


def remember_env(name: str) -> None:
    """Treat env var `name` as holding a secret from now on."""
    if name:
        _extra_envs.add(name)


def secret_env_names() -> set[str]:
    """Names of the env vars that hold a secret: the key envs, any named with
    remember_env, and every set *_API_KEY, *_KEY, *_TOKEN or *_SECRET."""
    from skydive.system.config import DEFAULT_KEY_ENVS

    names = {n for envs in DEFAULT_KEY_ENVS.values() for n in envs} | _extra_envs
    names |= {k for k in os.environ if k.upper().endswith(_SECRET_SUFFIXES)}
    return names


def configured_secrets() -> list[str]:
    """Values of every key env var that is set, longest first."""
    values = {os.environ.get(n, "") for n in secret_env_names()}
    return sorted((v for v in values if len(v) >= _MIN_SECRET_LEN), key=len, reverse=True)


def proxy_passwords() -> list[str]:
    """Passwords in the proxies this process would use (the *_PROXY env vars,
    else the macOS system setting), raw and percent-decoded, so an error that
    quotes one outside a URL is still scrubbed."""
    import urllib.request
    from urllib.parse import unquote, urlsplit

    try:
        proxies = urllib.request.getproxies()
    except Exception:
        return []
    out: set[str] = set()
    for url in proxies.values():
        try:
            password = urlsplit(url if "://" in url else f"//{url}").password
        except ValueError:
            continue
        if password:
            out |= {password, unquote(password)}
    return sorted(out)


def secrets_in_use(extra: Sequence[str] = ()) -> list[str]:
    """The values redact replaces: configured key values, the passwords of
    the proxies in use and `extra`, longest first across all of them
    (replacing a short prefix value first would leave the tail of a longer
    secret it prefixes visible). Reading them costs more than the scrub of a
    short text: a caller scrubbing many texts at once (telemetry.scrub) works
    them out once and passes them to each redact."""
    candidates = (*proxy_passwords(), *extra)
    return sorted(
        {*configured_secrets(), *(v for v in candidates if v and len(v) >= _MIN_SECRET_LEN)}, key=len, reverse=True
    )


def redact(text: str, extra: Sequence[str] = (), *, secrets: Sequence[str] | None = None) -> str:
    """`text` with configured key values, the passwords of the proxies in use,
    `extra` values, URL credentials and token shapes scrubbed. `secrets`:
    what secrets_in_use() gave just now, instead of reading them again."""
    if not text:
        return text
    text = text[:MAX_SCAN]
    if secrets is None:
        values = secrets_in_use(extra)
    elif extra:
        values = sorted({*secrets, *(v for v in extra if v and len(v) >= _MIN_SECRET_LEN)}, key=len, reverse=True)
    else:
        values = list(secrets)
    for value in values:
        if value in text:
            text = text.replace(value, MARK)
    if "://" in text:
        text = _TOKEN.sub(_scrub_url_credentials, text)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def error_text(exc: BaseException, limit: int = 500) -> str:
    """`Type: message` for an exception, with secrets scrubbed before it is cut,
    so a truncated key can never survive at the end (idea from upstream #571)."""
    return f"{type(exc).__name__}: {redact(str(exc))}"[:limit]
