import json
import sys
import types

from taskmesh import agents
from taskmesh.config import Identity, Settings
from taskmesh.db import Database
from taskmesh.engine import Engine
from taskmesh.llm import Reply

ADMIN, ACME, OTHER = "a" * 30, "b" * 30, "c" * 30
ADD = {"signature": "add(a: int, b: int) -> int", "description": "Return the sum of two integers."}
ADD_CASES = [{"call": "add(1, 2)", "expect": "3"}, {"call": "add(0, 0)", "expect": "0"},
             {"call": "add(-4, 1)", "expect": "-3"}]
TWICE = {"signature": "twice(a: int) -> int", "description": "Return twice the number, using add.", "depends_on": ["add"]}
TWICE_CASES = [{"call": f"twice({n})", "expect": str(2 * n)} for n in (1, 5, -3)]
GOOD = {"add": "```python\ndef add(a, b):\n    return a + b\n```",
        "twice": "```python\nfrom add import add\n\ndef twice(a):\n    return add(a, a)\n```"}
BAD = "```python\ndef add(a, b):\n    return a - b\n```"


class FakeGateway:
    """Answers from a script, so engine tests need no model."""

    def __init__(self, builds=None, tests=None, tokens=500):
        self.builds = builds or {k: [v] for k, v in GOOD.items()}
        self.tests = tests or {"add": [ADD_CASES], "twice": [TWICE_CASES]}
        self.tokens, self.prompts, self.hook = tokens, [], None

    def model_for(self, role):
        return f"fake-{role}"

    def ready(self):
        return True

    def chat(self, role, system, user, temperature, schema=None):
        self.prompts.append((role, user))
        if self.hook:
            self.hook(role, user)
        name = user.split("def ")[1].split("(")[0] if role == "builder" else user.split("Function: ")[1].split("(")[0]
        script = (self.builds if role == "builder" else self.tests)[name]
        answer = script.pop(0) if len(script) > 1 else script[0]
        if isinstance(answer, Exception):
            raise answer
        return Reply(answer if isinstance(answer, str) else json.dumps({"cases": answer}), self.tokens)


class FakeSandbox:
    """Runs the tests' own trusted code in this process. The real one has its own tests."""

    def run(self, module, variants, cases, dependencies, max_steps=0):
        out = []
        for code in variants:
            spaces = {}
            try:
                for name, source in {**dependencies, module: code}.items():
                    spaces[name] = types.ModuleType(name)
                    sys.modules[name] = spaces[name]
                    exec(source, spaces[name].__dict__)
                rows = []
                for case in cases:
                    args, kwargs = eval(case["args"])
                    try:
                        rows.append({"value": repr(getattr(spaces[module], module)(*args, **kwargs))})
                    except Exception as exc:
                        rows.append({"error": type(exc).__name__, "message": str(exc)})
                out.append(rows)
            finally:
                for name in spaces:
                    sys.modules.pop(name, None)
        return out


def settings(tmp_path, **changes):
    return Settings(**{"db_path": tmp_path / "t.db", "api_keys": {
        ADMIN: Identity("owner", "admin"), ACME: Identity("acme", "client"), OTHER: Identity("other", "client")},
        **changes})


def make(tmp_path, gateway=None, credits=1000, **changes):
    s = settings(tmp_path, **changes)
    engine = Engine(s, Database(s.db_path), gateway or FakeGateway(), FakeSandbox())
    if credits:
        engine.add_credits("acme", credits, "owner")
    return engine


def drain(engine, limit=200):
    for _ in range(limit):
        if not engine.step():
            return
    raise AssertionError("the engine never became idle")


def nodes(engine, job):
    with engine.db.read() as c:
        return {r["id"]: dict(r) for r in c.execute("SELECT * FROM nodes WHERE job_id=?", (job,))}
