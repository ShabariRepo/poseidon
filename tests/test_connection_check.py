"""Ollama is only "Connected" when it answers and has the model."""
import asyncio

import httpx
import pytest

from poseidon.connection_check import check_ollama

BASE = "http://localhost:11434/v1"


def run(handler, model="hermes3"):
    return asyncio.run(check_ollama(BASE, model, transport=httpx.MockTransport(handler)))


def models(*ids):
    return lambda req: httpx.Response(200, json={"object": "list", "data": [{"id": i} for i in ids]})


def test_running_with_model():
    assert run(models("hermes3:latest"))["ok"] is True
    assert run(models("llama3.2:3b"), model="llama3.2:3b")["ok"] is True


def test_not_running():
    def refuse(req):
        raise httpx.ConnectError("connection refused", request=req)
    r = run(refuse)
    assert r["ok"] is False and r["reason"] == "not_running"


@pytest.mark.parametrize("handler", [
    lambda req: httpx.Response(500),
    lambda req: httpx.Response(200, text="not json"),
])
def test_something_else_on_the_port_counts_as_not_running(handler):
    assert run(handler)["reason"] == "not_running"


def test_model_missing():
    r = run(models("llama3.2:latest", "hermes3:8b"))
    assert r["ok"] is False and r["reason"] == "model_missing"
    assert "ollama pull hermes3" in r["message"]


def test_route_uses_the_ollama_preset(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from poseidon import connection_check, server
    seen = {}

    async def fake(base_url, model, transport=None):
        seen.update(base_url=base_url, model=model)
        return {"ok": False, "reason": "not_running", "message": "x"}
    monkeypatch.setattr(server, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(connection_check, "check_ollama", fake)
    c = TestClient(server.create_app(tmp_path), base_url="http://localhost:4747")
    r = c.post("/api/connection/check-ollama", json={})
    assert r.status_code == 200 and r.json()["reason"] == "not_running"
    assert seen == {"base_url": BASE, "model": "hermes3"}
