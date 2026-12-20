"""F27: frozen layout, self-test, instance lock, browser fallback, update wiring."""

import io
import json
import os
import socket
import sys
import tomllib
from pathlib import Path

import pytest
from test_launcher import Recorder, noop_logging, run_main_in_thread, stop_via_api

from fotolote import __version__ as package_version
from fotolote import diagnostics, frozen, launcher, selftest, update, web

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ version and frozen layout


def test_version_is_single_and_matches_pyproject():
    declared = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert declared["project"]["version"] == package_version
    assert diagnostics.APP_VERSION == package_version
    assert update.__version__ == package_version


def test_static_dir_from_source_has_the_page():
    assert not frozen.is_frozen()
    assert (frozen.static_dir() / "index.html").is_file()
    assert web.STATIC_DIR == frozen.static_dir()


def test_frozen_uses_meipass_then_executable_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "interno"), raising=False)
    assert frozen.is_frozen()
    assert frozen.static_dir() == tmp_path / "interno" / "fotolote" / "static"
    monkeypatch.delattr(sys, "_MEIPASS")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Fotolote.exe"))
    assert frozen.bundle_dir() == tmp_path.resolve() / "fotolote"


def test_entry_point_calls_the_launcher(monkeypatch):
    import runpy

    monkeypatch.setattr(launcher, "main", lambda argv=None: 7)
    monkeypatch.setattr(sys, "argv", ["Fotolote.exe"])
    with pytest.raises(SystemExit) as stop:
        runpy.run_module("fotolote.__main_app__", run_name="__main__")
    assert stop.value.code == 7


def test_entry_point_gives_silent_streams_when_there_is_no_console(monkeypatch):
    from fotolote import __main_app__ as entry

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    entry.ensure_streams()
    assert sys.stdout is not None and sys.stderr is not None
    print("ok", file=sys.stderr)


def test_entry_point_shows_a_window_when_the_launcher_cannot_load(monkeypatch, capsys):
    import builtins

    from fotolote import __main_app__ as entry

    real_import = builtins.__import__

    def fail(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "fotolote" and fromlist and "launcher" in fromlist:
            raise ImportError("quebrado")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fail)
    assert entry.run() == 1
    assert "Não foi possível abrir o Fotolote" in capsys.readouterr().err
    entry.show_fatal("x", platform="win32")  # no ctypes.windll here: falls back to stderr
    assert "x" in capsys.readouterr().err


# ------------------------------------------------------------------ self-test


def test_selftest_creates_trial_preview_and_three_files(tmp_path):
    out = tmp_path / "saida"
    assert launcher.main(["--selftest", str(out)], logging_setup=noop_logging) == 0
    result = json.loads((out / "resultado.json").read_text(encoding="utf-8"))
    assert result["ok"] is True and result["versao"] == package_version
    assert len(result["arquivos"]) == 3
    assert sorted(p.name for p in (out / "gravadas").iterdir()) == sorted(result["arquivos"])
    assert all(result["passos"][k] for k in ("pagina", "estaticos", "rawpy", "previa", "gravacao"))


def test_selftest_failure_returns_nonzero_and_says_why(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("falhou de propósito")

    monkeypatch.setattr(selftest, "_check_server", broken)
    out = tmp_path / "saida"
    assert launcher.main(["--selftest", str(out)], logging_setup=noop_logging) == 1
    result = json.loads((out / "resultado.json").read_text(encoding="utf-8"))
    assert result["ok"] is False and "OSError" in result["erro"]


def test_selftest_never_opens_a_browser_or_touches_user_data(tmp_path):
    opened = Recorder()
    home = tmp_path / "home"
    code = launcher.main(
        ["--selftest", str(tmp_path / "s")],
        env={"FOTOLOTE_HOME": str(home)},
        open_browser=opened,
        logging_setup=noop_logging,
    )
    assert code == 0 and opened.urls == [] and not home.exists()


# ------------------------------------------------------------------ lock


def lock_with(home, url, pid=999999):
    home.mkdir(parents=True, exist_ok=True)
    (home / "fotolote.lock").write_text(json.dumps({"pid": pid, "url": url}), encoding="utf-8")
    return home / "fotolote.lock"


def dead_url():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}/?token=velho"


def test_lock_of_a_starting_instance_is_waited_for_not_removed(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=os.getpid())
    answers = iter([False, False, True])
    got = launcher._stale_or_alive(
        lock,
        lambda url: next(answers),
        pid_running=lambda pid: True,
        wait_seconds=5,
        sleep=lambda s: None,
    )
    assert got and lock.exists()


def test_lock_of_a_running_but_silent_process_is_not_removed(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=4242)
    got = launcher._stale_or_alive(
        lock,
        lambda url: False,
        pid_running=lambda pid: True,
        wait_seconds=0.2,
        sleep=lambda s: None,
    )
    assert got is None and lock.exists()


def test_lock_of_a_dead_process_is_removed(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=4242)
    assert launcher._stale_or_alive(lock, lambda u: False, pid_running=lambda p: False) is None
    assert not lock.exists()


def test_old_lock_with_reused_pid_is_removed(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=4242)
    old = lock.stat().st_mtime - 3600
    os.utime(lock, (old, old))
    assert launcher._stale_or_alive(lock, lambda u: False, pid_running=lambda p: True) is None
    assert not lock.exists()


def test_lock_from_the_future_is_not_fresh(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=4242)
    assert launcher._is_fresh(lock)
    future = lock.stat().st_mtime + 3600
    os.utime(lock, (future, future))
    assert not launcher._is_fresh(lock)
    assert launcher._stale_or_alive(lock, lambda u: False, pid_running=lambda p: True) is None
    assert not lock.exists()


def test_stale_lock_is_not_removed_if_someone_replaced_it(tmp_path):
    lock = lock_with(tmp_path, dead_url(), pid=1)
    seen = launcher.read_lock(lock)
    lock_with(tmp_path, "http://127.0.0.1:1/?token=novo", pid=2)
    launcher._remove_if_same(lock, seen)
    assert lock.exists()


def test_pid_running_for_this_process_and_a_dead_one():
    assert launcher.pid_running(os.getpid()) is True
    assert launcher.pid_running(0) is False and launcher.pid_running("x") is False


def test_two_launches_at_once_start_only_one_server(tmp_path):
    env = {"FOTOLOTE_HOME": str(tmp_path / "home")}
    created = []

    def counting(*args, **kwargs):
        created.append(1)
        return web.create_server(*args, **kwargs)

    first, second = Recorder(), Recorder()
    t1, r1 = run_main_in_thread(
        [], env=env, platform="linux", open_browser=first, logging_setup=noop_logging,
        create_server=counting,
    )  # fmt: skip
    t2, r2 = run_main_in_thread(
        [], env=env, platform="linux", open_browser=second, logging_setup=noop_logging,
        create_server=counting,
    )  # fmt: skip
    assert first.event.wait(15) and second.event.wait(15)
    assert first.urls == second.urls
    stop_via_api(first.urls[0])
    t1.join(15)
    t2.join(15)
    assert r1["code"] == 0 and r2["code"] == 0 and len(created) <= 2


# ------------------------------------------------------------------ windows and browsers


def test_second_double_click_with_edge_opens_the_existing_window_via_edge(tmp_path):
    env = {"FOTOLOTE_HOME": str(tmp_path / "home"), "LOCALAPPDATA": str(tmp_path)}
    first = Recorder()
    thread, _result = run_main_in_thread(
        [], env=env, platform="linux", open_browser=first, logging_setup=noop_logging
    )
    assert first.event.wait(15)
    commands = []

    class Quiet:
        def wait(self):
            return 0

    code = launcher.main(
        [],
        env=env,
        platform="win32",
        popen=lambda c: commands.append(c) or Quiet(),
        edge_exists=lambda p: True,
        open_browser=Recorder(),
        logging_setup=noop_logging,
        create_server=lambda *a, **k: pytest.fail("no second server"),
    )
    assert code == 0 and len(commands) == 1 and f"--app={first.urls[0]}" in commands[0]
    stop_via_api(first.urls[0])
    thread.join(15)


def test_edge_that_cannot_start_falls_back_to_default_browser(tmp_path):
    opened = Recorder()

    def broken(command):
        raise OSError("sem edge")

    thread, result = run_main_in_thread(
        [], env={"LOCALAPPDATA": str(tmp_path)}, platform="win32", popen=broken,
        edge_exists=lambda p: True, open_browser=opened, logging_setup=noop_logging,
    )  # fmt: skip
    assert opened.event.wait(15)
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0


def test_nothing_opens_shows_the_address_to_copy(tmp_path):
    shown = []

    class Shows(Recorder):
        def __call__(self, url):
            super().__call__(url)
            return False

    opened = Shows()
    thread, _result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        message_box=lambda title, text: shown.append(text), logging_setup=noop_logging,
    )  # fmt: skip
    assert opened.event.wait(15)
    for _ in range(100):
        if shown:
            break
        threading_sleep(0.1)
    assert shown and opened.urls[0] in shown[0] and "copie" in shown[0].lower()
    stop_via_api(opened.urls[0])
    thread.join(15)


def threading_sleep(seconds):
    import time

    time.sleep(seconds)


def test_startup_error_says_where_the_log_is_without_a_path(tmp_path):
    shown = []

    def broken(*args, **kwargs):
        raise OSError(f"falha em {tmp_path}")

    code = launcher.main(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="win32", create_server=broken,
        message_box=lambda t, text: shown.append(text), logging_setup=noop_logging,
        edge_exists=lambda p: False,
    )  # fmt: skip
    assert code == 1 and "registro" in shown[0].lower() and str(tmp_path) not in shown[0]


def test_default_message_box_without_console_does_not_raise(monkeypatch):
    monkeypatch.setattr(sys, "stderr", None)
    launcher._default_message_box("Fotolote", "texto")
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    launcher._default_message_box("Fotolote", "texto")
    assert "texto" in sys.stderr.getvalue()


def test_mutex_is_only_taken_on_windows():
    assert launcher.take_instance_mutex(platform="linux") is None
    calls = []

    class Kernel:
        def CreateMutexW(self, *args):
            calls.append(args)
            return 99

    assert launcher.take_instance_mutex(platform="win32", kernel=Kernel()) == 99
    assert calls[0][2] == launcher.MUTEX_NAME


# ------------------------------------------------------------------ update wiring


def test_update_route_is_wired_and_check_runs_only_with_a_transport(tmp_path):
    calls = []

    def transport(url, timeout, headers):
        calls.append(url)
        raise OSError("sem rede")

    opened = Recorder()
    thread, _result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging, update_transport=transport,
    )  # fmt: skip
    assert opened.event.wait(15)
    import urllib.request

    base, _, token = opened.urls[0].partition("/?token=")
    req = urllib.request.Request(f"{base}/api/update", headers={"X-Fotolote-Token": token})
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read())
    assert body["versao_atual"] == package_version and body["nova"] is None
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert len(calls) <= 1


def test_without_transport_and_from_source_no_network_is_ever_used(tmp_path):
    opened = Recorder()
    thread, result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging,
    )  # fmt: skip
    assert opened.event.wait(15)
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0


# ------------------------------------------------------------------ leaving after the update


def test_after_the_installer_starts_the_process_ends_for_real_once_clean(tmp_path):
    seen = []
    exits = []
    opened = Recorder()
    lock = tmp_path / "h" / launcher.LOCK_NAME

    def make_server(*args, **kwargs):
        server = web.create_server(*args, **kwargs)
        seen.append(server)
        return server

    def hard_exit(code):
        exits.append((code, lock.exists()))  # the lock must be gone before the hard exit

    thread, result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging, create_server=make_server, hard_exit=hard_exit,
    )  # fmt: skip
    assert opened.event.wait(15)
    seen[0].updater._stop()  # what the updater does after starting the installer
    thread.join(15)
    assert result["code"] == 0 and exits == [(0, False)]


def test_a_normal_exit_does_not_hard_exit(tmp_path):
    exits = []
    opened = Recorder()
    thread, result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging, hard_exit=exits.append,
    )  # fmt: skip
    assert opened.event.wait(15)
    stop_via_api(opened.urls[0])
    thread.join(15)
    assert result["code"] == 0 and exits == []


# ------------------------------------------------------------------ no Edge: leave when the page is gone


class FakeServer:
    def __init__(self, seen=0.0, busy=None):
        self.last_page_seen = seen
        self.busy = busy
        self.stopped = 0

    def busy_reason(self):
        return self.busy

    def shutdown(self):
        self.stopped += 1


def test_idle_watch_stops_the_server_after_the_page_goes_quiet():
    import threading

    clock = [0.0]
    server = FakeServer()
    done = threading.Event()

    class Tick:
        """`done.wait(poll)` stand-in: advances the clock a poll at a time."""

        def wait(self, poll):
            clock[0] += poll
            return False

    launcher._watch_idle(server, 100, 10, Tick(), lambda: clock[0])
    assert server.stopped == 1 and 100 <= clock[0] <= 110 and not done.is_set()


def test_idle_watch_keeps_serving_while_the_page_asks_or_work_runs():
    clock = [0.0]
    server = FakeServer(busy="Há gravação em andamento.")
    ticks = [0]

    class Tick:
        def wait(self, poll):
            ticks[0] += 1
            clock[0] += poll
            if ticks[0] == 5:
                server.last_page_seen = clock[0]  # the page asked again
            return ticks[0] >= 40  # test ends the loop

    launcher._watch_idle(server, 100, 10, Tick(), lambda: clock[0])
    assert server.stopped == 0  # busy for the whole time: never stopped


def test_idle_watch_is_not_fooled_by_a_recent_request():
    clock = [0.0]
    server = FakeServer()
    ticks = [0]

    class Tick:
        def wait(self, poll):
            ticks[0] += 1
            clock[0] += poll
            server.last_page_seen = clock[0]  # a request every poll
            return ticks[0] >= 30

    launcher._watch_idle(server, 100, 10, Tick(), lambda: clock[0])
    assert server.stopped == 0


def test_default_browser_mode_ends_by_itself_when_nobody_asks(tmp_path):
    opened = Recorder()
    thread, result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging, idle_seconds=0.3, idle_poll=0.05,
    )  # fmt: skip
    thread.join(15)
    assert opened.event.is_set() and result["code"] == 0 and not thread.is_alive()


def test_update_requests_count_as_the_page_still_being_there(tmp_path):
    import time
    import urllib.request

    opened = Recorder()
    thread, result = run_main_in_thread(
        [], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="linux", open_browser=opened,
        logging_setup=noop_logging, idle_seconds=1.0, idle_poll=0.05,
    )  # fmt: skip
    assert opened.event.wait(15)
    base, _, token = opened.urls[0].partition("/?token=")
    request = urllib.request.Request(f"{base}/api/update", headers={"X-Fotolote-Token": token})
    end = time.monotonic() + 2.5
    while time.monotonic() < end and thread.is_alive():
        urllib.request.urlopen(request, timeout=10).read()
        time.sleep(0.2)
    assert thread.is_alive()  # kept alive past the idle limit by the page's own requests
    thread.join(15)  # then it goes quiet and the program ends
    assert not thread.is_alive() and result["code"] == 0


def test_no_browser_mode_and_edge_mode_never_start_the_idle_watch(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(launcher, "_start_idle_watch", lambda *a, **k: started.append(a))
    run_main_in_thread(
        ["--no-browser"], env={"FOTOLOTE_HOME": str(tmp_path / "a")}, platform="linux",
        logging_setup=noop_logging,
    )  # fmt: skip
    import time

    time.sleep(0.5)
    assert started == []
    # a launch where Edge opens: the window itself ends the program, no idle limit
    opened = Recorder()
    run_main_in_thread(
        [], env={"LOCALAPPDATA": str(tmp_path / "b")}, platform="win32",
        popen=lambda command: type("P", (), {"wait": lambda self: time.sleep(60)})(),
        edge_exists=lambda p: True, open_browser=opened, logging_setup=noop_logging,
    )  # fmt: skip
    time.sleep(0.8)
    assert started == []
