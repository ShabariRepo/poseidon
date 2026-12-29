"""The double-click app: start Poseidon, open the browser, sit in the menu bar
(Mac) or the tray (Windows) until Quit.

The installers run this (packaging/poseidon-app.spec). `poseidon` on the
command line does not. There is no terminal, so the folder is fixed
(~/Poseidon unless POSEIDON_WORKDIR says otherwise), errors go to a dialog and
the log goes to ~/.poseidon/logs/app.log.

A second launch finds the running copy and only opens the browser: two servers
on one ~/.poseidon would share one database and both run the schedules.
"""
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

DEFAULT_PORT = 4747
PORT_TRIES = 10
START_TIMEOUT_SECS = 30

log = logging.getLogger("poseidon.desktop")


def default_workdir() -> Path:
    return Path(os.environ.get("POSEIDON_WORKDIR") or Path.home() / "Poseidon").expanduser()


def probe(port: int, timeout: float = 1.0) -> dict | None:
    """The state of the Poseidon answering on this port, or None if nothing
    (or something else) is there."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=timeout) as r:
            data = json.load(r)
    except Exception:
        return None
    return data if isinstance(data, dict) and "version" in data and "workdir" in data else None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def choose_port(start: int = DEFAULT_PORT, tries: int = PORT_TRIES) -> tuple[str, int] | None:
    """("running", port) for a Poseidon that already answers, else ("free", port)
    for the first free port, else None."""
    for port in range(start, start + tries):
        if probe(port):
            return "running", port
        if port_free(port):
            return "free", port
    return None


def _setup_logging() -> Path:
    from .config import CONFIG_DIR
    logdir = CONFIG_DIR / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    path = logdir / "app.log"
    logging.basicConfig(filename=path, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # A windowed build has no console: print() and uvicorn would write to None.
    if sys.stdout is None or sys.stderr is None:
        stream = open(path, "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    return path


def show_error(message: str) -> None:
    log.error(message)
    try:
        if sys.platform == "darwin":
            safe = message.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(["osascript", "-e",
                            f'display alert "Poseidon could not start" message "{safe}" as critical'],
                           check=False, timeout=120)
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "Poseidon could not start", 0x10)
    except Exception:
        pass


class Server:
    """Poseidon's server on a background thread of this process, so quitting
    the app always takes the server with it."""

    def __init__(self, workdir: Path, port: int):
        import uvicorn
        from .server import create_app
        self.port = port
        self.url = f"http://127.0.0.1:{port}"
        config = uvicorn.Config(create_app(workdir), host="127.0.0.1", port=port,
                                log_config=None, log_level="warning")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, name="poseidon-server", daemon=True)

    def start(self, timeout: float = START_TIMEOUT_SECS) -> bool:
        self._thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self._thread.is_alive():
                return False
            if probe(self.port, timeout=0.5):
                return True
            time.sleep(0.2)
        return False

    def stop(self, timeout: float = 10) -> None:
        self._server.should_exit = True
        self._thread.join(timeout)


def self_test() -> int:
    """For CI: start the bundled server, load the page and its script, stop.
    Exit code 0 means the frozen app has everything it needs."""
    picked = choose_port(4800, 50)
    if not picked or picked[0] != "free":
        print("self-test: no free port", file=sys.stderr)
        return 2
    workdir = default_workdir()
    workdir.mkdir(parents=True, exist_ok=True)
    server = Server(workdir, picked[1])
    try:
        if not server.start():
            print("self-test: server did not start", file=sys.stderr)
            return 1
        for path in ("/", "/static/app.js", "/static/style.css"):
            with urllib.request.urlopen(server.url + path, timeout=5) as r:
                if r.status != 200 or not r.read(1):
                    print(f"self-test: {path} answered {r.status}", file=sys.stderr)
                    return 1
        print(f"self-test ok: Poseidon {probe(server.port)['version']} on port {server.port}")
        return 0
    finally:
        server.stop()


def _icon_image():
    from PIL import Image
    from .server import STATIC_DIR
    return Image.open(STATIC_DIR / "logo.png").convert("RGBA")


def _open_folder(path: Path) -> None:
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    elif sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 (our own folder)
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _mac_app_delegate(on_reopen, on_quit):
    """Dock behaviour on the Mac: clicking the app again opens the browser
    (macOS does not start a second copy), and Quit from the Dock stops the
    server cleanly. Returns the delegate, which must stay referenced."""
    import AppKit
    import Foundation
    import objc

    class Delegate(Foundation.NSObject):
        @objc.typedSelector(b"Z@:@Z")
        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            on_reopen()
            return False

        @objc.typedSelector(b"Q@:@")
        def applicationShouldTerminate_(self, app):
            on_quit()
            return AppKit.NSTerminateNow

    delegate = Delegate.alloc().init()
    AppKit.NSApplication.sharedApplication().setDelegate_(delegate)
    return delegate


def run() -> int:
    if "--self-test" in sys.argv[1:]:
        return self_test()
    logpath = _setup_logging()

    picked = choose_port()
    if picked is None:
        show_error(f"Ports {DEFAULT_PORT} to {DEFAULT_PORT + PORT_TRIES - 1} are all in use by other programs. "
                   "Close one of them and open Poseidon again.")
        return 1
    kind, port = picked
    if kind == "running":
        log.info("already running on %s, opening the browser", port)
        webbrowser.open(f"http://127.0.0.1:{port}")
        return 0

    workdir = default_workdir()
    try:
        workdir.mkdir(parents=True, exist_ok=True)
        server = Server(workdir, port)
        started = server.start()
    except Exception:
        log.exception("start failed")
        started = False
    if not started:
        show_error(f"Poseidon's server did not start. The log is at {logpath}")
        return 1
    log.info("Poseidon on %s, folder %s", server.url, workdir)
    webbrowser.open(server.url)

    import pystray

    stopped = threading.Event()

    def quit_app(icon=None, item=None):
        if not stopped.is_set():
            stopped.set()
            server.stop()
        tray.stop()

    tray = pystray.Icon(
        "Poseidon", _icon_image(), "Poseidon",
        menu=pystray.Menu(
            pystray.MenuItem("Open Poseidon", lambda *a: webbrowser.open(server.url), default=True),
            pystray.MenuItem("Open the Poseidon folder", lambda *a: _open_folder(workdir)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit Poseidon", quit_app),
        ),
    )
    keep = None
    if sys.platform == "darwin":
        keep = _mac_app_delegate(lambda: webbrowser.open(server.url),
                                 lambda: (stopped.set(), server.stop()))
    tray.run()
    if not stopped.is_set():
        server.stop()
    del keep
    return 0


if __name__ == "__main__":
    sys.exit(run())
