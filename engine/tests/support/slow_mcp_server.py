"""A stdio MCP server that takes argv[1] seconds to come up (external-tools tests)."""

import sys
import time

time.sleep(float(sys.argv[1]))

from mcp.server.mcpserver import MCPServer  # noqa: E402

server = MCPServer("slow")


@server.tool()
def ping() -> str:
    """Ping."""
    return "pong"


if __name__ == "__main__":
    server.run("stdio")
