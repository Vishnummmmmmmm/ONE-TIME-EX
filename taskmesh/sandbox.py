"""Runs generated code in a separate Node process, inside WebAssembly."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

FOLDER = Path(__file__).resolve().parent.parent / "sandbox"


class SandboxError(Exception):
    """The run produced no result: it timed out, crashed or used too much memory."""


class Sandbox:
    def __init__(self, node: str = "node", timeout: float = 60):
        self.node, self.timeout = node, timeout

    def run(self, module: str, variants: list[str], cases: list[dict], dependencies: dict[str, str],
            max_steps: int = 300_000) -> list[list[dict]]:
        payload = json.dumps({"module": module, "variants": variants, "cases": [c["args"] for c in cases],
                              "dependencies": dependencies, "max_steps": max_steps})
        # Only what Node needs to start. API keys and tokens never reach the sandbox.
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
        command = [self.node, "--permission", f"--allow-fs-read={FOLDER}", "--max-old-space-size=512",
                   str(FOLDER / "runner.mjs")]
        try:
            done = subprocess.run(command, input=payload, capture_output=True, text=True, encoding="utf-8",
                                  timeout=self.timeout, env=env, cwd=FOLDER)
        except subprocess.TimeoutExpired:
            raise SandboxError(f"The code did not finish within {self.timeout:.0f} seconds") from None
        except OSError as exc:
            raise RuntimeError(f"Node.js could not be started: {exc}") from exc
        try:
            result = json.loads(done.stdout)
        except ValueError:
            detail = (done.stderr or "").strip().splitlines()
            raise SandboxError("The code crashed the sandbox" + (f": {detail[-1][:200]}" if detail else "")) from None
        if len(result) != len(variants) or any(len(rows) != len(cases) for rows in result):
            raise SandboxError("The sandbox returned an incomplete result")
        return result

    def ready(self) -> bool:
        try:
            case = {"args": "([], {})"}
            return self.run("ping", ["def ping():\n    return 1\n"], [case], {}) == [[{"value": "1"}]]
        except (SandboxError, RuntimeError):
            return False
