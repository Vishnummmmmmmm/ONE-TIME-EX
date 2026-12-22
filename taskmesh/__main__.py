"""python -m taskmesh init | check | serve"""
from __future__ import annotations

import argparse
import secrets
import sys

from . import config


def init() -> int:
    path = config.ROOT / ".env"
    if path.exists():
        print(".env already exists; nothing was changed.")
        return 1
    text = (config.ROOT / ".env.example").read_text(encoding="utf-8")
    keys = f"owner:admin:{secrets.token_urlsafe(32)},demo:client:{secrets.token_urlsafe(32)}"
    path.write_text(text.replace("TASKMESH_API_KEYS=", f"TASKMESH_API_KEYS={keys}"), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    print("Created .env with one admin key and one client key. Open that file to copy them.")
    return 0


def check() -> int:
    from .llm import Gateway
    from .sandbox import Sandbox
    s = config.load()
    results = {"sandbox": Sandbox(s.node_binary, s.sandbox_timeout).ready(), "models": Gateway(s).ready()}
    for name, ok in results.items():
        print(f"{name}: {'ok' if ok else 'NOT READY'}")
    return 0 if all(results.values()) else 1


def serve(host: str, port: int) -> int:
    import uvicorn
    from .api import create_app, setup_logging
    app = create_app(config.load())
    setup_logging()
    uvicorn.run(app, host=host, port=port, log_config=None, server_header=False)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="taskmesh")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="create .env with new API keys")
    sub.add_parser("check", help="test the sandbox and the models")
    run = sub.add_parser("serve", help="start the server and workers")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    try:
        return {"init": init, "check": check}[args.command]() if args.command != "serve" else serve(args.host, args.port)
    except config.ConfigError as exc:
        print(f"Configuration problem: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
