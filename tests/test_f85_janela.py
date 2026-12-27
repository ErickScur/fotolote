"""F85: on Windows with Edge the window is launched while the program is still loading."""

import logging
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from fotolote import launcher, web

ROOT = Path(__file__).resolve().parent.parent


class Window:
    """The Edge process: stays open until `close` (her) or `terminate` (the program)."""

    def __init__(self):
        self.gone = threading.Event()
        self.terminated = False

    def wait(self):
        self.gone.wait(20)

    def close(self):
        self.gone.set()

    def terminate(self):
        self.terminated = True
        self.gone.set()


class Server(socketserver.TCPServer):
    """Stands for web.create_server(..., listener=): the real shutdown rules of socketserver."""

    def __init__(self, listener, token):
        super().__init__(listener.getsockname(), None, bind_and_activate=False)
        self.socket.close()
        self.socket = listener
        self.token = token
        self.base_url = "http://{}:{}".format(*listener.getsockname()[:2])
        self.serving = threading.Event()

    def service_actions(self):
        self.serving.set()

    def busy_reason(self):
        return None


class Run:
    """One start of the program on a Windows with Edge, everything outside it faked."""

    def __init__(self, home, **options):
        self.home = home
        self.window = Window()
        self.commands, self.shown, self.servers, self.calls = [], [], [], []
        self.launched = threading.Event()
        self.on_launch = lambda url: None
        self.loading = lambda: None
        self.code = None
        options = {
            "env": {"FOTOLOTE_HOME": str(home), "ProgramFiles": "C:/PF"},
            "platform": "win32",
            "popen": self.popen,
            "create_server": self.create_server,
            "edge_exists": lambda p: True,
            "edge_min_seconds": 0.0,
            "message_box": lambda title, text: self.shown.append((text, self.window.terminated)),
            "logging_setup": lambda folder: None,
            "hard_exit": lambda code: None,
            **options,
        }
        argv = options.pop("argv", [])
        self.thread = threading.Thread(
            target=lambda: setattr(self, "code", launcher.main(argv, **options)), daemon=True
        )

    @property
    def lock(self):
        return self.home / launcher.LOCK_NAME

    @property
    def url(self):
        return self.commands[0][1].removeprefix("--app=")

    def popen(self, command):
        self.commands.append(command)
        self.on_launch(command[1].removeprefix("--app="))
        self.launched.set()
        return self.window

    def create_server(self, db, cache, **kwargs):
        self.calls.append(kwargs)
        self.loading()
        server = Server(kwargs["listener"], kwargs["token"])
        self.servers.append(server)
        return server

    def start(self):
        self.thread.start()
        return self

    def serving(self):
        deadline = time.monotonic() + 15
        while not self.servers and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.servers[0].serving.wait(15)

    def finish(self):
        self.thread.join(15)
        assert not self.thread.is_alive()
        return self.code


def test_the_window_is_launched_before_the_server_and_the_lock_comes_after(tmp_path):
    run = Run(tmp_path)
    seen = {}

    def on_launch(url):
        parsed = urlparse(url)
        with socket.create_connection((parsed.hostname, parsed.port), timeout=2):
            seen["listening"] = parsed.hostname
        seen["built"] = len(run.calls)
        seen["lock"] = run.lock.exists()

    run.on_launch = on_launch
    run.loading = lambda: seen.update(launched=run.launched.is_set(), during=run.lock.exists())
    run.start()
    assert run.serving()
    token = parse_qs(urlparse(run.url).query)["token"][0]
    assert seen == {
        "listening": "127.0.0.1",
        "built": 0,
        "lock": False,
        "launched": True,
        "during": False,
    }
    assert run.calls[0]["token"] == token and len(token) >= 16
    assert launcher.read_lock(run.lock)["url"] == run.url
    assert len(run.commands) == 1
    run.window.close()
    assert run.finish() == 0 and not run.lock.exists()


@pytest.mark.parametrize(
    "error, text",
    [
        (sqlite3.OperationalError("database is locked"), launcher.START_ERROR_TEXT),
        (ImportError("numpy"), launcher.BROKEN_INSTALL_TEXT),
    ],
)
def test_a_server_that_does_not_start_closes_the_window_before_explaining(
    tmp_path, caplog, monkeypatch, error, text
):
    monkeypatch.setattr(launcher.LOG.parent, "propagate", True)
    caplog.set_level(logging.DEBUG)
    run = Run(tmp_path)

    def broken():
        raise error

    run.loading = broken
    assert run.start().finish() == 1
    assert run.shown == [(text, True)]  # the window was already closed
    assert not run.lock.exists()
    token = parse_qs(urlparse(run.url).query)["token"][0]
    assert token not in caplog.text and token not in text
    with pytest.raises(OSError):  # nothing keeps listening
        socket.create_connection(("127.0.0.1", urlparse(run.url).port), timeout=1).close()


def test_a_missing_screen_part_closes_the_window(tmp_path, monkeypatch):
    monkeypatch.setattr(web, "STATIC_DIR", tmp_path / "vazio")
    run = Run(tmp_path / "h")
    assert run.start().finish() == 1
    assert run.shown == [(launcher.BROKEN_INSTALL_TEXT, True)] and run.calls == []


def test_closing_the_window_during_the_load_ends_the_program(tmp_path):
    run = Run(tmp_path)

    def close_while_loading():
        run.window.close()
        time.sleep(0.3)

    run.loading = close_while_loading
    assert run.start().finish() == 0
    assert not run.lock.exists() and run.shown == []


def test_an_edge_handoff_during_a_long_load_keeps_serving(tmp_path):
    """The quick exit is measured from the launch, not from when the server got ready."""
    run = Run(tmp_path, edge_min_seconds=0.5, handoff_idle_seconds=1.0, idle_poll=0.05)

    def handoff_while_loading():
        run.window.close()
        time.sleep(0.8)

    run.loading = handoff_while_loading
    run.start()
    assert run.serving()
    time.sleep(0.3)
    assert run.thread.is_alive()  # an immediate shutdown would be the mistake
    assert run.finish() == 0  # and then the silent page ends it


def test_a_second_opening_during_the_load_uses_the_same_server(tmp_path):
    first = Run(tmp_path)
    release = threading.Event()
    first.loading = lambda: release.wait(15)
    first.start()
    assert first.launched.wait(15)
    second = Run(tmp_path, alive=lambda url: True, lock_wait=15)
    second.start()
    time.sleep(0.4)
    assert second.commands == [] and second.thread.is_alive()  # waits, launches nothing
    release.set()
    assert second.finish() == 0
    assert second.commands[0][1] == first.commands[0][1] and second.calls == []
    first.window.close()
    assert first.finish() == 0


def test_an_edge_that_does_not_start_falls_back_to_the_default_browser(tmp_path):
    opened = []

    def popen(command):
        raise OSError("blocked")

    run = Run(
        tmp_path,
        popen=popen,
        open_browser=lambda url: opened.append(url) or True,
        idle_seconds=0.3,
        idle_poll=0.05,
    )
    assert run.start().finish() == 0
    assert opened == [f"{run.servers[0].base_url}/?token={run.servers[0].token}"]


@pytest.mark.parametrize(
    "options",
    [
        {"platform": "darwin"},
        {"edge_exists": lambda p: False},
        {"argv": ["--no-browser"]},
    ],
)
def test_without_an_edge_window_the_start_is_the_same_as_before(tmp_path, options):
    built = []

    def create_server(db, cache, **kwargs):
        built.append(set(kwargs))
        raise OSError("enough")

    run = Run(tmp_path, create_server=create_server, open_browser=lambda url: True, **options)
    assert run.start().finish() == 1
    assert built == [{"port", "log_dir", "diagnostics_dir"}] and run.commands == []


def test_the_launcher_loads_without_the_heavy_parts():
    code = (
        "import sys; from fotolote import launcher; "
        "print([m for m in ('numpy', 'PIL', 'cv2', 'fotolote.web', 'fotolote.queue') "
        "if m in sys.modules])"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.stdout.strip() == "[]", done.stderr


def test_a_lock_that_appears_during_the_load_closes_our_window_first(tmp_path):
    """A copy without the system lock (an older version) got there while we were loading."""
    other = "http://127.0.0.1:1/?token=da-outra-copia-aberta"
    windows = [Window(), Window()]
    states, urls = [], []

    def popen(command):
        states.append([w.terminated for w in windows])
        urls.append(command[1].removeprefix("--app="))
        return windows[len(urls) - 1]

    run = Run(tmp_path, popen=popen, alive=lambda url: url == other)
    run.loading = lambda: launcher.acquire_lock(run.lock, other)
    assert run.start().finish() == 0
    assert urls[1] == other and states[1] == [True, False]
