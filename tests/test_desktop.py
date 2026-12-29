"""The double-click app: reuse a running copy, skip busy ports, and the CI self-test."""
import socket

from poseidon import desktop, server


def test_busy_port_that_is_not_poseidon_is_skipped():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        busy = s.getsockname()[1]
        assert not desktop.port_free(busy)
        assert desktop.probe(busy, timeout=0.3) is None
        kind, port = desktop.choose_port(busy, 5)
        assert kind == "free" and port > busy


def test_running_poseidon_is_reused(monkeypatch):
    monkeypatch.setattr(desktop, "probe", lambda port, timeout=1.0: {"version": "x", "workdir": "/"} if port == 4748 else None)
    monkeypatch.setattr(desktop, "port_free", lambda port: False)
    assert desktop.choose_port(4747, 3) == ("running", 4748)


def test_no_port_left(monkeypatch):
    monkeypatch.setattr(desktop, "probe", lambda port, timeout=1.0: None)
    monkeypatch.setattr(desktop, "port_free", lambda port: False)
    assert desktop.choose_port(4747, 3) is None


def test_default_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("POSEIDON_WORKDIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert desktop.default_workdir() == tmp_path / "Poseidon"
    monkeypatch.setenv("POSEIDON_WORKDIR", str(tmp_path / "w"))
    assert desktop.default_workdir() == tmp_path / "w"


def test_self_test_serves_the_page(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "CONFIG_DIR", tmp_path)
    monkeypatch.setenv("POSEIDON_WORKDIR", str(tmp_path / "work"))
    assert desktop.self_test() == 0
