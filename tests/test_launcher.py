import json
import os
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from fotolote import launcher, web


def noop_logging(log_dir):
    return None


# ------------------------------------------------------------------ pure helpers


def test_resolve_home_prefers_fotolote_home(tmp_path):
    env = {"FOTOLOTE_HOME": str(tmp_path / "meu"), "LOCALAPPDATA": "C:/x"}
    assert launcher.resolve_home(env, "win32", tmp_path) == tmp_path / "meu"


def test_resolve_home_per_platform(tmp_path):
    local = tmp_path / "Local"
    assert launcher.resolve_home({"LOCALAPPDATA": str(local)}, "win32", tmp_path) == (
        local / "Fotolote"
    )
    assert launcher.resolve_home({}, "win32", tmp_path) == (
        tmp_path / "AppData" / "Local" / "Fotolote"
    )
    assert launcher.resolve_home({}, "darwin", tmp_path) == (
        tmp_path / "Library" / "Application Support" / "Fotolote"
    )
    assert launcher.resolve_home({"XDG_DATA_HOME": str(tmp_path / "xdg")}, "linux", tmp_path) == (
        tmp_path / "xdg" / "fotolote"
    )
    assert (
        launcher.resolve_home({}, "linux", tmp_path) == tmp_path / ".local" / "share" / "fotolote"
    )


def test_layout_names_inside_home(tmp_path):
    layout = launcher.layout(tmp_path)
    assert layout["db"] == tmp_path / "sessoes.sqlite"
    assert layout["cache"] == tmp_path / "previas"
    assert layout["logs"] == tmp_path / "logs"
    assert layout["diagnostics"] == tmp_path / "diagnosticos"
    assert layout["profile"] == tmp_path / "edge-perfil"
    assert layout["lock"] == tmp_path / "fotolote.lock"


def test_find_edge_searches_the_three_known_places():
    env = {
        "ProgramFiles(x86)": r"C:\PF86",
        "ProgramFiles": r"C:\PF",
        "LOCALAPPDATA": r"C:\Local",
    }
    suffix = os.path.join("Microsoft", "Edge", "Application", "msedge.exe")
    wanted = os.path.join(r"C:\PF", suffix)
    assert launcher.find_edge(env, exists=lambda p: p == wanted) == wanted
    assert launcher.find_edge(env, exists=lambda p: False) is None
    assert launcher.find_edge({}, exists=lambda p: True) is None


def test_browser_command_only_for_windows_with_edge(tmp_path):
    url = "http://127.0.0.1:5000/?token=abc"
    cmd = launcher.browser_command(url, "win32", "C:/msedge.exe", tmp_path / "perfil")
    assert cmd == [
        "C:/msedge.exe",
        f"--app={url}",
        f"--user-data-dir={tmp_path / 'perfil'}",
        "--no-first-run",
    ]
    assert launcher.browser_command(url, "win32", None, tmp_path) is None
    assert launcher.browser_command(url, "darwin", "C:/msedge.exe", tmp_path) is None


# ------------------------------------------------------------------ single instance lock


def test_lock_is_created_private_with_pid_and_url(tmp_path):
    lock = tmp_path / "fotolote.lock"
    assert launcher.acquire_lock(lock, "http://127.0.0.1:1/?token=t") is True
    data = json.loads(lock.read_text(encoding="utf-8"))
    assert data == {"pid": os.getpid(), "url": "http://127.0.0.1:1/?token=t"}
    if os.name == "posix":
        assert lock.stat().st_mode & 0o777 == 0o600
    assert launcher.acquire_lock(lock, "http://127.0.0.1:2/?token=u") is False
    assert json.loads(lock.read_text(encoding="utf-8"))["url"].endswith("t")


def test_release_lock_only_removes_our_own_lock(tmp_path):
    lock = tmp_path / "fotolote.lock"
    url = "http://127.0.0.1:1/?token=t"
    launcher.acquire_lock(lock, url)
    launcher.release_lock(lock, "http://127.0.0.1:9/?token=outra")
    assert lock.exists()
    launcher.release_lock(lock, url)
    assert not lock.exists()
    launcher.release_lock(lock, url)  # already gone: no error


def test_instance_alive_only_talks_to_loopback():
    asked = []

    def opener(url, timeout):
        asked.append(url)
        raise AssertionError("must not be called")

    assert launcher.instance_alive("http://example.com/?token=x", opener=opener) is False
    assert launcher.instance_alive("garbage", opener=opener) is False
    assert asked == []


def test_instance_alive_detects_dead_ports():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    assert launcher.instance_alive(f"http://127.0.0.1:{port}/?token=x", timeout=0.5) is False


# ------------------------------------------------------------------ main


class Recorder:
    def __init__(self):
        self.urls = []
        self.event = threading.Event()

    def __call__(self, url):
        self.urls.append(url)
        self.event.set()


def run_main_in_thread(argv, **kwargs):
    result = {}

    def target():
        result["code"] = launcher.main(argv, **kwargs)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, result


def stop_via_api(url):
    base, _, token = url.partition("/?token=")
    req = urllib.request.Request(
        f"{base}/api/shutdown",
        data=b"{}",
        method="POST",
        headers={"X-Fotolote-Token": token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


def test_full_cycle_with_accented_long_home_then_shutdown_via_api(tmp_path):
    home = tmp_path / ("Fotolote Ação é " + "x" * 210)
    opened = Recorder()
    calls = []

    def logging_setup(log_dir):
        calls.append(log_dir)

    thread, result = run_main_in_thread(
        [],
        env={"FOTOLOTE_HOME": str(home)},
        platform="linux",
        open_browser=opened,
        logging_setup=logging_setup,
    )
    assert opened.event.wait(15)
    url = opened.urls[0]
    assert url.startswith("http://127.0.0.1:") and "token=" in url
    assert (home / "fotolote.lock").exists()
    assert json.loads((home / "fotolote.lock").read_text(encoding="utf-8"))["url"] == url
    assert calls == [home / "logs"]
    for name in ("logs", "diagnosticos", "previas"):
        assert (home / name).is_dir()
    assert stop_via_api(url) == 200
    thread.join(15)
    assert not thread.is_alive() and result["code"] == 0
    assert not (home / "fotolote.lock").exists()
    port = int(url.split(":")[2].split("/")[0])
    with socket.socket() as sock:
        sock.settimeout(1)
        assert sock.connect_ex(("127.0.0.1", port)) != 0


def test_live_lock_reopens_browser_and_starts_no_second_server(tmp_path):
    env = {"FOTOLOTE_HOME": str(tmp_path / "home")}
    first_open = Recorder()
    thread, result = run_main_in_thread(
        [], env=env, platform="linux", open_browser=first_open, logging_setup=noop_logging
    )
    assert first_open.event.wait(15)
    created = []
    second_open = Recorder()
    code = launcher.main(
        [],
        env=env,
        platform="linux",
        open_browser=second_open,
        logging_setup=noop_logging,
        create_server=lambda *a, **k: created.append(1),
    )
    assert code == 0 and created == []
    assert second_open.urls == first_open.urls
    stop_via_api(first_open.urls[0])
    thread.join(15)
    assert result["code"] == 0


def test_stale_lock_is_replaced(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
    (home / "fotolote.lock").write_text(
        json.dumps({"pid": 0, "url": f"http://127.0.0.1:{dead_port}/?token=velho"}),
        encoding="utf-8",
    )
    opened = Recorder()
    thread, result = run_main_in_thread(
        [],
        env={"FOTOLOTE_HOME": str(home)},
        platform="linux",
        open_browser=opened,
        logging_setup=noop_logging,
    )
    assert opened.event.wait(15)
    assert "velho" not in opened.urls[0]
    assert "velho" not in (home / "fotolote.lock").read_text(encoding="utf-8")
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0 and not (home / "fotolote.lock").exists()


def test_corrupt_lock_is_treated_as_stale(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "fotolote.lock").write_text("not json", encoding="utf-8")
    opened = Recorder()
    thread, result = run_main_in_thread(
        ["--no-browser"],
        env={"FOTOLOTE_HOME": str(home)},
        platform="linux",
        open_browser=opened,
        logging_setup=noop_logging,
    )
    deadline = 15
    import time

    start = time.time()
    while time.time() - start < deadline:
        try:
            url = json.loads((home / "fotolote.lock").read_text(encoding="utf-8"))["url"]
            break
        except (ValueError, KeyError, OSError):
            time.sleep(0.05)
    assert opened.urls == []  # --no-browser
    stop_via_api(url)
    thread.join(15)
    assert result["code"] == 0


class FakeEdge:
    def __init__(self):
        self.done = threading.Event()

    def wait(self):
        self.done.wait(30)
        return 0


def test_closing_the_edge_window_ends_the_program(tmp_path):
    home = tmp_path / "local"
    edge = FakeEdge()
    started = threading.Event()
    commands = []

    def popen(cmd):
        commands.append(cmd)
        started.set()
        return edge

    thread, result = run_main_in_thread(
        [],
        env={"LOCALAPPDATA": str(home), "ProgramFiles": "C:/PF"},
        platform="win32",
        popen=popen,
        edge_exists=lambda p: True,
        edge_min_seconds=0,
        open_browser=lambda url: pytest.fail("must use Edge app mode"),
        logging_setup=noop_logging,
    )
    assert started.wait(15)
    cmd = commands[0]
    assert cmd[0].endswith("msedge.exe") and cmd[1].startswith("--app=http://127.0.0.1:")
    assert f"--user-data-dir={home / 'Fotolote' / 'edge-perfil'}" in cmd
    assert thread.is_alive()
    edge.done.set()
    thread.join(15)
    assert not thread.is_alive() and result["code"] == 0
    assert not (home / "Fotolote" / "fotolote.lock").exists()


def test_quick_edge_exit_is_a_handoff_and_does_not_end_the_program(tmp_path):
    home = tmp_path / "local"
    edge = FakeEdge()
    edge.done.set()
    opened = Recorder()
    thread, result = run_main_in_thread(
        [],
        env={"LOCALAPPDATA": str(home), "ProgramFiles": "C:/PF"},
        platform="win32",
        popen=lambda cmd: (opened(cmd[1]), edge)[1],
        edge_exists=lambda p: True,
        edge_min_seconds=60,
        logging_setup=noop_logging,
    )
    assert opened.event.wait(15)
    thread.join(1.0)
    assert thread.is_alive()
    lock = home / "Fotolote" / "fotolote.lock"
    stop_via_api(json.loads(lock.read_text(encoding="utf-8"))["url"])
    thread.join(15)
    assert result["code"] == 0


def test_windows_without_edge_falls_back_to_default_browser(tmp_path):
    opened = Recorder()
    thread, result = run_main_in_thread(
        [],
        env={"LOCALAPPDATA": str(tmp_path)},
        platform="win32",
        edge_exists=lambda p: False,
        open_browser=opened,
        logging_setup=noop_logging,
    )
    assert opened.event.wait(15)
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0


def test_startup_error_is_logged_shown_in_a_window_and_returns_one(tmp_path):
    shown = []

    def broken(*args, **kwargs):
        raise OSError(f"falha em {tmp_path}")

    code = launcher.main(
        [],
        env={"FOTOLOTE_HOME": str(tmp_path / "h")},
        platform="win32",
        create_server=broken,
        message_box=lambda title, text: shown.append((title, text)),
        logging_setup=noop_logging,
        edge_exists=lambda p: False,
    )
    assert code == 1
    assert len(shown) == 1 and str(tmp_path) not in shown[0][1]
    assert not (tmp_path / "h" / "fotolote.lock").exists()


def test_keyboard_interrupt_ends_cleanly_and_removes_the_lock(tmp_path, monkeypatch):
    home = tmp_path / "h"

    def interrupted(self, *a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(web.FotoloteHTTPServer, "serve_forever", interrupted)
    code = launcher.main(
        ["--no-browser"],
        env={"FOTOLOTE_HOME": str(home)},
        platform="linux",
        logging_setup=noop_logging,
    )
    assert code == 0 and not (home / "fotolote.lock").exists()


def test_logging_setup_failure_does_not_stop_the_program(tmp_path):
    def bad(log_dir):
        raise OSError("sem permissão")

    opened = Recorder()
    thread, result = run_main_in_thread(
        [],
        env={"FOTOLOTE_HOME": str(tmp_path / "h")},
        platform="linux",
        open_browser=opened,
        logging_setup=bad,
    )
    assert opened.event.wait(15)
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0


def test_fixed_port_option_is_used(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    opened = Recorder()
    thread, _result = run_main_in_thread(
        ["--port", str(port)],
        env={"FOTOLOTE_HOME": str(tmp_path / "h")},
        platform="linux",
        open_browser=opened,
        logging_setup=noop_logging,
    )
    assert opened.event.wait(15)
    assert f":{port}/" in opened.urls[0]
    stop_via_api(opened.urls[0])
    thread.join(15)


# ------------------------------------------------------------------ launch scripts

ROOT = Path(__file__).resolve().parent.parent


def test_launch_scripts_exist_and_are_portable():
    bat = (ROOT / "Abrir Fotolote.bat").read_text(encoding="utf-8")
    command = ROOT / "Abrir Fotolote.command"
    ps1 = (ROOT / "scripts" / "criar-atalho-windows.ps1").read_text(encoding="utf-8")
    assert "pythonw" in bat and "%~dp0" in bat and "fotolote.launcher" in bat
    assert "pause" in bat.lower()
    text = command.read_text(encoding="utf-8")
    assert text.startswith("#!") and "fotolote.launcher" in text and 'dirname "$0"' in text
    if os.name == "posix":
        assert os.access(command, os.X_OK)
    assert "Fotolote.lnk" in ps1 and "WScript.Shell" in ps1 and "Abrir Fotolote.bat" in ps1
    for content in (bat, text, ps1):
        assert "/Users/" not in content and "C:\\Users" not in content


# JANELA-ENTREGUE-BEGIN
def test_after_an_edge_handoff_the_program_ends_when_the_page_goes_quiet(tmp_path):
    """Edge handed the window to another of its processes: the program cannot see it close,
    so it leaves once the page stops giving signs of life (never left running for good)."""
    home = tmp_path / "local"
    edge = FakeEdge()
    edge.done.set()
    opened = Recorder()
    thread, result = run_main_in_thread(
        [],
        env={"LOCALAPPDATA": str(home), "ProgramFiles": "C:/PF"},
        platform="win32",
        popen=lambda cmd: (opened(cmd[1]), edge)[1],
        edge_exists=lambda p: True,
        edge_min_seconds=60,
        handoff_idle_seconds=0.4,
        idle_poll=0.05,
        logging_setup=noop_logging,
    )
    assert opened.event.wait(15)
    thread.join(15)
    assert not thread.is_alive() and result["code"] == 0
    assert not (home / "Fotolote" / "fotolote.lock").exists()


# JANELA-ENTREGUE-END


def test_server_opens_without_asking_the_network_for_a_name(monkeypatch, tmp_path):
    """The standard server looks its own name up; a slow lookup would hold the opening."""
    asked = []
    monkeypatch.setattr(socket, "getfqdn", lambda *a: asked.append(a) or "x")
    server = launcher.web.FotoloteHTTPServer(
        ("127.0.0.1", 0), None, db_path=tmp_path / "a.db", cache_dir=tmp_path, token="t"
    )
    server.server_close()
    assert asked == [] and server.server_port > 0
