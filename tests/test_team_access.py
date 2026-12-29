"""Team mode: a member token is the only way in, and join links load the UI."""
import pytest
from fastapi.testclient import TestClient

from poseidon import server


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "CONFIG_DIR", tmp_path)
    return lambda remote: server.create_app(tmp_path, allow_remote=remote)


@pytest.mark.parametrize("host", ["localhost", "localhost:4747", "127.0.0.1", "192.168.1.5",
                                  "x/static/?"])
def test_team_mode_ignores_host_header(app, host):
    c = TestClient(app(True))
    assert c.get("/api/state", headers={"host": host}).status_code == 401


def test_team_mode_accepts_member_token(app):
    a = app(True)
    c = TestClient(a, base_url="http://192.168.1.5:4747")
    token = a.state.store.member_tokens()[0]["token"]
    assert c.get("/", params={"token": token}).status_code == 200
    assert c.get("/api/state", headers={"X-Poseidon-Token": token}).status_code == 200
    assert c.get("/api/state", headers={"X-Poseidon-Token": "nope"}).status_code == 401


def test_join_page_assets_load_without_token(app):
    c = TestClient(app(True), base_url="http://192.168.1.5:4747")
    for path in ("/static/app.js", "/static/style.css", "/static/logo.png"):
        assert c.get(path).status_code == 200
    assert c.get("/static/%2e%2e/server.py").status_code in (401, 404)


def test_local_mode_needs_no_token_but_checks_host(app):
    c = TestClient(app(False), base_url="http://localhost:4747")
    assert c.get("/api/state").status_code == 200
    assert c.get("/api/state", headers={"host": "evil.example"}).status_code == 403
