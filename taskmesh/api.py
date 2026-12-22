"""HTTP API and dashboard."""

import hashlib
import json
import logging
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as RouteError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from . import __version__, checks, ledger
from .config import Identity, Settings
from .engine import Conflict, Engine, NotFound

WEB = Path(__file__).parent / "web"
MAX_BODY = 512_000
PAGES = {  # path: template
    "/": "home", "/how-it-works": "how", "/checks": "checks", "/security": "security", "/examples": "examples",
    "/pricing": "pricing", "/docs": "docs", "/why": "why", "/contact": "contact", "/privacy": "privacy", "/login": "login",
    "/app": "app/overview", "/app/jobs": "app/jobs", "/app/new": "app/new", "/app/approvals": "app/approvals",
    "/app/credits": "app/credits", "/app/activity": "app/activity", "/app/enquiries": "app/enquiries",
}
ENQUIRIES_PER_HOUR = 5       # from one address
ENQUIRIES_PER_DAY = 200      # in total, so the form cannot fill the disk
ClientName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
Note = Annotated[str, StringConstraints(max_length=2000)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseIn(Strict):
    call: str = Field(max_length=2000)
    expect: str = Field("", max_length=2000)
    raises: str = Field("", max_length=60)


class ModuleIn(Strict):
    signature: str = Field(min_length=3, max_length=300)
    description: str = Field(min_length=10, max_length=4000)
    depends_on: list[str] = Field(default_factory=list, max_length=12)
    cases: list[CaseIn] = Field(default_factory=list, max_length=40)


class JobIn(Strict):
    client: ClientName | None = None
    title: str = Field(min_length=3, max_length=120)
    budget: int = Field(ge=1, le=1_000_000)
    modules: list[ModuleIn] = Field(min_length=1, max_length=12)


class DecisionIn(Strict):
    action: Literal["approve", "send_back", "retry"]
    note: Note = ""
    cases: dict[str, Annotated[list[CaseIn], Field(max_length=40)]] | None = Field(None, max_length=12)
    modules: list[str] | None = Field(None, max_length=12)
    credits: int = Field(0, ge=0, le=1_000_000)


class EnquiryIn(Strict):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    message: str = Field(min_length=10, max_length=4000)
    website: str = Field("", max_length=200)  # hidden from people; only bots fill it in


class CreditsIn(Strict):
    amount: int = Field(ge=1, le=10_000_000)
    key: str | None = Field(None, min_length=8, max_length=80)


def create_app(settings: Settings, engine: Engine | None = None, run_workers: bool = True) -> FastAPI:
    engine = engine or Engine(settings)
    templates = Jinja2Templates(WEB / "templates")
    asked: list[tuple[float, str]] = []
    asked_lock = threading.Lock()
    keys = {hashlib.sha256(k.encode()).digest(): who for k, who in settings.api_keys.items()}

    @asynccontextmanager
    async def lifespan(_app):
        if run_workers:
            engine.start()
        yield
        engine.stop()

    app = FastAPI(title="TaskMesh", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "DELETE"}:
            length = request.headers.get("content-length", "")
            if not length.isdigit():
                return JSONResponse({"detail": "Content-Length is required"}, 411)
            if int(length) > MAX_BODY:
                return JSONResponse({"detail": "The request is too large"}, 413)
        response = await call_next(request)
        response.headers.update({
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                                       "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store" if request.url.path.startswith("/api") else "no-cache"})
        return response

    for error, code in ((NotFound, 404), (Conflict, 409), (checks.Invalid, 422), (ledger.InsufficientCredits, 402)):
        def handler(_request, exc, code=code):
            text = "This client does not have enough credits" if code == 402 else str(exc)
            return JSONResponse({"detail": text}, code)
        app.add_exception_handler(error, handler)

    def identity(authorization: Annotated[str, Header()] = "") -> Identity:
        scheme, _, key = authorization.partition(" ")
        who = keys.get(hashlib.sha256(key.encode()).digest()) if scheme.lower() == "bearer" else None
        if not who:
            raise HTTPException(401, "That key is not valid", {"WWW-Authenticate": "Bearer"})
        return who

    def admin(who: Annotated[Identity, Depends(identity)]) -> Identity:
        if who.role != "admin":
            raise HTTPException(403, "Only an admin can do this")
        return who

    Who, Admin = Annotated[Identity, Depends(identity)], Annotated[Identity, Depends(admin)]

    def visible(c, job_id: str, who: Identity):
        job = c.execute("SELECT id, client, title, modules, status, budget, created_by, created, finished, artifact_sha256 "
                        "FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not job or (who.role != "admin" and job["client"] != who.name):
            raise NotFound("No such job")
        return job

    @app.get("/api/me")
    def me(who: Who):
        with engine.db.read() as c:
            return {"name": who.name, "role": who.role, "balance": ledger.balance(c, ledger.client(who.name)),
                    "builder": settings.builder_model, "tester": settings.tester_model}

    @app.get("/api/clients")
    def clients(who: Admin):
        with engine.db.read() as c:
            rows = c.execute("SELECT name, balance FROM accounts WHERE name LIKE 'client:%' ORDER BY name")
            return [{"name": r["name"][7:], "balance": r["balance"]} for r in rows]

    @app.post("/api/clients/{client}/credits")
    def add_credits(client: ClientName, body: CreditsIn, who: Admin):
        return {"balance": engine.add_credits(client, body.amount, who.name, body.key)}

    @app.get("/api/ledger/audit")
    def audit(who: Admin):
        with engine.db.read() as c:
            return ledger.audit(c)

    @app.post("/api/jobs", status_code=201)
    def submit(body: JobIn, who: Who):
        client = (body.client or who.name) if who.role == "admin" else who.name
        return {"id": engine.submit(client, body.title, [m.model_dump() for m in body.modules], body.budget, who.name)}

    @app.get("/api/jobs")
    def jobs(who: Who, limit: int = 100):
        where, args = ("", []) if who.role == "admin" else ("WHERE j.client=?", [who.name])
        with engine.db.read() as c:
            rows = c.execute(f"""SELECT j.id, j.client, j.title, j.status, j.budget, j.created,
                COUNT(*) AS steps, SUM(n.status='done') AS done, SUM(n.status='running') AS running,
                SUM(n.status IN ('waiting','blocked')) AS needs_human, SUM(n.spent) AS spent
                FROM jobs j JOIN nodes n ON n.job_id=j.id {where}
                GROUP BY j.id ORDER BY j.created DESC LIMIT ?""", (*args, max(1, min(limit, 500))))
            found = [dict(r) for r in rows]
            for job in found:
                job["line"] = _line(c.execute("SELECT id, kind, status FROM nodes WHERE job_id=?", (job["id"],)).fetchall())
            return found

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str, who: Who):
        with engine.db.read() as c:
            job = visible(c, job_id, who)
            nodes = [dict(r, deps=json.loads(r["deps"]), result=json.loads(r["result"]) if r["result"] else None)
                     for r in c.execute("SELECT id,kind,module,deps,status,attempt,budget,spent,result,feedback,reason,"
                                        "started,finished FROM nodes WHERE job_id=? ORDER BY rowid", (job_id,))]
            events = [dict(r) for r in c.execute(
                "SELECT node, actor, message, ts FROM events WHERE job_id=? ORDER BY id DESC LIMIT 200", (job_id,))]
            credits = {k: ledger.balance(c, f(job_id)) for k, f in
                       (("pool", ledger.pool), ("reserve", ledger.reserve), ("spent", ledger.spent))}
            credits["steps"] = sum(ledger.balance(c, ledger.node(job_id, n["id"])) for n in nodes)
        if who.role != "admin":  # clients see progress, not unreleased code
            for n in nodes:
                n["feedback"] = None
                if job["status"] != "released" and n["kind"] in {"build", "check"}:
                    n["result"] = None
        return dict(job, modules=json.loads(job["modules"]), nodes=nodes, events=events, credits=credits)

    @app.post("/api/jobs/{job_id}/steps/{node_id}/decision")
    def decide(job_id: str, node_id: str, body: DecisionIn, who: Admin):
        engine.decide(job_id, node_id, body.action, who.name, body.note.strip(),
                      {k: [x.model_dump() for x in v] for k, v in body.cases.items()} if body.cases else None,
                      body.modules, body.credits)
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str, who: Who):
        with engine.db.read() as c:
            visible(c, job_id, who)
        engine.cancel(job_id, who.name)
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/artifact")
    def artifact(job_id: str, who: Who):
        with engine.db.read() as c:
            job = visible(c, job_id, who)
            blob = c.execute("SELECT artifact FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
        if blob is None or (job["status"] != "released" and who.role != "admin"):
            raise NotFound("This job has no released package yet")
        return Response(blob, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="taskmesh-{job_id}.zip"', "X-SHA256": job["artifact_sha256"]})

    @app.get("/healthz")
    def health():
        try:
            with engine.db.read() as c:
                c.execute("SELECT 1 FROM jobs LIMIT 1").fetchall()
        except sqlite3.Error:
            return JSONResponse({"ok": False, "database": False}, 503)
        workers = engine.alive() or not run_workers
        return JSONResponse({"ok": workers, "workers": workers}, 200 if workers else 503)

    @app.get("/readyz")
    def ready():
        ok = engine.gateway.ready()
        return JSONResponse({"ok": ok, "models": ok}, 200 if ok else 503)

    @app.get("/metrics")
    def metrics(who: Admin):
        with engine.db.read() as c:
            lines = ["# TYPE taskmesh_jobs gauge"]
            lines += [f'taskmesh_jobs{{status="{s}"}} {n}' for s, n in c.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status")]
            lines.append("# TYPE taskmesh_steps gauge")
            lines += [f'taskmesh_steps{{status="{s}"}} {n}' for s, n in c.execute("SELECT status, COUNT(*) FROM nodes GROUP BY status")]
            oldest = c.execute("SELECT MIN(started) FROM nodes WHERE status IN ('waiting','blocked')").fetchone()[0]
        lines += ["# TYPE taskmesh_oldest_human_wait_seconds gauge",
                  f"taskmesh_oldest_human_wait_seconds {time.time() - oldest if oldest else 0:.0f}"]
        return PlainTextResponse("\n".join(lines) + "\n")

    @app.get("/api/activity")
    def activity(who: Who, before: int | None = None):
        where, args = ["1=1"], []
        if who.role != "admin":
            where.append("j.client=?")
            args.append(who.name)
        if before:
            where.append("e.id<?")
            args.append(before)
        with engine.db.read() as c:
            return [dict(r) for r in c.execute(
                f"""SELECT e.id, e.job_id, j.title, e.node, e.actor, e.message, e.ts FROM events e
                    JOIN jobs j ON j.id=e.job_id WHERE {" AND ".join(where)} ORDER BY e.id DESC LIMIT 100""", args)]

    @app.get("/api/ledger/transfers")
    def transfers(who: Who):
        where, args = ("", []) if who.role == "admin" else (
            "WHERE t.src=? OR t.dst=?", [ledger.client(who.name)] * 2)
        with engine.db.read() as c:
            return [dict(r) for r in c.execute(
                f"""SELECT t.id, t.src, t.dst, t.amount, t.reason, t.job_id, j.title, t.ts FROM transfers t
                    LEFT JOIN jobs j ON j.id=t.job_id {where} ORDER BY t.id DESC LIMIT 100""", args)]

    @app.post("/api/enquiries", status_code=201)
    def enquire(body: EnquiryIn, request: Request):
        if body.website:
            return {"ok": True}
        now, address = time.time(), request.client.host if request.client else ""
        with asked_lock:
            asked[:] = [(t, a) for t, a in asked if t > now - 86400]
            if len(asked) >= ENQUIRIES_PER_DAY or sum(a == address and t > now - 3600 for t, a in asked) >= ENQUIRIES_PER_HOUR:
                raise HTTPException(429, "Too many messages for now. Please try again later.")
            asked.append((now, address))
        with engine.db.write() as c:
            c.execute("INSERT INTO enquiries(name,email,message,ts) VALUES (?,?,?,?)",
                      (body.name.strip(), body.email.strip(), body.message.strip(), now))
        return {"ok": True}

    @app.get("/api/enquiries")
    def enquiries(who: Admin):
        with engine.db.read() as c:
            return [dict(r) for r in c.execute("SELECT * FROM enquiries ORDER BY id DESC LIMIT 200")]

    @app.delete("/api/enquiries/{enquiry_id}")
    def delete_enquiry(enquiry_id: int, who: Admin):
        with engine.db.write() as c:
            if not c.execute("DELETE FROM enquiries WHERE id=?", (enquiry_id,)).rowcount:
                raise NotFound("That message was already deleted")
        return {"ok": True}

    def page(template: str, status: int = 200, **context):
        def show(request: Request):
            return templates.TemplateResponse(request, f"{template}.html", {"path": request.url.path, **context}, status_code=status)
        return show

    for path, template in PAGES.items():
        app.add_api_route(path, page(template), methods=["GET"])

    @app.get("/app/jobs/{job_id}")
    def job_page(request: Request, job_id: str):
        return page("app/job")(request)

    @app.exception_handler(RouteError)
    async def route_error(request: Request, exc: RouteError):
        if exc.status_code == 404 and not request.url.path.startswith(("/api", "/static")):
            return page("404", 404)(request)
        return JSONResponse({"detail": exc.detail}, exc.status_code, getattr(exc, "headers", None))

    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
    return app


def _line(nodes) -> list[dict]:
    """A job's seven stages, in order, for the dashboard map."""
    stages = []
    for stage in ("tests", "gate:scope", "build", "check", "gate:review", "package", "gate:release"):
        states = [n["status"] for n in nodes if stage in (n["kind"], n["id"])]
        state = next((s for s in ("blocked", "waiting", "running") if s in states), None) \
            or ("done" if set(states) == {"done"} else "pending")
        stages.append({"stage": stage, "state": state, "done": states.count("done"), "total": len(states)})
    return stages


def setup_logging() -> None:
    class Json(logging.Formatter):
        def format(self, record):
            entry = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name, "message": record.getMessage()}
            if record.exc_info:
                entry["error"] = self.formatException(record.exc_info)
            return json.dumps(entry)
    handler = logging.StreamHandler()
    handler.setFormatter(Json())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
