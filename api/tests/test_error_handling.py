"""Unexpected errors don't leak details; docs are opt-in."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_unexpected_error_returns_generic_message(monkeypatch):
    from api.app.main import create_app

    app = create_app()

    @app.get("/boom-test")
    def boom():
        raise RuntimeError("password=hunter2 in a stack trace")

    # The static web mount catches everything else; put the test route first.
    app.router.routes.insert(0, app.router.routes.pop())
    resp = TestClient(app, raise_server_exceptions=False).get("/boom-test")
    assert resp.status_code == 500
    assert resp.json() == {"error": "internal server error"}
    assert "hunter2" not in resp.text


def test_docs_are_off_unless_enabled(monkeypatch):
    from api.app.main import create_app

    monkeypatch.delenv("API_DOCS", raising=False)
    client = TestClient(create_app())
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404, path

    monkeypatch.setenv("API_DOCS", "1")
    enabled = TestClient(create_app())
    assert enabled.get("/openapi.json").status_code == 200
