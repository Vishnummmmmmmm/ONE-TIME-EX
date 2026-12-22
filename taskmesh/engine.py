"""The DAG engine: many jobs at once, durable steps, human gates, loop-backs.

Every job becomes a graph:

    tests:a ─┐               ┌─ build:a ─ check:a ─┬─ build:c ─ check:c ─┐
    tests:b ─┼─ gate:scope ──┤                     │                     ├─ gate:review ─ package ─ gate:release
    tests:c ─┘               └─ build:b ─ check:b ─┴─────────────────────┘

A worker leases a step, does the slow part outside any transaction, then commits
the result and its cost together, but only if it still holds the lease. If the
process dies, the lease runs out and another worker repeats the step.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import threading
import time
import uuid
import zipfile

from . import agents, checks, ledger
from .config import Settings
from .db import Database
from .llm import Gateway, ModelError
from .sandbox import Sandbox

log = logging.getLogger("taskmesh")
OVERRUN = 1.2          # a step may go 20% over budget before a human is asked
RESERVE = 0.10         # share of each job's credits held back
MIN_BUDGET_PER_MODULE = 60
MAX_LOST = 5           # give up on a step whose worker keeps dying


class NotFound(Exception):
    pass


class Conflict(Exception):
    """The request does not fit the job's current state."""


def build_graph(modules: list[dict]) -> list[dict]:
    names = [m["name"] for m in modules]
    nodes = [{"id": f"tests:{n}", "kind": "tests", "module": n, "deps": []} for n in names]
    nodes.append({"id": "gate:scope", "kind": "gate", "module": None, "deps": [f"tests:{n}" for n in names]})
    for m in modules:
        n = m["name"]
        nodes.append({"id": f"build:{n}", "kind": "build", "module": n,
                      "deps": ["gate:scope", *(f"check:{d}" for d in m["depends_on"])]})
        nodes.append({"id": f"check:{n}", "kind": "check", "module": n, "deps": [f"build:{n}"]})
    nodes.append({"id": "gate:review", "kind": "gate", "module": None, "deps": [f"check:{n}" for n in names]})
    nodes.append({"id": "package", "kind": "package", "module": None, "deps": ["gate:review"]})
    nodes.append({"id": "gate:release", "kind": "gate", "module": None, "deps": ["package"]})
    return nodes


def order_modules(modules: list[dict]) -> list[dict]:
    """Sort so dependencies come first. Raises Invalid for cycles and unknown names."""
    by_name = {m["name"]: m for m in modules}
    if len(by_name) != len(modules):
        raise checks.Invalid("Two functions have the same name")
    ordered, state = [], {}

    def visit(name: str, wanted_by: str):
        if name not in by_name:
            raise checks.Invalid(f"{wanted_by} depends on {name!r}, which is not in this job")
        if state.get(name) == "open":
            raise checks.Invalid(f"{name} depends on itself through a loop")
        if name not in state:
            state[name] = "open"
            for dep in by_name[name]["depends_on"]:
                visit(dep, name)
            state[name] = "done"
            ordered.append(by_name[name])

    for m in modules:
        visit(m["name"], m["name"])
    return ordered


class Engine:
    def __init__(self, settings: Settings, db: Database | None = None, gateway=None, sandbox=None):
        self.s = settings
        self.db = db or Database(settings.db_path)
        self.gateway = gateway or Gateway(settings)
        self.sandbox = sandbox or Sandbox(settings.node_binary, settings.sandbox_timeout)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []
        self._leases: dict[str, tuple[str, str]] = {}
        self._lock = threading.Lock()

    # ---- running -------------------------------------------------------------

    def start(self) -> None:
        self._stop.clear()
        targets = [self._heartbeat] + [self._work] * self.s.workers
        self._threads = [threading.Thread(target=t, name=f"taskmesh-{i}", daemon=True) for i, t in enumerate(targets)]
        for thread in self._threads:
            thread.start()

    def stop(self, wait: float = 5) -> None:
        self._stop.set()
        self._wake.set()
        for thread in self._threads:
            thread.join(wait)

    def alive(self) -> bool:
        return bool(self._threads) and all(t.is_alive() for t in self._threads)

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                busy = self.step()
            except Exception:
                log.exception("worker error")
                busy = False
            if not busy:
                self._wake.wait(0.5)
                self._wake.clear()

    def _heartbeat(self) -> None:
        while not self._stop.wait(self.s.lease_seconds / 4):
            with self._lock:
                held = list(self._leases.items())
            if held:
                try:
                    with self.db.write() as c:
                        c.executemany("UPDATE nodes SET lease_until=? WHERE job_id=? AND id=? AND lease=?",
                                      [(time.time() + self.s.lease_seconds, j, n, token) for token, (j, n) in held])
                except Exception:
                    log.exception("heartbeat error")

    def step(self) -> bool:
        """Run one ready step. Returns False when there is nothing to do."""
        claimed = self._claim()
        if not claimed:
            return False
        job, node = claimed
        with self._lock:
            self._leases[node["lease"]] = (job["id"], node["id"])
        try:
            getattr(self, "_do_" + node["kind"])(job, node)
        except ModelError as exc:
            self._retry_later(job, node, str(exc))
        except Exception as exc:
            log.exception("step failed: %s %s", job["id"], node["id"])
            self._retry_later(job, node, f"Unexpected error: {type(exc).__name__}")
        finally:
            with self._lock:
                self._leases.pop(node["lease"], None)
            self._wake.set()
        return True

    def _claim(self):
        now = time.time()
        with self.db.read() as c:  # cheap look first, so idle workers never take the write lock
            if not c.execute("SELECT 1 FROM nodes WHERE status='running' AND lease_until<? UNION ALL "
                             "SELECT 1 FROM nodes WHERE status='pending' LIMIT 1", (now,)).fetchone():
                return None
        with self.db.write() as c:
            for row in c.execute("SELECT * FROM nodes WHERE status='running' AND lease_until<?", (now,)).fetchall():
                lost = row["lost"] + 1
                status = "blocked" if lost >= MAX_LOST else "pending"
                reason = "The worker stopped every time it ran this step" if status == "blocked" else None
                c.execute("UPDATE nodes SET status=?, lost=?, reason=?, lease=NULL, lease_until=NULL "
                          "WHERE job_id=? AND id=?", (status, lost, reason, row["job_id"], row["id"]))
                self._event(c, row["job_id"], row["id"], "engine", "Worker lost; step will be repeated"
                            if status == "pending" else reason)
            best = None
            for job in c.execute("SELECT id, client, title, modules FROM jobs WHERE status='active' ORDER BY created").fetchall():
                nodes = {n["id"]: n for n in c.execute("SELECT * FROM nodes WHERE job_id=?", (job["id"],))}
                running = sum(n["status"] == "running" for n in nodes.values())
                for n in nodes.values():
                    if n["status"] != "pending" or n["not_before"] > now \
                            or any(nodes[d]["status"] != "done" for d in json.loads(n["deps"])):
                        continue
                    if n["kind"] == "gate":
                        c.execute("UPDATE nodes SET status='waiting', started=? WHERE job_id=? AND id=?",
                                  (now, job["id"], n["id"]))
                        self._event(c, job["id"], n["id"], "engine", "Waiting for a human decision")
                    elif best is None or running < best[0]:  # share workers fairly between jobs
                        best = (running, job, n)
            if best is None:
                return None
            _, job, n = best
            token = uuid.uuid4().hex
            c.execute("UPDATE nodes SET status='running', lease=?, lease_until=?, started=?, reason=NULL "
                      "WHERE job_id=? AND id=?", (token, now + self.s.lease_seconds, now, job["id"], n["id"]))
            return dict(job, modules=json.loads(job["modules"])), dict(n, lease=token)

    # ---- helpers used inside a step ------------------------------------------

    @staticmethod
    def _event(c, job_id: str, node_id: str | None, actor: str, message: str) -> None:
        c.execute("INSERT INTO events(job_id,node,actor,message,ts) VALUES (?,?,?,?,?)",
                  (job_id, node_id, actor, message[:1000], time.time()))

    @staticmethod
    def _holds(c, job: dict, node: dict) -> bool:
        return c.execute("SELECT 1 FROM nodes WHERE job_id=? AND id=? AND lease=? AND status='running'",
                         (job["id"], node["id"], node["lease"])).fetchone() is not None

    @staticmethod
    def _set(c, job_id: str, node_id: str, **values) -> None:
        columns = ", ".join(f"{k}=?" for k in values)
        c.execute(f"UPDATE nodes SET {columns} WHERE job_id=? AND id=?", (*values.values(), job_id, node_id))

    def _finish(self, c, job: dict, node_id: str, result: dict) -> None:
        self._set(c, job["id"], node_id, status="done", result=json.dumps(result), reason=None, lease=None,
                  lease_until=None, finished=time.time())
        self._return_credits(c, job["id"], node_id)

    @staticmethod
    def _return_credits(c, job_id: str, node_id: str, keep: int = 0) -> None:
        account = ledger.node(job_id, node_id)
        extra = ledger.balance(c, account) - keep
        if extra > 0:
            ledger.transfer(c, account, ledger.pool(job_id), extra, "unused credits returned", job_id)

    def _retry_later(self, job: dict, node: dict, message: str) -> None:
        """For faults that are not the agent's: the model is down, the disk is busy."""
        with self.db.write() as c:
            if not self._holds(c, job, node):
                return
            lost = node["lost"] + 1
            blocked = lost >= MAX_LOST
            self._set(c, job["id"], node["id"], status="blocked" if blocked else "pending", lost=lost, lease=None,
                      lease_until=None, reason=message, not_before=time.time() + min(60, 2 ** lost))
            self._event(c, job["id"], node["id"], "engine", message + ("" if blocked else "; will retry"))

    @staticmethod
    def _results(c, job_id: str, kind: str) -> dict[str, dict]:
        return {r["module"]: json.loads(r["result"]) for r in c.execute(
            "SELECT module, result FROM nodes WHERE job_id=? AND kind=? AND result IS NOT NULL", (job_id, kind))}

    @staticmethod
    def _module(job: dict, name: str) -> dict:
        return next(m for m in job["modules"] if m["name"] == name)

    def _dependency_names(self, job: dict, name: str) -> list[str]:
        """All direct and indirect dependencies, in build order."""
        wanted, stack = set(), list(self._module(job, name)["depends_on"])
        while stack:
            dep = stack.pop()
            if dep not in wanted:
                wanted.add(dep)
                stack += self._module(job, dep)["depends_on"]
        return [m["name"] for m in job["modules"] if m["name"] in wanted]

    def _ask(self, job: dict, node: dict, role: str, prompt: tuple[str, str], schema=None):
        """Set aside the most this call could cost, then make it. None means the step was paused."""
        system, user = prompt
        # Two characters per token is a deliberately high estimate.
        worst = ((len(system) + len(user)) // 2 + self.s.max_output_tokens) // self.s.tokens_per_credit + 1
        with self.db.write() as c:
            if not self._holds(c, job, node):
                return None
            row = c.execute("SELECT spent, budget FROM nodes WHERE job_id=? AND id=?", (job["id"], node["id"])).fetchone()
            account = ledger.node(job["id"], node["id"])
            missing = max(0, worst - ledger.balance(c, account))
            available = ledger.balance(c, ledger.pool(job["id"])) + ledger.balance(c, ledger.reserve(job["id"]))
            if row["spent"] > row["budget"] * OVERRUN:
                reason = f"Over budget: {row['spent']} credits used of {row['budget']}. Approve more or stop the job."
            elif missing > available:
                reason = "The job has too few credits left for another model call. Add credits to go on."
            else:
                self._cover(c, job["id"], account, missing, "held for a model call")
                reason = None
            if reason:
                self._set(c, job["id"], node["id"], status="blocked", reason=reason, lease=None, lease_until=None)
                self._event(c, job["id"], node["id"], "engine", reason)
                return None
        temperature = min(0.1 + 0.3 * node["attempt"], 0.9)
        return self.gateway.chat(role, system, user, temperature, schema)

    @staticmethod
    def _cover(c, job_id: str, account: str, amount: int, reason: str) -> None:
        """Move credits to a step from the pool first, then the reserve."""
        from_pool = min(amount, ledger.balance(c, ledger.pool(job_id)))
        ledger.transfer(c, ledger.pool(job_id), account, from_pool, reason, job_id)
        ledger.transfer(c, ledger.reserve(job_id), account, amount - from_pool, reason + " (from the reserve)", job_id)

    def _charge(self, c, job: dict, node: dict, reply) -> None:
        cost = max(1, -(-reply.tokens // self.s.tokens_per_credit))
        account = ledger.node(job["id"], node["id"])
        short = cost - ledger.balance(c, account)
        if short > 0:  # the provider counted more tokens than our upper estimate
            pool, reserve = ledger.balance(c, ledger.pool(job["id"])), ledger.balance(c, ledger.reserve(job["id"]))
            self._cover(c, job["id"], account, min(short, pool + reserve), "model call cost more than estimated")
            cost = min(cost, ledger.balance(c, account))
        ledger.transfer(c, account, ledger.spent(job["id"]), cost, f"{node['id']}: {reply.tokens} tokens", job["id"],
                        key=f"call:{node['lease']}")
        c.execute("UPDATE nodes SET spent=spent+? WHERE job_id=? AND id=?", (cost, job["id"], node["id"]))
        row = c.execute("SELECT spent, budget FROM nodes WHERE job_id=? AND id=?", (job["id"], node["id"])).fetchone()
        self._return_credits(c, job["id"], node["id"], keep=max(0, row["budget"] - row["spent"]))

    # ---- the steps -------------------------------------------------------------

    def _do_tests(self, job: dict, node: dict) -> None:
        module = self._module(job, node["module"])
        if module.get("cases") and not node["feedback"]:
            with self.db.write() as c:
                if self._holds(c, job, node):
                    self._finish(c, job, node["id"], {"cases": module["cases"], "source": "client"})
                    self._event(c, job["id"], node["id"], "engine", "Using the tests supplied with the job")
            return
        reply = self._ask(job, node, "tester", agents.tester_prompt(module, node["feedback"]), agents.CASE_SCHEMA)
        if reply is None:
            return
        try:
            cases, problem = agents.read_cases(module["name"], reply.text, module["description"]), None
        except checks.Invalid as exc:
            cases, problem = None, "the reply was cut off" if reply.truncated else str(exc)
        with self.db.write() as c:
            if not self._holds(c, job, node):
                return
            self._charge(c, job, node, reply)
            if cases:
                self._finish(c, job, node["id"], {"cases": cases, "source": self.gateway.model_for("tester")})
                self._event(c, job["id"], node["id"], "tester", f"Wrote {len(cases)} tests from the specification")
            else:
                self._try_again(c, job, node["id"], problem, "tester")

    def _try_again(self, c, job: dict, node_id: str, feedback: str, actor: str) -> None:
        """Send a step back to its agent, or to a human after too many tries."""
        attempt = c.execute("SELECT attempt FROM nodes WHERE job_id=? AND id=?", (job["id"], node_id)).fetchone()[0] + 1
        blocked = attempt >= self.s.max_attempts
        reason = f"Still failing after {attempt} tries" if blocked else None
        self._set(c, job["id"], node_id, status="blocked" if blocked else "pending", attempt=attempt, reason=reason,
                  feedback=feedback, lease=None, lease_until=None)
        self._event(c, job["id"], node_id, actor, f"Try {attempt} rejected: {feedback}")
        if blocked:
            self._event(c, job["id"], node_id, "engine", reason + "; a human needs to decide")

    def _do_build(self, job: dict, node: dict) -> None:
        module = self._module(job, node["module"])
        with self.db.read() as c:
            cases = self._results(c, job["id"], "tests")[module["name"]]["cases"]
        dependencies = [self._module(job, d) for d in module["depends_on"]]
        previous = json.loads(node["result"])["code"] if node["result"] else None
        reply = self._ask(job, node, "builder",
                          agents.builder_prompt(module, cases, dependencies, node["feedback"], previous))
        if reply is None:
            return
        code = agents.read_code(reply.text)
        with self.db.write() as c:
            if self._holds(c, job, node):
                self._charge(c, job, node, reply)
                self._finish(c, job, node["id"], {"code": code, "model": self.gateway.model_for("builder")})
                self._event(c, job["id"], node["id"], "builder", f"Try {node['attempt'] + 1} written; sent to checks")

    def _do_check(self, job: dict, node: dict) -> None:
        name = node["module"]
        with self.db.read() as c:
            code = {n: r["code"] for n, r in self._results(c, job["id"], "build").items()}
            cases = self._results(c, job["id"], "tests")[name]["cases"]
        report = agents.check_code(self.sandbox, self._module(job, name), code[name], cases,
                                   {d: code[d] for d in self._dependency_names(job, name)})
        with self.db.write() as c:
            if not self._holds(c, job, node):
                return
            if report["passed"]:
                self._finish(c, job, node["id"], report)
                bugs = report["bugs"]
                caught = "" if bugs["caught"] is None else f"; tests caught {bugs['caught']} of {bugs['planted']} planted bugs"
                self._event(c, job["id"], node["id"], "checker", f"All {len(cases)} tests passed{caught}")
            else:
                self._set(c, job["id"], node["id"], status="pending", result=json.dumps(report), lease=None, lease_until=None)
                self._try_again(c, job, f"build:{name}", report["feedback"], "checker")

    def _do_package(self, job: dict, node: dict) -> None:
        with self.db.read() as c:
            tests, builds, reports = (self._results(c, job["id"], k) for k in ("tests", "build", "check"))
            decisions = [dict(r) for r in c.execute(
                "SELECT node, actor, message, ts FROM events WHERE job_id=? AND actor LIKE 'human:%' ORDER BY id", (job["id"],))]
        files = {}
        for m in job["modules"]:
            n = m["name"]
            files[f"{n}.py"] = builds[n]["code"]
            files[f"tests/test_{n}.py"] = _pytest_file(n, tests[n]["cases"])
        files["conftest.py"] = "# Lets pytest import the modules in this folder.\n"
        files["report.json"] = json.dumps({
            "job": job["id"], "title": job["title"], "client": job["client"], "human_decisions": decisions,
            "modules": [{"name": m["name"], "signature": m["signature"], "description": m["description"],
                         "built_by": builds[m["name"]]["model"], "tests_by": tests[m["name"]]["source"],
                         "tests": len(tests[m["name"]]["cases"]), "planted_bugs": reports[m["name"]]["bugs"]}
                        for m in job["modules"]]}, indent=2)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(files):
                z.writestr(zipfile.ZipInfo(path, (2020, 1, 1, 0, 0, 0)), files[path], zipfile.ZIP_DEFLATED)
        blob = buffer.getvalue()
        digest = hashlib.sha256(blob).hexdigest()
        with self.db.write() as c:
            if self._holds(c, job, node):
                c.execute("UPDATE jobs SET artifact=?, artifact_sha256=? WHERE id=?", (blob, digest, job["id"]))
                self._finish(c, job, node["id"], {"files": sorted(files), "sha256": digest, "bytes": len(blob)})
                self._event(c, job["id"], node["id"], "engine", f"Packaged {len(files)} files")

    # ---- what people can do ------------------------------------------------------

    def add_credits(self, client: str, amount: int, actor: str, key: str | None = None) -> int:
        with self.db.write() as c:
            ledger.transfer(c, ledger.ISSUED, ledger.client(client), amount, f"added by {actor}",
                            key=f"topup:{client}:{key}" if key else None)
            return ledger.balance(c, ledger.client(client))

    def submit(self, client: str, title: str, modules: list[dict], budget: int, actor: str) -> str:
        clean = []
        for m in modules:
            name = checks.parse_signature(m["signature"])
            clean.append({"name": name, "signature": m["signature"].strip(), "description": m["description"].strip(),
                          "depends_on": sorted(set(m.get("depends_on") or [])),
                          "cases": checks.clean_cases(name, m["cases"]) if m.get("cases") else []})
        clean = order_modules(clean)
        if budget < MIN_BUDGET_PER_MODULE * len(clean):
            raise checks.Invalid(f"The budget must be at least {MIN_BUDGET_PER_MODULE * len(clean)} credits for this job")
        job_id, now = uuid.uuid4().hex[:12], time.time()
        held = max(1, int(budget * RESERVE))
        per_module = (budget - held) // len(clean)
        shares = {"tests": per_module // 4, "build": per_module - per_module // 4}
        with self.db.write() as c:
            c.execute("INSERT INTO jobs(id,client,title,modules,status,budget,created_by,created) VALUES (?,?,?,?,?,?,?,?)",
                      (job_id, client, title.strip(), json.dumps(clean), "active", budget, actor, now))
            ledger.transfer(c, ledger.client(client), ledger.pool(job_id), budget, "job budget", job_id)
            ledger.transfer(c, ledger.pool(job_id), ledger.reserve(job_id), held, "reserve", job_id)
            for n in build_graph(clean):
                share = shares.get(n["kind"], 0)
                c.execute("INSERT INTO nodes(job_id,id,kind,module,deps,status,budget) VALUES (?,?,?,?,?,'pending',?)",
                          (job_id, n["id"], n["kind"], n["module"], json.dumps(n["deps"]), share))
                ledger.transfer(c, ledger.pool(job_id), ledger.node(job_id, n["id"]), share, "step budget", job_id)
            self._event(c, job_id, None, f"human:{actor}", f"Submitted with {budget} credits")
        self._wake.set()
        return job_id

    def _open_job(self, c, job_id: str) -> dict:
        row = c.execute("SELECT id, client, title, modules, status FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise NotFound("No such job")
        if row["status"] != "active":
            raise Conflict(f"This job is already {row['status']}")
        return dict(row, modules=json.loads(row["modules"]))

    def decide(self, job_id: str, node_id: str, action: str, actor: str, note: str = "",
               cases: dict[str, list[dict]] | None = None, modules: list[str] | None = None, credits: int = 0) -> None:
        """approve / send_back a gate, or retry a blocked step."""
        with self.db.write() as c:
            job = self._open_job(c, job_id)
            node = c.execute("SELECT * FROM nodes WHERE job_id=? AND id=?", (job_id, node_id)).fetchone()
            if not node:
                raise NotFound("No such step")
            if action == "retry" and node["status"] == "blocked":
                self._resume(c, job, node, actor, note, credits)
            elif action == "approve" and node["status"] == "waiting":
                self._approve(c, job, node_id, actor, note, cases)
            elif action == "send_back" and node["status"] == "waiting":
                self._send_back(c, job, node_id, actor, note, modules)
            else:
                raise Conflict("That step is not waiting for this decision. Refresh to see its current state.")
        self._wake.set()

    def _resume(self, c, job, node, actor, note, credits) -> None:
        if credits:
            ledger.transfer(c, ledger.client(job["client"]), ledger.pool(job["id"]), credits, "added to the job", job["id"])
            c.execute("UPDATE jobs SET budget=budget+? WHERE id=?", (credits, job["id"]))
        feedback = "\n".join(filter(None, [node["feedback"], f"Reviewer note: {note}" if note else ""])) or None
        # A fresh allowance equal to the credits added, or a quarter of the original budget.
        budget = max(node["budget"], node["spent"]) + (credits or max(1, node["budget"] // 4)) if node["budget"] else 0
        self._set(c, job["id"], node["id"], status="pending", attempt=0, lost=0, not_before=0, reason=None,
                  feedback=feedback, budget=budget)
        self._event(c, job["id"], node["id"], f"human:{actor}", "Approved another round" + (
            f" with {credits} more credits" if credits else "") + (f": {note}" if note else ""))

    def _approve(self, c, job, node_id, actor, note, cases) -> None:
        if node_id == "gate:scope":
            known = {m["name"] for m in job["modules"]}
            for name, raws in (cases or {}).items():
                if name not in known:
                    raise checks.Invalid(f"{name!r} is not part of this job")
                row = c.execute("SELECT result FROM nodes WHERE job_id=? AND id=?", (job["id"], f"tests:{name}")).fetchone()
                old, new = json.loads(row["result"]), checks.clean_cases(name, raws)
                if new != old["cases"]:
                    old.update(cases=new, source=f"{old['source']}, edited by {actor}")
                    self._set(c, job["id"], f"tests:{name}", result=json.dumps(old))
                    self._event(c, job["id"], f"tests:{name}", f"human:{actor}", "Edited the tests")
        self._set(c, job["id"], node_id, status="done", finished=time.time(), result=json.dumps({"by": actor, "note": note}))
        self._event(c, job["id"], node_id, f"human:{actor}", "Approved" + (f": {note}" if note else ""))
        if node_id == "gate:release":
            self._close(c, job, "released")

    def _send_back(self, c, job, node_id, actor, note, modules) -> None:
        if not note.strip():
            raise checks.Invalid("Say what needs to change")
        names = [m["name"] for m in job["modules"]]
        chosen = set(modules or names)
        if not chosen <= set(names):
            raise checks.Invalid("Unknown function name")
        kind = "tests" if node_id == "gate:scope" else "build"
        if kind == "build":  # whatever depends on changed code must be checked again
            chosen |= {n for n in names if chosen & set(self._dependency_names(job, n))}
        for name in chosen:
            row = c.execute("SELECT budget, spent FROM nodes WHERE job_id=? AND id=?", (job["id"], f"{kind}:{name}")).fetchone()
            self._set(c, job["id"], f"{kind}:{name}", status="pending", attempt=0, feedback=f"Reviewer note: {note}",
                      budget=max(row["budget"], row["spent"]) + max(1, row["budget"] // 4))
            if kind == "build":
                self._set(c, job["id"], f"check:{name}", status="pending", result=None)
        for later in {"gate:scope": ["gate:scope"], "gate:review": ["gate:review"],
                      "gate:release": ["gate:review", "package", "gate:release"]}[node_id]:
            self._set(c, job["id"], later, status="pending", result=None)
        c.execute("UPDATE jobs SET artifact=NULL, artifact_sha256=NULL WHERE id=?", (job["id"],))
        self._event(c, job["id"], node_id, f"human:{actor}", f"Sent back ({', '.join(sorted(chosen))}): {note}")

    def cancel(self, job_id: str, actor: str) -> None:
        with self.db.write() as c:
            job = self._open_job(c, job_id)
            c.execute("UPDATE nodes SET status='cancelled', lease=NULL, lease_until=NULL WHERE job_id=? AND status<>'done'", (job_id,))
            self._event(c, job_id, None, f"human:{actor}", "Cancelled the job")
            self._close(c, job, "cancelled")

    def _close(self, c, job, status: str) -> None:
        """Finish a job and return every unused credit to the client."""
        for (node_id,) in c.execute("SELECT id FROM nodes WHERE job_id=?", (job["id"],)).fetchall():
            self._return_credits(c, job["id"], node_id)
        left = 0
        for account in (ledger.pool(job["id"]), ledger.reserve(job["id"])):
            amount = ledger.balance(c, account)
            left += amount
            ledger.transfer(c, account, ledger.client(job["client"]), amount, "unused credits rolled over", job["id"])
        c.execute("UPDATE jobs SET status=?, finished=? WHERE id=?", (status, time.time(), job["id"]))
        self._event(c, job["id"], None, "engine", f"Job {status}; {left} unused credits returned to {job['client']}")


def _pytest_file(name: str, cases: list[dict]) -> str:
    lines = ["import math", "", "import pytest", "", f"from {name} import {name}", "", "",
             "def same(got, want):",
             "    if type(got) is float or type(want) is float:",
             "        return math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9)",
             "    return got == want", ""]
    for i, case in enumerate(cases, 1):
        lines += ["", f"def test_{name}_{i}():"]
        if case["raises"]:
            lines += [f"    with pytest.raises(Exception) as caught:", f"        {case['call']}",
                      f"    assert caught.type.__name__ == {case['raises']!r}", ""]
        else:
            lines += [f"    assert same({case['call']}, {case['expect']})", ""]
    return "\n".join(lines)
