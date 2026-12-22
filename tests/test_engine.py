import json
import threading
import time
import zipfile
from io import BytesIO

import pytest

from helpers import ADD, ADD_CASES, BAD, GOOD, TWICE, FakeGateway, drain, make, nodes
from taskmesh import ledger
from taskmesh.checks import Invalid
from taskmesh.engine import MAX_LOST, Conflict
from taskmesh.llm import ModelError


def balance(engine, account):
    with engine.db.read() as c:
        assert ledger.audit(c)["ok"]
        return ledger.balance(c, account)


def submit(engine, *modules, budget=400):
    return engine.submit("acme", "Test job", list(modules or [ADD]), budget, "acme")


def to_review(engine, job):
    drain(engine)
    engine.decide(job, "gate:scope", "approve", "owner")
    drain(engine)


def test_whole_job_with_a_dependency(tmp_path):
    engine = make(tmp_path)
    job = submit(engine, TWICE, ADD)  # deliberately listed in the wrong order
    assert balance(engine, "client:acme") == 600
    drain(engine)
    state = nodes(engine, job)
    assert state["gate:scope"]["status"] == "waiting" and state["build:add"]["status"] == "pending"
    engine.decide(job, "gate:scope", "approve", "owner")
    drain(engine)
    state = nodes(engine, job)
    assert state["build:twice"]["started"] >= state["check:add"]["finished"]
    engine.decide(job, "gate:review", "approve", "owner")
    drain(engine)
    engine.decide(job, "gate:release", "approve", "owner")
    with engine.db.read() as c:
        row = c.execute("SELECT * FROM jobs").fetchone()
    assert row["status"] == "released"
    files = zipfile.ZipFile(BytesIO(row["artifact"])).namelist()
    assert files == ["add.py", "conftest.py", "report.json", "tests/test_add.py", "tests/test_twice.py", "twice.py"]
    spent = balance(engine, ledger.spent(job))
    assert spent == 20  # four calls of 500 tokens
    assert balance(engine, "client:acme") == 1000 - spent


def test_failed_check_goes_back_with_feedback_then_passes(tmp_path):
    gateway = FakeGateway(builds={"add": [BAD, GOOD["add"]]})
    engine = make(tmp_path, gateway)
    job = submit(engine)
    to_review(engine, job)
    state = nodes(engine, job)
    assert state["gate:review"]["status"] == "waiting" and state["build:add"]["attempt"] == 1
    retry = gateway.prompts[-1][1]
    assert "add(1, 2) should return 3, but gave -1" in retry
    assert "add(-4, 1)" not in retry and "hidden test" in retry  # the hidden case is never shown


def test_three_failures_stop_for_a_human_who_can_allow_more(tmp_path):
    gateway = FakeGateway(builds={"add": [BAD, BAD, BAD, GOOD["add"]]})
    engine = make(tmp_path, gateway)
    job = submit(engine)
    to_review(engine, job)
    assert nodes(engine, job)["build:add"]["status"] == "blocked"
    assert sum(r == "builder" for r, _ in gateway.prompts) == 3
    engine.decide(job, "build:add", "retry", "owner", note="add means plus")
    drain(engine)
    assert "add means plus" in gateway.prompts[-1][1]
    assert nodes(engine, job)["gate:review"]["status"] == "waiting"


def test_overrun_pauses_before_spending_more(tmp_path):
    gateway = FakeGateway(builds={"add": [BAD, GOOD["add"]]}, tokens=20_000)  # 200 credits a call
    engine = make(tmp_path, gateway)
    job = submit(engine, dict(ADD, cases=ADD_CASES), budget=200)
    to_review(engine, job)
    step = nodes(engine, job)["build:add"]
    assert step["status"] == "blocked" and "Over budget" in step["reason"]
    assert balance(engine, ledger.spent(job)) == 200  # never more than the job owns
    engine.decide(job, "build:add", "retry", "owner", credits=300)
    drain(engine)
    assert nodes(engine, job)["gate:review"]["status"] == "waiting"
    assert balance(engine, "client:acme") == 500


def test_job_without_enough_credits_is_refused_whole(tmp_path):
    engine = make(tmp_path, credits=100)
    with pytest.raises(ledger.InsufficientCredits):
        submit(engine)
    assert balance(engine, "client:acme") == 100
    with engine.db.read() as c:
        assert not c.execute("SELECT 1 FROM jobs").fetchone() and not c.execute("SELECT 1 FROM nodes").fetchone()


def test_lost_worker_is_replaced_and_its_late_answer_ignored(tmp_path):
    gateway = FakeGateway()
    engine = make(tmp_path, gateway, lease_seconds=0.05)
    job = submit(engine)
    calls = []

    def hang(role, user):
        calls.append(role)
        if len(calls) == 1:
            time.sleep(0.2)
            engine.step()  # a second worker takes over while the first is still busy
    gateway.hook = hang
    engine.step()
    state = nodes(engine, job)["tests:add"]
    assert state["status"] == "done" and state["lost"] == 1
    assert state["spent"] == 5 and balance(engine, ledger.spent(job)) == 5  # charged once, not twice


def test_step_that_keeps_killing_workers_is_parked(tmp_path):
    engine = make(tmp_path, lease_seconds=0.001)
    job = submit(engine)
    for _ in range(MAX_LOST + 1):
        engine._claim()
        time.sleep(0.01)
    assert nodes(engine, job)["tests:add"]["status"] == "blocked"


def test_model_outage_is_retried_without_charge(tmp_path):
    gateway = FakeGateway(tests={"add": [ModelError("down"), ADD_CASES]})
    engine = make(tmp_path, gateway)
    job = submit(engine)
    engine.step()
    state = nodes(engine, job)["tests:add"]
    assert state["status"] == "pending" and state["not_before"] > time.time() and state["spent"] == 0
    with engine.db.write() as c:
        c.execute("UPDATE nodes SET not_before=0")
    drain(engine)
    assert nodes(engine, job)["gate:scope"]["status"] == "waiting"


def test_cancel_while_a_model_is_answering(tmp_path):
    gateway = FakeGateway()
    engine = make(tmp_path, gateway)
    job = submit(engine)
    gateway.hook = lambda *_: engine.cancel(job, "acme")
    engine.step()
    assert balance(engine, "client:acme") == 1000
    assert nodes(engine, job)["tests:add"]["status"] == "cancelled"
    with pytest.raises(Conflict):
        engine.decide(job, "gate:scope", "approve", "owner")


def test_edited_tests_are_what_the_code_must_pass(tmp_path):
    engine = make(tmp_path)
    job = submit(engine)
    drain(engine)
    with pytest.raises(Invalid):
        engine.decide(job, "gate:scope", "approve", "owner", cases={"add": ADD_CASES[:1]})
    wrong = [*ADD_CASES, {"call": "add(1, 1)", "expect": "3"}]
    engine.decide(job, "gate:scope", "approve", "owner", cases={"add": wrong})
    drain(engine)
    assert nodes(engine, job)["build:add"]["status"] == "blocked"


def test_review_send_back_rebuilds_dependents(tmp_path):
    gateway = FakeGateway()
    engine = make(tmp_path, gateway)
    job = submit(engine, ADD, TWICE)
    to_review(engine, job)
    before = len(gateway.prompts)
    with pytest.raises(Invalid):
        engine.decide(job, "gate:review", "send_back", "owner")
    engine.decide(job, "gate:review", "send_back", "owner", note="Add a docstring", modules=["add"])
    drain(engine)
    redo = gateway.prompts[before:]
    assert len(redo) == 2 and all("Add a docstring" in p for _, p in redo)
    assert nodes(engine, job)["gate:review"]["status"] == "waiting"


def test_release_cannot_be_approved_early_or_twice(tmp_path):
    engine = make(tmp_path)
    job = submit(engine)
    with pytest.raises(Conflict):
        engine.decide(job, "gate:release", "approve", "owner")
    drain(engine)
    engine.decide(job, "gate:scope", "approve", "owner")
    with pytest.raises(Conflict):
        engine.decide(job, "gate:scope", "approve", "owner")


@pytest.mark.parametrize("modules, words", [
    ([dict(ADD, depends_on=["twice"]), TWICE], "loop"),
    ([dict(ADD, depends_on=["missing"])], "not in this job"),
    ([ADD, ADD], "same name"),
    ([dict(ADD, signature="os(x)")], "reserved"),
    ([dict(ADD, signature="add(a): import os\ndef x()")], "signature"),
])
def test_bad_graphs_are_refused(tmp_path, modules, words):
    with pytest.raises(Invalid, match=words):
        submit(make(tmp_path), *modules)


def test_many_jobs_run_at_once_and_all_finish(tmp_path):
    engine = make(tmp_path, FakeGateway(), credits=10_000, workers=4)
    jobs = [submit(engine, ADD, TWICE) for _ in range(12)]
    engine.start()
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            with engine.db.read() as c:
                waiting = c.execute("SELECT job_id, id FROM nodes WHERE status='waiting'").fetchall()
                left = c.execute("SELECT COUNT(*) FROM jobs WHERE status='active'").fetchone()[0]
            if not left:
                break
            for job, gate in waiting:
                engine.decide(job, gate, "approve", "owner")
            time.sleep(0.05)
        assert left == 0 and engine.alive()
    finally:
        engine.stop()
    assert balance(engine, "client:acme") == 10_000 - 12 * 20
    assert len({threading.get_ident()}) == 1 and len(jobs) == 12


def test_killed_server_process_resumes(tmp_path):
    """Kill a real process in the middle of a step, then finish the job in a new one."""
    import subprocess
    import sys
    from pathlib import Path
    engine = make(tmp_path, lease_seconds=1)
    job = submit(engine)
    script = ("import sys,time\nfrom pathlib import Path\nfrom helpers import *\n"
              "g=FakeGateway()\ndef hook(*_):\n    print('busy',flush=True); time.sleep(60)\ng.hook=hook\n"
              "make(Path(sys.argv[1]),g,credits=0,lease_seconds=1).step()\n")
    here = Path(__file__).parent
    p = subprocess.Popen([sys.executable, "-c", f"import sys; sys.path[:0]=[{str(here)!r},{str(here.parent)!r}]\n" + script,
                          str(tmp_path)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "busy"
    p.kill()
    p.wait()
    assert nodes(engine, job)["tests:add"]["status"] == "running"
    time.sleep(1.1)
    to_review(engine, job)
    state = nodes(engine, job)
    assert state["gate:review"]["status"] == "waiting" and state["tests:add"]["lost"] == 1
    assert balance(engine, ledger.spent(job)) == 10
    assert json.loads(state["tests:add"]["result"])["cases"]
