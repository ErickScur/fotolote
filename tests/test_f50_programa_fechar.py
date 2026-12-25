"""F50: the lock lasts as long as the process, a recording is never cut, a dead one frees."""

import errno
import json
import os
import threading
import time

import pytest
from test_f50_programa_abrir import read_until, spawn
from test_launcher import noop_logging, stop_via_api
from test_web import make_photo

from fotolote import launcher, queue, session, web

# A real first process. argv: data folder, seconds per photo, seconds a reading thread is stuck.
PROGRAM = """
import sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from fotolote import export, launcher, web

home, seconds, stuck = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
pool = ThreadPoolExecutor(1)

def slow(*args, **kwargs):
    time.sleep(seconds)
    return export.render_linear(*args, **kwargs)

def create(db, cache, **kwargs):
    server = web.create_server(
        db, cache, export_render=slow, export_join_seconds=0.2, **kwargs)
    if stuck:
        pool.submit(time.sleep, stuck)
    close = server.server_close
    def closing():
        close()
        print("CLOSED", flush=True)
    server.server_close = closing
    print("URL", f"{server.base_url}/?token={server.token}", flush=True)
    return server

linger = float(sys.argv[4])
launcher.EXIT_GRACE_SECONDS = 30.0 if linger else 1.0
sys.argv = ["fotolote", "--no-browser"]  # no arguments given to main: the real program
code = launcher.main(
    env={"FOTOLOTE_HOME": home}, platform="linux", create_server=create,
    logging_setup=lambda d: None, update_transport=None)
if linger:  # main is over, the process is not
    print("RETURNED", flush=True)
    time.sleep(linger)
raise SystemExit(code)
"""


def program(home, seconds=0.0, stuck=0.0, linger=0.0):
    process = spawn(PROGRAM, home, seconds, stuck, linger)
    url = read_until(process, "URL", [])[1]
    deadline = time.monotonic() + 15
    while (launcher.read_lock(home / "fotolote.lock") or {}).get("url") != url:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return process, url


def click(home, *, lock_wait=1.0):
    """A double click in this process: (code, sentences shown, servers it tried to start)."""
    shown, started = [], []

    def create(*args, **kwargs):
        started.append(1)
        raise OSError("basta saber que ia abrir")

    code = launcher.main(
        ["--no-browser"], env={"FOTOLOTE_HOME": str(home)}, platform="linux",
        create_server=create, message_box=lambda t, text: shown.append(text),
        logging_setup=noop_logging, lock_wait=lock_wait,
    )  # fmt: skip
    return code, shown, len(started)


def recording(tmp_path, url):
    """Start recording three synthetic photos through the running program."""
    import urllib.request

    home = tmp_path / "home"
    photos = tmp_path / "fotos"
    photos.mkdir()
    for i in range(3):
        make_photo(photos / f"DSC_{i:04d}.jpg", "NIKON D750", f"2026:01:01 10:00:{i * 9:02d}")
    review = session.create_session(launcher.layout(home)["db"], photos)
    review.close()
    base, _, token = url.partition("/?token=")

    def post(path, body):
        request = urllib.request.Request(
            base + path, data=json.dumps(body).encode(),
            headers={"X-Fotolote-Token": token, "Content-Type": "application/json"},
        )  # fmt: skip
        urllib.request.urlopen(request, timeout=20).read()

    urllib.request.urlopen(
        urllib.request.Request(base + "/api/sessions/latest", headers={"X-Fotolote-Token": token}),
        timeout=20,
    ).read()
    out = tmp_path / "saida"
    post(f"/api/sessions/{review.session_id}/export",
         {"destino": str(out), "perfil": "pen_drive"})  # fmt: skip
    return out


def written(out):
    return [p for p in out.rglob("*.jpg") if not p.name.startswith(".") and p.stat().st_size]


def test_closing_while_recording_keeps_the_lock_until_the_process_ends(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    process, url = program(home, seconds=4.0, stuck=60.0)
    try:
        out = recording(tmp_path, url)
        time.sleep(0.5)
        stop_via_api(url)
        read_until(process, "CLOSED", [])  # the server gave up waiting; the photo goes on
        lock = home / "fotolote.lock"
        old = time.time() - 3600
        launcher.os.utime(lock, (old, old))  # open for a long time: age says nothing
        code, shown, started = click(home)
        assert process.poll() is None, "o processo saiu com a gravação em curso"
        assert lock.exists() and started == 0 and code == 1
        assert len(shown) == 1 and "Espere" in shown[0] and str(tmp_path) not in shown[0]
        assert process.wait(30) == 0  # ends by itself, the stuck reader does not hold it
    finally:
        process.kill()
        process.wait(10)
    assert len(written(out)) == 1  # the photo that was being written was not cut
    assert not lock.exists()
    assert click(home)[2] == 1  # and the program opens again


def test_a_stuck_reader_does_not_hold_the_closing(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    process, url = program(home, stuck=60.0)
    try:
        stop_via_api(url)
        assert process.wait(15) == 0
    finally:
        process.kill()
        process.wait(10)
    assert not (home / "fotolote.lock").exists()


def test_a_killed_program_never_locks_her_out(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    process, _url = program(home)
    code, shown, started = click(home)
    assert (code, shown, started) == (0, [], 0)  # alive: the same window again
    process.kill()
    assert (home / "fotolote.lock").exists()  # left behind, and its pid not yet reaped
    time.sleep(0.2)
    began = time.monotonic()
    assert click(home, lock_wait=10)[2] == 1
    assert time.monotonic() - began < 5
    process.wait(10)


def test_a_program_killed_while_closing_frees_the_opening(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    process, url = program(home, seconds=30.0)
    recording(tmp_path, url)
    time.sleep(0.5)
    stop_via_api(url)
    read_until(process, "CLOSED", [])
    killer = threading.Timer(1.0, process.kill)
    killer.start()
    _code, shown, started = click(home, lock_wait=10)  # waits, and gets in when it dies
    assert started == 1 and not any("Espere" in text for text in shown)
    killer.join()
    process.wait(10)


def test_the_lock_of_the_previous_version_is_still_honoured(tmp_path):
    lock = tmp_path / "fotolote.lock"
    lock.write_text(
        json.dumps({"pid": 999999, "url": "http://127.0.0.1:1/?token=velho"}), encoding="utf-8"
    )
    assert click(tmp_path)[2] == 1
    assert not lock.exists()


# ------------------------------------------------------------------ a disk that cannot lock


def no_system_lock(monkeypatch, home, how):
    if how == "recusa":

        def refuse(handle):
            raise OSError(errno.ENOTSUP, "sem suporte")

        monkeypatch.setattr(launcher, "_system_lock", refuse, raising=False)
    else:  # the file cannot even be opened
        (home / launcher.ALIVE_NAME).mkdir()


def marked_lock(home, pid):
    lock = home / "fotolote.lock"
    lock.write_text(
        json.dumps({"pid": pid, "url": "http://127.0.0.1:1/?token=a", "trava": 1}),
        encoding="utf-8",
    )
    return lock


@pytest.mark.parametrize("how", ["recusa", "nao_abre"])
def test_without_a_system_lock_a_silent_running_program_is_not_doubled(tmp_path, monkeypatch, how):
    no_system_lock(monkeypatch, tmp_path, how)
    lock = marked_lock(tmp_path, os.getpid())
    code, shown, started = click(tmp_path, lock_wait=0.3)
    assert (code, started) == (1, 0) and "Espere" in shown[0] and lock.exists()


@pytest.mark.parametrize("how", ["recusa", "nao_abre"])
def test_without_a_system_lock_a_dead_program_does_not_lock_her_out(tmp_path, monkeypatch, how):
    no_system_lock(monkeypatch, tmp_path, how)
    marked_lock(tmp_path, 999999)
    assert click(tmp_path)[2] == 1


def test_without_a_system_lock_the_lock_makes_no_promise(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / launcher.ALIVE_NAME).mkdir()
    process, _url = program(home)
    try:
        assert "trava" not in launcher.read_lock(home / "fotolote.lock")
    finally:
        process.kill()
        process.wait(10)
    assert click(home)[2] == 1


# ------------------------------------------------------------------ who is waited for


@pytest.mark.parametrize(
    "name",
    [
        f"{web.EXPORT_THREAD_PREFIX}-1",
        queue.THREAD_NAME,
        "fotolote-restore",
        "fotolote-relink-1",
    ],
)
def test_every_thread_that_writes_is_waited_for(name):
    ended = []
    thread = threading.Thread(
        target=lambda: (time.sleep(0.3), ended.append(1)), name=name, daemon=True
    )
    thread.start()
    launcher._wait_for_recordings()
    assert ended == [1]


def test_the_hold_outlives_main_in_the_real_program(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    process, url = program(home, linger=20.0)
    try:
        stop_via_api(url)
        read_until(process, "RETURNED", [])
        assert launcher.hold_instance(home) is None
    finally:
        process.kill()
        process.wait(10)


def test_the_lock_of_a_running_previous_version_is_not_torn_down(tmp_path):
    lock = tmp_path / "fotolote.lock"
    lock.write_text(
        json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:1/?token=velho"}),
        encoding="utf-8",
    )
    code, shown, started = click(tmp_path, lock_wait=0.3)
    assert (code, started) == (1, 0) and "Espere" in shown[0] and lock.exists()


# ------------------------------------------------------------------ Windows: the lock is being read


@pytest.mark.parametrize("trava", [1, 0])
def test_a_lock_another_click_is_reading_is_removed_on_the_next_try(tmp_path, monkeypatch, trava):
    lock = marked_lock(tmp_path, 999999)
    if not trava:
        lock.write_text(json.dumps({"pid": 999999, "url": "http://127.0.0.1:1/?token=a"}))
    unlink = type(lock).unlink
    refusals = [PermissionError(13, "em uso"), PermissionError(13, "em uso")]

    def busy(path, *args, **kwargs):
        if path.name == "fotolote.lock" and refusals:
            raise refusals.pop()
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(type(lock), "unlink", busy)
    _code, _shown, started = click(tmp_path)
    assert started == 1 and refusals == []


def test_a_lock_that_stays_busy_asks_to_wait_instead_of_failing(tmp_path, monkeypatch):
    lock = marked_lock(tmp_path, 999999)
    unlink = type(lock).unlink

    def busy(path, *args, **kwargs):
        if path.name == "fotolote.lock":
            raise PermissionError(13, "em uso")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(type(lock), "unlink", busy)
    code, shown, started = click(tmp_path, lock_wait=0.3)
    assert (code, started) == (1, 0) and "Espere" in shown[0]
