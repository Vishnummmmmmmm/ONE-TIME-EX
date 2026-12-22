import pytest

from taskmesh import agents, checks


@pytest.mark.parametrize("line", [
    "import os", "import subprocess", "import js", "from pyodide.code import run_js", "from . import x",
    "x = eval('1')", "x = open('f')", "x = ().__class__", "x = getattr(str, 'a')", "import dataclasses\nx = dataclasses.sys",
    "from dataclasses import sys", "print('hi')", "while True: pass",
])
def test_unsafe_code_is_refused(line):
    assert checks.inspect_code(f"{line}\ndef f():\n    return 1\n", "f", set())


def test_normal_code_is_accepted():
    code = '"""Doc."""\nimport re\nfrom math import sqrt\nX = 3\ndef f(a):\n    return re.sub("a", "b", a)\n'
    assert checks.inspect_code(code, "f", set()) == []
    assert checks.inspect_code(code, "g", set()) == ["the function 'g' is missing"]


@pytest.mark.parametrize("case", [
    {"call": "f(__import__('os'))", "expect": "1"}, {"call": "g(1)", "expect": "1"}, {"call": "f(1)"},
    {"call": "f(1)", "expect": "1", "raises": "ValueError"}, {"call": "f(1)", "expect": "exit()"},
    {"call": "f(1)", "raises": "a b"}, {"call": "f(**{})", "expect": "1"}, {"call": "f(1); f(2)", "expect": "1"},
])
def test_bad_cases_are_refused(case):
    with pytest.raises(checks.Invalid):
        checks.clean_case("f", case)


def test_contradicting_and_repeated_cases():
    one, two, three = ({"call": f"f({i})", "expect": "1"} for i in range(3))
    assert len(checks.clean_cases("f", [one, one, two, three])) == 3
    with pytest.raises(checks.Invalid, match="disagree"):
        checks.clean_cases("f", [one, two, three, {"call": "f( 0 )", "expect": "2"}])


@pytest.mark.parametrize("got, want, equal", [
    (1, True, False), (True, True, True), (0.1 + 0.2, 0.3, True), (1, 1.0, True), ([1], (1,), False),
    ({"a": 1}, {"a": True}, False), ("1", 1, False), (None, None, True), ([[1, 2.0]], [[1, 2]], True),
])
def test_same(got, want, equal):
    assert checks.same(got, want) is equal


def test_planted_bugs_differ_from_the_original():
    code = "def f(a, b):\n    if a > b and b != 0:\n        return a + 1\n    return b\n"
    bugs = checks.plant_bugs(code)
    assert len(bugs) >= 6 and len({b["code"] for b in bugs}) == len(bugs)
    assert all(b["code"].strip() != code.strip() for b in bugs)
    assert len(checks.plant_bugs("def f(a):\n" + "    a = a + 1\n" * 40 + "    return a\n")) == 12


def test_reading_model_replies():
    reply = "Sure!\n```python\ndef f(a):\n    return a\n\nprint(f(1))\nif __name__ == '__main__':\n    f(2)\n```\nDone"
    assert "print" not in agents.read_code(reply) and "def f(a)" in agents.read_code(reply)
    assert agents.read_code("def f():\n    return 1") == "def f():\n    return 1\n"
    with pytest.raises(checks.Invalid):
        agents.read_cases("f", "not json")
    with pytest.raises(checks.Invalid):
        agents.read_cases("f", '{"cases": [1, null, {"call": "f(1)", "expect": "1", "raises": ""}]}')


def test_errors_the_specification_never_mentions_are_dropped():
    import json
    raws = [{"call": f"f({i})", "expect": "1", "raises": ""} for i in range(3)]
    raws += [{"call": "f(-1)", "expect": "", "raises": e} for e in ("KeyError",)]
    raws += [{"call": "f(-2)", "expect": "", "raises": "ValueError"}]
    cases = agents.read_cases("f", json.dumps({"cases": raws}), "Raise ValueError when negative.")
    assert [c["raises"] for c in cases] == ["", "", "", "ValueError"]
