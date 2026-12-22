"""Attacks on the real sandbox. These skip the static checks on purpose, to prove the second wall holds."""
import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from taskmesh import agents, checks
from taskmesh.sandbox import FOLDER, Sandbox, SandboxError

pytestmark = pytest.mark.skipif(not (FOLDER / "node_modules" / "pyodide").exists(), reason="run npm ci in sandbox/")


def run(body, timeout=40):
    code = "def f():\n" + "".join(f"    {line}\n" for line in body.splitlines())
    return Sandbox(timeout=timeout).run("f", [code], [{"args": "([], {})"}], {})[0][0]


def js(expression):
    return f"import js\nreturn str(js.Object.constructor({'return ' + expression!r})())"


def test_attacks_are_contained():
    hits, server = [], socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def listen():
        while True:
            try:
                server.accept()[0].close()
                hits.append(1)
            except OSError:
                return
    threading.Thread(target=listen, daemon=True).start()
    module = "process.getBuiltinModule"
    attacks = {
        "control": js("1+1"),
        "process": js(f"{module}('child_process').execSync('whoami').toString()"),
        "write": js(f"{module}('fs').writeFileSync('pwned.txt','x')"),
        "read": js(f"{module}('fs').readFileSync('../.gitignore','utf8')"),
        "network": js("process.permission.has('net')"),
        "socket": f"import urllib.request\nreturn urllib.request.urlopen('http://127.0.0.1:{port}').status",
        "secrets": js("JSON.stringify(Object.keys(process.env))"),
        "loop": "while True: pass",
        "recursion": "def g(): return g()\nreturn g()",
    }
    with ThreadPoolExecutor(3) as pool:
        got = dict(zip(attacks, pool.map(run, attacks.values())))
    server.close()
    assert got["control"] == {"value": "'2'"}  # proves the attacks really reach JavaScript
    assert all("restricted" in got[k]["message"] for k in ("process", "write", "read")), got
    assert got["network"] == {"value": "'False'"}
    assert "error" in got["socket"] and not hits
    assert not any(word in got["secrets"]["value"].upper() for word in ("TOKEN", "KEY", "SECRET", "TASKMESH"))
    assert got["loop"]["error"] == "StepLimit" and got["recursion"]["error"] == "RecursionError"


def test_runaway_code_is_killed():
    with pytest.raises(SandboxError):
        run("return 10 ** 10 ** 9", timeout=8)


def test_real_check_and_planted_bugs():
    cases = checks.clean_cases("grade", [{"call": "grade(50)", "expect": "'pass'"}, {"call": "grade(49)", "expect": "'fail'"},
                                         {"call": "grade('x')", "raises": "TypeError"}])
    code = "from limit import limit\ndef grade(n):\n    if n >= limit():\n        return 'pass'\n    return 'fail'\n"
    report = agents.check_code(Sandbox(), {"name": "grade"}, code, cases, {"limit": "def limit():\n    return 50\n"})
    assert report["passed"], report
    assert report["bugs"]["planted"] == report["bugs"]["caught"] == 4
