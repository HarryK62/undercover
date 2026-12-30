"""The app as it is deployed: on Lambda, with no startup hook, and serving the
dashboard's build."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import NullPool, QueuePool, event
from starlette.datastructures import State

from backend import db, main, pages
from backend.tests.tokens import AGENT, API_KEY, DANA

PAGE = "<!doctype html><title>The dashboard</title>"
SCRIPT = "console.log('The dashboard')"


@pytest.fixture
def no_startup(tmp_path, monkeypatch):
    """A seeded database, and the app with nothing its startup hook would leave."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    db.init()
    monkeypatch.setattr(main.app, "state", State())


@pytest.fixture
def build(tmp_path, monkeypatch):
    """A stand-in for the dashboard's build, with a file beside it."""
    folder = tmp_path / "dist"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text(PAGE, encoding="utf-8")
    (folder / "assets" / "index-abc.js").write_text(SCRIPT, encoding="utf-8")
    (tmp_path / "secret.txt").write_text("A secret", encoding="utf-8")
    monkeypatch.setattr(pages, "DIST", folder)


@pytest.fixture
def no_build(tmp_path, monkeypatch):
    monkeypatch.setattr(pages, "DIST", tmp_path / "none")


@pytest.fixture
def ask(monkeypatch):
    """Call the Lambda handler as a Function URL does."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    def send(path, method="GET", headers=None, body=None, query=""):
        event = {
            "version": "2.0",
            "routeKey": "$default",
            "rawPath": path,
            "rawQueryString": query,
            "headers": {"host": "x.lambda-url.us-east-1.on.aws", **(headers or {})},
            "requestContext": {
                "domainName": "x.lambda-url.us-east-1.on.aws",
                "http": {
                    "method": method,
                    "path": path,
                    "protocol": "HTTP/1.1",
                    "sourceIp": "192.0.2.1",
                    "userAgent": "a test",
                },
                "stage": "$default",
            },
            "body": body and json.dumps(body),
            "isBase64Encoded": False,
        }
        reply = main.handler(event, {})  # pyright: ignore[reportArgumentType]
        return reply["statusCode"], reply["body"]

    yield send
    asyncio.set_event_loop(None)
    loop.close()


def test_the_lambda_handler_answers_a_function_url(ask):
    status, body = ask("/api/health")
    assert (status, json.loads(body)) == (200, {"status": "ok"})


@pytest.mark.parametrize("path", ["/", "/index.html", "/claims/CLM-1001"])
def test_the_lambda_handler_serves_the_dashboard(ask, build, path):
    assert ask(path) == (200, PAGE)


def test_everything_works_without_the_startup_hook(ask, no_startup):
    status, body = ask("/api/claims", headers=DANA)
    assert (status, len(json.loads(body))) == (200, 26)
    status, body = ask("/api/configuration/current", headers=AGENT)
    assert (status, "9. Repeat claims" in json.loads(body)["contents"]) == (200, True)
    sent = {**AGENT, "content-type": "application/json"}
    start = {"run_id": None}
    status, body = ask("/api/claims/CLM-1001/start", "POST", headers=sent, body=start)
    assert (status, json.loads(body)["status"]) == (200, "in_progress")
    step = {"steps": [{"kind": "reply", "content": "Done.", "sources": []}]}
    status, _ = ask("/api/claims/CLM-1001/steps", "POST", headers=sent, body=step)
    assert status == 200


def test_the_records_are_read_once_without_the_startup_hook(no_startup, monkeypatch):
    loads = []
    real = main.records.load
    monkeypatch.setattr(
        main.records, "load", lambda database: loads.append(1) or real(database)
    )
    client = TestClient(main.app, headers=AGENT)
    for _ in range(3):
        assert client.get("/api/policies/POL-2001").status_code == 200
    assert loads == [1]


@pytest.mark.parametrize("accept", ["text/html", "*/*"])
def test_the_dashboards_files_and_pages_are_served(client, build, accept):
    headers = {"Accept": accept}
    script = client.get("/assets/index-abc.js", headers=headers)
    assert (script.status_code, script.text) == (200, SCRIPT)
    assert script.headers["content-type"].startswith("text/javascript")
    for path in ("/", "/improvement/1", "/openapi.json", "/docs"):
        page = client.get(path, headers=headers)
        assert (page.status_code, page.text) == (200, PAGE)
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_an_unknown_api_path_is_refused_in_json(client, build, method):
    reply = client.request(method, "/api/nothing", headers={"Accept": "text/html"})
    assert (reply.status_code, reply.json()) == (404, {"detail": "Not Found"})
    missing = client.get("/api/claims/CLM-0000", headers={"Accept": "text/html"})
    assert missing.json() == {"detail": "Claim CLM-0000 not found"}


@pytest.mark.parametrize(
    "path",
    [
        "/../secret.txt",
        "/%2e%2e/secret.txt",
        "/assets/..%2f..%2fsecret.txt",
        "/..%5csecret.txt",
        "/C:%5cWindows%5cwin.ini",
    ],
)
def test_no_path_leads_outside_the_build(client, build, ask, path):
    assert client.get(path).text == PAGE
    assert ask(path)[1] == PAGE


def test_without_a_build_the_backend_is_as_before(client, no_build):
    for path in ("/", "/docs", "/api/nothing"):
        reply = client.get(path)
        assert (reply.status_code, reply.json()) == (404, {"detail": "Not Found"})
    assert client.get("/api/claims/CLM-1001").status_code == 200


class Opened(Exception):
    """Raised in place of opening a connection."""


@pytest.fixture
def on_supabase(monkeypatch):
    """What each connection to Supabase would be opened with."""
    url = "postgresql://postgres.ref:secret@pooler.example.com:6543/postgres"
    monkeypatch.setenv("DATABASE_URL", url)
    db.engine_for.cache_clear()
    opened = []

    def connect(dialect, record, args, options):
        opened.append(options)
        raise Opened

    def engine():
        made = db.engine()
        event.listen(made, "do_connect", connect)
        return made

    yield engine, opened
    db.engine_for.cache_clear()


def test_on_lambda_each_request_opens_a_connection(
    no_startup, monkeypatch, on_supabase
):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover")
    engine, opened = on_supabase
    assert isinstance(engine().pool, NullPool)
    # Read already, so what opens a connection is the request's own work.
    main.app.state.records = None
    client = TestClient(main.app, headers=AGENT)
    for _ in range(2):
        with pytest.raises(Opened):
            client.get("/api/claims/CLM-1001")
    assert len(opened) == 2
    for options in opened:
        assert (options["port"], options["prepare_threshold"]) == (6543, None)
        assert options["options"] == "-c search_path=undercover"


def test_elsewhere_the_connections_are_as_before(monkeypatch, on_supabase):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    engine, opened = on_supabase
    made = engine()
    assert isinstance(made.pool, QueuePool)
    assert made.pool.size() == db.POOL_SIZE
    with pytest.raises(Opened):
        made.connect()
    assert "prepare_threshold" not in opened[0]


def test_the_key_is_the_one_in_the_environment(ask, no_startup, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_API_KEY", f"{API_KEY}-changed")
    assert ask("/api/claims/CLM-1001", headers=AGENT)[0] == 401
