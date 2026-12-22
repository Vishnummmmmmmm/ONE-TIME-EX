"""Mechanical checks on AI-written code. No model has a say in whether work passes."""
from __future__ import annotations

import ast
import copy
import keyword
import math
import sys

ALLOWED_IMPORTS = {
    "base64", "bisect", "calendar", "collections", "copy", "csv", "dataclasses", "datetime", "decimal",
    "enum", "fractions", "functools", "hashlib", "heapq", "html", "io", "itertools", "json", "math",
    "operator", "random", "re", "statistics", "string", "textwrap", "typing", "unicodedata", "urllib.parse",
    "uuid", "__future__",
}
BANNED_NAMES = {
    "eval", "exec", "compile", "open", "input", "__import__", "breakpoint", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "memoryview", "exit", "quit", "help", "__builtins__", "__loader__",
    "__spec__",
}
# Ways to reach the interpreter through an allowed module, such as dataclasses.sys
BANNED_ATTRIBUTES = {"sys", "os", "_os", "_sys", "builtins", "modules", "inspect", "gi_frame", "tb_frame",
                     "f_back", "f_globals", "f_builtins", "f_locals"}
MAX_CODE = 20_000
MAX_LITERAL = 2_000


class Invalid(ValueError):
    pass


def parse_signature(signature: str) -> str:
    """Return the function name, or raise Invalid."""
    try:
        tree = ast.parse(f"def {signature}: pass")
    except (SyntaxError, ValueError):
        raise Invalid('Write the signature like: slugify(text: str) -> str') from None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.FunctionDef) or "\n" in signature:
        raise Invalid("Give one function signature")
    name = tree.body[0].name
    if name.startswith("_") or keyword.issoftkeyword(name) or name in sys.stdlib_module_names \
            or name in sys.builtin_module_names or name in BANNED_NAMES or name in {"js", "pyodide_js"}:
        raise Invalid(f"{name!r} is reserved; choose another function name")
    return name


def clean_case(function: str, raw: dict) -> dict:
    """Check one test case and return it in a standard form.

    A case is a call with literal arguments plus either the literal it should
    return or the exception it should raise. Nothing in it can execute code.
    """
    call = str(raw.get("call") or "").strip()
    expect = str(raw.get("expect") or "").strip()
    raises = str(raw.get("raises") or "").strip()
    if len(call) > MAX_LITERAL or len(expect) > MAX_LITERAL:
        raise Invalid("A test case is too long")
    try:
        node = ast.parse(call, mode="eval").body
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == function):
            raise Invalid(f"Each test must call {function}(...)")
        args = [ast.literal_eval(a) for a in node.args]
        if any(k.arg is None for k in node.keywords):
            raise Invalid("Tests cannot use ** arguments")
        kwargs = {k.arg: ast.literal_eval(k.value) for k in node.keywords}
    except Invalid:
        raise
    except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
        raise Invalid(f"Test calls need plain values as arguments: {call[:80]}") from None
    if bool(expect) == bool(raises):
        raise Invalid("Each test needs either an expected value or an expected error")
    if raises:
        if not raises.isidentifier():
            raise Invalid(f"{raises[:40]!r} is not an error name")
        return {"call": call, "args": repr((args, kwargs)), "raises": raises, "expect": ""}
    try:
        value = ast.literal_eval(expect)
    except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
        raise Invalid(f"The expected value must be a plain Python value: {expect[:80]}") from None
    return {"call": call, "args": repr((args, kwargs)), "expect": repr(value), "raises": ""}


def clean_cases(function: str, raws: list[dict], minimum: int = 3) -> list[dict]:
    cases, seen = [], {}
    for raw in raws:
        case = clean_case(function, raw)
        outcome = (case["expect"], case["raises"])
        if case["args"] in seen:
            if seen[case["args"]] != outcome:
                raise Invalid(f"Two tests disagree about {case['call'][:80]}")
            continue
        seen[case["args"]] = outcome
        cases.append(case)
    if len(cases) < minimum:
        raise Invalid(f"At least {minimum} different tests are needed")
    # Every third test stays hidden from the builder, so it cannot hard-code answers.
    for index, case in enumerate(cases):
        case["hidden"] = index % 3 == 2
    return cases


def same(got, want) -> bool:
    """Equality that keeps True apart from 1 and allows float rounding."""
    if isinstance(got, bool) or isinstance(want, bool):
        return type(got) is type(want) and got == want
    if isinstance(got, float) or isinstance(want, float):
        return isinstance(got, (int, float)) and isinstance(want, (int, float)) \
            and (got == want or math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9))
    if type(got) is not type(want):
        return False
    if isinstance(got, (list, tuple)):
        return len(got) == len(want) and all(map(same, got, want))
    if isinstance(got, dict):
        return got.keys() == want.keys() and all(same(got[k], want[k]) for k in want)
    return got == want


def judge(case: dict, outcome: dict) -> tuple[bool, str]:
    """Compare a sandbox outcome with the approved case. Runs outside the sandbox."""
    if "error" in outcome:
        got = f"{outcome['error']}: {outcome.get('message', '')}".rstrip(": ")
        return bool(case["raises"]) and outcome["error"] == case["raises"], got
    got = outcome["value"]
    if case["raises"]:
        return False, got
    try:
        value = ast.literal_eval(got)
    except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
        return False, got
    return same(value, ast.literal_eval(case["expect"])), got


def inspect_code(code: str, function: str, dependencies: set[str]) -> list[str]:
    """Static safety and shape checks. An empty list means the code is acceptable."""
    if len(code) > MAX_CODE:
        return ["The code is too long"]
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        return [f"The code does not parse: {exc}"]
    problems: list[str] = []
    allowed = ALLOWED_IMPORTS | dependencies
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            problems += [f"import of {a.name!r} is not allowed" for a in node.names if a.name not in allowed]
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module not in allowed:
                problems.append(f"import from {node.module!r} is not allowed")
            problems += [f"import of {a.name!r} is not allowed" for a in node.names
                         if a.name.startswith("_") or a.name in BANNED_ATTRIBUTES]
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            problems.append(f"{node.id!r} is not allowed")
        elif isinstance(node, ast.Attribute) and (node.attr.startswith("__") or node.attr in BANNED_ATTRIBUTES):
            problems.append(f"access to {node.attr!r} is not allowed")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("__") and node.name not in {"__init__", "__post_init__", "__lt__"}:
                problems.append(f"defining {node.name!r} is not allowed")
            if (node.end_lineno or 0) - node.lineno > 80:
                problems.append(f"{node.name!r} is longer than 80 lines; split it up")
    for node in tree.body:
        docstring = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        if not docstring and not isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef,
                                                   ast.Assign, ast.AnnAssign)):
            problems.append(f"line {node.lineno}: only imports, functions, classes and constants may be top-level")
    if not any(isinstance(n, ast.FunctionDef) and n.name == function for n in tree.body):
        problems.append(f"the function {function!r} is missing")
    return sorted(set(problems))


_COMPARE = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt, ast.Eq: ast.NotEq,
            ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
_BINARY = {ast.Add: ast.Sub, ast.Sub: ast.Add, ast.Mult: ast.Add, ast.Div: ast.Mult, ast.FloorDiv: ast.Mult,
           ast.Mod: ast.Mult}


def plant_bugs(code: str, limit: int = 12) -> list[dict]:
    """Make copies of the code with one small bug each, to measure how good the tests are."""
    tree = ast.parse(code)
    sites = []
    for index, node in enumerate(ast.walk(tree)):
        if isinstance(node, ast.Compare) and type(node.ops[0]) in _COMPARE:
            sites.append((index, "flipped a comparison"))
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            sites.append((index, "changed an arithmetic operator"))
        elif isinstance(node, ast.BoolOp):
            sites.append((index, "swapped and/or"))
        elif isinstance(node, ast.Constant) and type(node.value) is int:
            sites.append((index, "changed a number"))
        elif isinstance(node, ast.Return) and node.value is not None:
            sites.append((index, "returned None"))
        elif isinstance(node, ast.If):
            sites.append((index, "skipped a condition"))
    if len(sites) > limit:  # spread the picks across the whole file
        sites = [sites[i * len(sites) // limit] for i in range(limit)]
    bugs = []
    for index, label in sites:
        mutant = copy.deepcopy(tree)
        node = list(ast.walk(mutant))[index]
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Compare):
            node.ops[0] = _COMPARE[type(node.ops[0])]()
        elif isinstance(node, ast.BinOp):
            node.op = _BINARY[type(node.op)]()
        elif isinstance(node, ast.BoolOp):
            node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        elif isinstance(node, ast.Constant):
            node.value += 1
        elif isinstance(node, ast.Return):
            node.value = ast.Constant(None)
        elif isinstance(node, ast.If):
            node.test = ast.Constant(False)
        bugs.append({"line": line, "change": label, "code": ast.unparse(ast.fix_missing_locations(mutant))})
    return bugs
