import pytest
from fastapi.testclient import TestClient

from helpers import ACME, ADD, ADD_CASES, ADMIN, OTHER, drain, make
from taskmesh.api import create_app
from taskmesh.config import ConfigError, parse_keys


@pytest.fixture
def app(tmp_path):
    engine = make(tmp_path)
    with TestClient(create_app(engine.s, engine, run_workers=False)) as http:
        def call(method, path, key=ACME, **kw):
            return http.request(method, path, headers={"Authorization": f"Bearer {key}"} if key else {}, **kw)
        call.engine = engine
        yield call


def job(app, key=ACME, **changes):
    return app("POST", "/api/jobs", key, json={"title": "Sum", "budget": 200, "modules": [dict(ADD, cases=ADD_CASES)], **changes})


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/me"), ("GET", "/api/jobs"), ("POST", "/api/jobs"), ("GET", "/api/jobs/x"), ("GET", "/api/clients"),
    ("POST", "/api/clients/acme/credits"), ("GET", "/api/ledger/audit"), ("GET", "/metrics"),
    ("POST", "/api/jobs/x/cancel"), ("POST", "/api/jobs/x/steps/gate:scope/decision"), ("GET", "/api/jobs/x/artifact"),
])
def test_every_route_needs_a_key(app, method, path):
    assert app(method, path, None).status_code == 401
    assert app(method, path, "wrong" * 8).status_code == 401


def test_clients_cannot_see_or_touch_each_other(app):
    mine = job(app).json()["id"]
    assert app("GET", f"/api/jobs/{mine}").status_code == 200
    for method, path in (("GET", ""), ("GET", "/artifact"), ("POST", "/cancel")):
        assert app(method, f"/api/jobs/{mine}{path}", OTHER).status_code == 404
    assert app("GET", "/api/jobs", OTHER).json() == []
    # a client cannot spend another client's credits by naming it
    assert job(app, OTHER, client="acme").status_code == 402


def test_clients_cannot_do_admin_things(app):
    mine = job(app).json()["id"]
    drain(app.engine)
    assert app("POST", f"/api/jobs/{mine}/steps/gate:scope/decision", json={"action": "approve"}).status_code == 403
    assert app("POST", "/api/clients/acme/credits", json={"amount": 5}).status_code == 403
    assert app("GET", "/metrics").status_code == 403


def test_code_is_hidden_from_the_client_until_release(app):
    mine = job(app).json()["id"]

    def step(gate):
        drain(app.engine)
        r = app("POST", f"/api/jobs/{mine}/steps/{gate}/decision", ADMIN, json={"action": "approve"})
        assert r.status_code == 200, r.text
    step("gate:scope")
    step("gate:review")
    drain(app.engine)
    detail = app("GET", f"/api/jobs/{mine}").json()
    assert all(n["result"] is None for n in detail["nodes"] if n["kind"] == "build")
    assert app("GET", f"/api/jobs/{mine}/artifact").status_code == 404
    step("gate:release")
    released = app("GET", f"/api/jobs/{mine}/artifact")
    assert released.status_code == 200 and released.content[:2] == b"PK"
    assert app("GET", "/api/ledger/audit", ADMIN).json()["ok"]


def test_bad_input(app):
    assert job(app, budget=5).status_code == 422
    assert job(app, budget=5000).status_code == 402
    assert job(app, modules=[]).status_code == 422
    assert job(app, surprise=1).status_code == 422
    assert app("POST", "/api/jobs", content=b"x" * 600_000).status_code == 413
    assert app("POST", "/api/clients/Bad_Name/credits", ADMIN, json={"amount": 5}).status_code == 422
    mine = job(app).json()["id"]
    assert app("POST", f"/api/jobs/{mine}/steps/nope/decision", ADMIN, json={"action": "approve"}).status_code == 404
    assert app("POST", f"/api/jobs/{mine}/steps/gate:scope/decision", ADMIN, json={"action": "approve"}).status_code == 409


def test_repeated_top_up_counts_once(app):
    for _ in range(2):
        r = app("POST", "/api/clients/acme/credits", ADMIN, json={"amount": 50, "key": "invoice-0001"})
        assert r.json()["balance"] == 1050


def test_page_health_and_headers(app):
    page = app("GET", "/", None)
    assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
    assert app("GET", "/healthz", None).json()["ok"]
    assert app("GET", "/readyz", None).json()["ok"]
    assert "taskmesh_jobs" in app("GET", "/metrics", ADMIN).text


@pytest.mark.parametrize("raw", ["", "a:admin:short", "a:boss:" + "x" * 30, "a:client:" + "x" * 30, "nonsense",
                                 "a:admin:" + "x" * 30 + ",b:client:" + "x" * 30])
def test_bad_keys_stop_the_server(raw):
    with pytest.raises(ConfigError):
        parse_keys(raw)


def test_every_page_loads_and_every_internal_link_works(app):
    import re

    from taskmesh.api import PAGES
    seen = set()
    for path in [*PAGES, "/app/jobs/anything"]:
        page = app("GET", path, None)
        assert page.status_code == 200, path
        assert "style=" not in page.text and "onclick=" not in page.text, path  # the security policy blocks both
        assert page.text.count("<h1") == (0 if path.startswith("/app") else 1), path
        seen |= set(re.findall(r'(?:href|src)="(/[^"#]*)"', page.text))
    for link in seen:
        assert app("GET", link, None).status_code == 200, link
    missing = app("GET", "/nope", None)
    assert missing.status_code == 404 and "End of the line" in missing.text
    assert app("GET", "/api/nope", None).json() == {"detail": "Not Found"}


def test_contact_form(app):
    good = {"name": "Ada", "email": "ada@example.com", "message": "Round prices to 5 cents."}

    def send(**changes):
        return app("POST", "/api/enquiries", None, json={**good, **changes}).status_code
    assert send(email="nope") == 422 and send(message="hi") == 422
    assert send(website="spam") == 201  # looks accepted, stores nothing
    assert app("GET", "/api/enquiries", ADMIN).json() == []
    assert [send() for _ in range(6)] == [201] * 5 + [429]
    assert app("GET", "/api/enquiries", None).status_code == 401 and app("GET", "/api/enquiries").status_code == 403
    first = app("GET", "/api/enquiries", ADMIN).json()[0]
    assert first["message"] == good["message"]
    assert app("DELETE", f"/api/enquiries/{first['id']}").status_code == 403
    assert app("DELETE", f"/api/enquiries/{first['id']}", ADMIN).status_code == 200
    assert app("DELETE", f"/api/enquiries/{first['id']}", ADMIN).status_code == 404


def test_activity_and_transfers_stay_with_their_client(app):
    mine = job(app).json()["id"]
    drain(app.engine)
    assert {e["job_id"] for e in app("GET", "/api/activity").json()} == {mine}
    assert app("GET", "/api/activity", OTHER).json() == [] and app("GET", "/api/ledger/transfers", OTHER).json() == []
    assert all("client:acme" in (t["src"], t["dst"]) for t in app("GET", "/api/ledger/transfers").json())
    assert len(app("GET", "/api/ledger/transfers", ADMIN).json()) > 2
    line = app("GET", "/api/jobs").json()[0]["line"]
    assert [s["state"] for s in line] == ["done", "waiting"] + ["pending"] * 5
