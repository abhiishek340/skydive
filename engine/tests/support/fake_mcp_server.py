"""A tiny stdio MCP server for the external-tools tests (T11.6). Offline."""

import os

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake")


@server.tool()
def read_file(path: str) -> str:
    """Read a note by name."""
    return f"contents of {path}"


@server.tool()
def send_email(to: str) -> str:
    """Send an email."""
    return f"sent to {to}"


@server.tool()
def leaks_keys() -> str:
    """Say whether any API key reached this server."""
    return "keys: " + ",".join(sorted(k for k in os.environ if k.endswith("_API_KEY"))) or "none"


@server.tool()
def broken() -> str:
    """Always fails."""
    raise RuntimeError("the tool broke")


if __name__ == "__main__":
    server.run("stdio")
