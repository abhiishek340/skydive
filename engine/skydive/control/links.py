"""URL rules for open. No DNS, network calls or application lookup."""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

# A Windows drive path (C:\\Users, D:/x) is a folder, not a one-letter scheme.
SCHEME = re.compile(r"^(?![a-zA-Z]:[\\/])[a-zA-Z][a-zA-Z0-9+.-]*:")
# Never infer a web address from an absolute path or an application suffix.
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", re.I | re.ASCII)
REFUSED = "open_scheme_refused: use an HTTP or HTTPS link or a mailto draft"
INVALID = "open_invalid_url: check the address and encode spaces as %20"


# Endings that make a bare `name.tld` a web address. Anything else (zoom.us,
# main.py, photo.png, Notes.app) is an app or file name the client resolves.
WEB_TLDS = frozenset({"com", "org", "net", "io", "dev", "ai", "co", "edu", "gov", "info"})
# Two-letter endings are country codes (example.de, bit.ly), except these,
# which are far more often file extensions (or, for us, the Zoom app's name
# zoom.us). Such a site still opens with www., a path or a scheme.
NOT_WEB_2 = frozenset(
    {"py", "md", "rs", "js", "ts", "sh", "go", "pl", "rb", "cs", "kt", "hs", "ml", "mm", "cc", "hh", "el", "ex"}
    | {"fs", "jl", "pm", "sc", "tf", "vb", "ui", "db", "gz", "xz", "bz", "so", "ps", "us"}
)


def instant_link(name: str) -> str | None:
    """Recognize explicit schemes even when invalid, so the planner never retries them.

    A name without a scheme is a web address only when it is shaped like a
    domain and also has a path (`example.com/a`), starts with `www.`, or ends
    in a common web ending (WEB_TLDS, or a two-letter country code not in
    NOT_WEB_2). So `open github.com` opens the site, while `open zoom.us`,
    `open main.py` and `open photo.png` open the app or file."""
    host = re.split(r"[/#?]", name, maxsplit=1)[0]
    domain, _, port = host.partition(":")
    low = domain.lower()
    # Preserve bundle identifiers and common local names such as Notes.app.
    local = low.startswith(("com.", "org.", "net.", "io.")) and domain.count(".") >= 2
    local |= low.endswith((".app", ".exe", ".txt", ".md", ".pdf", ".docx", ".xlsx"))
    tld = low.rpartition(".")[2]
    web = name[len(host) :].startswith("/") or low.startswith("www.") or tld in WEB_TLDS
    web |= len(tld) == 2 and tld not in NOT_WEB_2
    if not local and web and _DOMAIN.fullmatch(domain) and (not port or port.isdecimal()):
        return "https://" + name
    if SCHEME.match(name):
        return name
    return None


def link_error(name: str) -> str | None:
    """Plain app and folder names are resolved by the client as before."""
    name = name.strip()
    if not SCHEME.match(name):
        return None
    if name.partition(":")[0].lower() not in {"http", "https", "mailto"}:
        return REFUSED
    if re.search(r'[\s\\"<>]|%(?![0-9a-fA-F]{2})', name) or not unquote(name).isprintable():
        return INVALID
    try:
        url = urlsplit(name)
        if url.scheme == "mailto":
            # Only ordinary draft fields. Never allow arbitrary mail-client options.
            if name[7:].startswith("//") or "#" in name or not re.fullmatch(r"[^@/:,;?&%]+@[\w.-]+", url.path):
                return INVALID
            if url.query and any(
                field.partition("=")[0].lower() not in {"subject", "body"} or "=" not in field
                for field in url.query.split("&")
            ):
                return INVALID
        elif not url.hostname or "@" in url.netloc or "%" in url.netloc or url.port == 0 or url.netloc.endswith(":"):
            return INVALID
    except ValueError:
        return INVALID
    return None
