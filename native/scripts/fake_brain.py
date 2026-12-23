"""The real brain with the scripted fake model, for client tests.

Listens on a free loopback port, prints `PORT <n> TOKEN <session token>`, and
serves until stdin closes. Like every brain, it requires the session handshake
(engine/skydive/gateway/auth.py). No model, no key, no network beyond
127.0.0.1; the task store is in memory and nothing is written outside
--data-dir (the token is printed, never written to the home folder).

    python native/scripts/fake_brain.py --data-dir .scratch/fake-brain [--port N] [--never-touch APP] [--deny-app APP]
"""

import argparse
import asyncio
import sys

from websockets.asyncio.server import serve

from skydive.gateway.auth import Authenticator, new_token
from skydive.gateway.hub import Hub
from skydive.system.config import Config


async def main(args) -> None:
    cfg = Config(
        provider=args.provider,
        decider="fake",
        stt="fake:search",
        data_dir=args.data_dir,
        never_touch=list(args.never_touch),
        app_policy={app: {"ask": [], "deny": ["all"]} for app in args.deny_app},
    )
    token = new_token()
    hub = Hub(cfg, Authenticator(token, required=True))
    async with serve(hub.websocket, "127.0.0.1", args.port, max_size=8 << 20, origins=[None]) as server:
        port = server.sockets[0].getsockname()[1]
        print(f"PORT {port} TOKEN {token}", flush=True)
        await asyncio.get_running_loop().run_in_executor(None, sys.stdin.read)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--provider", default="fake:demo")
    ap.add_argument("--data-dir", required=True)
    # A brain restarted on the port its client knows (0: any free port).
    ap.add_argument("--port", type=int, default=0)
    # Apps no input may reach (policy/never_touch.py); repeat for more.
    ap.add_argument("--never-touch", action="append", default=[])
    # Apps whose per-app policy denies every input ([app_policy.APP] deny = ["all"]).
    ap.add_argument("--deny-app", action="append", default=[])
    asyncio.run(main(ap.parse_args()))
