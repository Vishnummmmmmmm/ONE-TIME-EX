"""The two model-backed agents and the mechanical checker."""
from __future__ import annotations

import ast
import json
import re

from . import checks
from .sandbox import Sandbox, SandboxError

CASE_SCHEMA = {
    "type": "object",
    "properties": {"cases": {"type": "array", "minItems": 5, "maxItems": 9, "items": {
        "type": "object",
        "properties": {"call": {"type": "string"}, "expect": {"type": "string"}, "raises": {"type": "string"}},
        "required": ["call", "expect", "raises"], "additionalProperties": False}}},
    "required": ["cases"], "additionalProperties": False,
}

TESTER = """You write test cases for one Python function from its specification. You never see the code.
Reply with JSON: {"cases": [{"call": ..., "expect": ..., "raises": ...}]}
- call: a Python call with literal arguments, for example "add(2, 3)"
- expect: the exact Python literal it returns, for example "5" or "'text'" (strings need quotes)
- raises: normally "". If the specification says an error is raised, put its name here and leave expect "".
Write 6 different cases: normal use, edge cases, and errors the specification mentions.
Work out each expected value carefully from the specification. Do not test anything it does not define."""

BUILDER = """You write one small, correct Python function from a specification.
Rules:
- Reply with a single ```python code block and nothing else.
- Use exactly the given signature. Return the result; do not print.
- Use only the Python standard library. No file, network, eval or exec access.
- Implement the general rule in the specification. Never hard-code the examples."""


def tester_prompt(module: dict, feedback: str | None) -> tuple[str, str]:
    text = f"Function: {module['signature']}\n\nSpecification:\n{module['description']}"
    if feedback:
        text += f"\n\nYour last answer could not be used: {feedback}"
    return TESTER, text


def builder_prompt(module: dict, cases: list[dict], dependencies: list[dict], feedback: str | None,
                   previous: str | None) -> tuple[str, str]:
    parts = [f"Signature: def {module['signature']}", f"Specification:\n{module['description']}"]
    if dependencies:
        parts.append("Already built. Import and use where helpful:\n" + "\n".join(
            f"from {d['name']} import {d['name']}  # {d['signature']}" for d in dependencies))
    shown = [f"{c['call']} raises {c['raises']}" if c["raises"] else f"{c['call']} == {c['expect']}"
             for c in cases if not c["hidden"]]
    parts.append("Examples:\n" + "\n".join(shown))
    if previous and feedback:
        parts.append(f"Your previous attempt was rejected:\n```python\n{previous}\n```")
    if feedback:
        parts.append(f"Fix this:\n{feedback}")
    return BUILDER, "\n\n".join(parts)


def read_cases(function: str, text: str, description: str = "") -> list[dict]:
    """Keep the usable cases from the tester's reply; raise Invalid if too few remain."""
    try:
        raws = json.loads(text)["cases"]
    except (ValueError, KeyError, TypeError):
        raise checks.Invalid("the reply was not the requested JSON") from None
    good, last = [], "there were no cases"
    for raw in raws if isinstance(raws, list) else []:
        try:
            if not isinstance(raw, dict):
                raise checks.Invalid("a case was not an object")
            if raw.get("raises") and raw.get("expect"):
                raw = {**raw, "expect": ""} if str(raw["raises"]).endswith("Error") else {**raw, "raises": ""}
            case = checks.clean_case(function, raw)
            if case["raises"] and description and case["raises"].lower() not in description.lower():
                raise checks.Invalid(f"the specification never mentions {case['raises']}")
            good.append(case)
        except checks.Invalid as exc:
            last = str(exc)
    try:
        return checks.clean_cases(function, good)
    except checks.Invalid as exc:
        raise checks.Invalid(f"{exc}. Problem found: {last}") from None


def read_code(text: str) -> str:
    blocks = re.findall(r"```(?:python|py)?[ \t]*\n(.*?)(?:```|\Z)", text, re.S)
    code = max(blocks, key=len) if blocks else text
    try:  # drop example calls and prints that models like to add at the bottom
        tree = ast.parse(code)
        keep = [n for n in tree.body if not (isinstance(n, ast.If) or (
            isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)))]
        if len(keep) != len(tree.body):
            tree.body = keep
            code = ast.unparse(tree)
    except (SyntaxError, ValueError, RecursionError):
        pass
    return code.strip() + "\n"


def check_code(sandbox: Sandbox, module: dict, code: str, cases: list[dict], dependencies: dict[str, str]) -> dict:
    """Return a report. report["feedback"] is what the builder is told, without hidden tests."""
    name = module["name"]
    report = {"passed": False, "problems": checks.inspect_code(code, name, set(dependencies)), "cases": [],
              "bugs": None, "feedback": ""}
    if report["problems"]:
        report["feedback"] = "\n".join(report["problems"])
        return report
    try:
        rows = sandbox.run(name, [code], cases, dependencies)[0]
    except SandboxError as exc:
        report["problems"] = [str(exc)]
        report["feedback"] = str(exc)
        return report
    notes, hidden = [], 0
    for case, outcome in zip(cases, rows):
        ok, got = checks.judge(case, outcome)
        report["cases"].append({"call": case["call"], "want": case["raises"] or case["expect"], "got": got,
                                "ok": ok, "hidden": case["hidden"]})
        if not ok and case["hidden"]:
            hidden += 1
        elif not ok:
            want = f"raise {case['raises']}" if case["raises"] else f"return {case['expect']}"
            notes.append(f"{case['call']} should {want}, but gave {got}")
    if hidden:
        notes.append(f"{hidden} hidden test(s) also failed. Re-read the specification and cover every rule in it.")
    report["feedback"] = "\n".join(notes)
    report["passed"] = not notes
    if report["passed"]:
        report["bugs"] = measure_tests(sandbox, name, code, cases, dependencies)
    return report


def measure_tests(sandbox: Sandbox, name: str, code: str, cases: list[dict], dependencies: dict[str, str]) -> dict:
    """Plant small bugs and count how many the approved tests catch."""
    bugs = checks.plant_bugs(code)
    if not bugs:
        return {"planted": 0, "caught": 0, "missed": []}
    try:
        results = sandbox.run(name, [b["code"] for b in bugs], cases, dependencies, max_steps=50_000)
    except SandboxError as exc:
        return {"planted": len(bugs), "caught": None, "missed": [], "note": str(exc)}
    missed = [{"line": bug["line"], "change": bug["change"]} for bug, rows in zip(bugs, results)
              if all(checks.judge(case, row)[0] for case, row in zip(cases, rows))]
    return {"planted": len(bugs), "caught": len(bugs) - len(missed), "missed": missed}
