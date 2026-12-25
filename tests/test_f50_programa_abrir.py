"""F50: two double clicks, a port taken by another program, a half installed screen, sentences."""

import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from test_launcher import noop_logging, stop_via_api

from fotolote import launcher, web

ROOT = Path(__file__).resolve().parent.parent

# A real second process: every line on stdin is a double click on that data folder.
CLICKER = """
import sys, threading
from fotolote import launcher, web

def say(*words):
    print(*words, flush=True)

def create(*args, **kwargs):
    say("SERVER")
    return web.create_server(*args, **kwargs)

for line in sys.stdin:
    code = launcher.main(
        [], env={"FOTOLOTE_HOME": line.strip()}, platform="linux", create_server=create,
        open_browser=lambda url: say("OPEN", url), message_box=lambda t, x: say("BOX"),
        logging_setup=lambda d: None, update_transport=None,
    )
    say("DONE", code)
"""


def spawn(script, *args):
    env = {**os.environ, "PYTHONPATH": str(ROOT), "FOTOLOTE_SEM_JANELA": "1"}
    return subprocess.Popen(
        [sys.executable, "-c", script, *map(str, args)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=env,
    )  # fmt: skip


def read_until(process, word, seen):
    while True:
        line = process.stdout.readline().split()
        assert line, "o processo terminou antes da hora"
        seen.append(line)
        if line[0] == word:
            return line


def test_two_real_processes_never_start_two_programs(tmp_path):
    pair = [spawn(CLICKER), spawn(CLICKER)]
    try:
        for turn in range(30):
            home = tmp_path / f"h{turn}"
            home.mkdir()
            if turn % 2:  # a lock left behind by a program that died
                (home / "fotolote.lock").write_text(
                    json.dumps({"pid": 999999, "url": "http://127.0.0.1:1/?token=velho"}),
                    encoding="utf-8",
                )
            for process in pair:
                process.stdin.write(f"{home}\n")
                process.stdin.flush()
            seen = [[], []]
            urls = [read_until(p, "OPEN", s)[1] for p, s in zip(pair, seen, strict=True)]
            assert urls[0] == urls[1], f"rodada {turn}"
            stop_via_api(urls[0])
            for process, lines in zip(pair, seen, strict=True):
                assert read_until(process, "DONE", lines)[1] == "0"
            words = [line[0] for lines in seen for line in lines]
            assert words.count("SERVER") == 1 and "BOX" not in words, f"rodada {turn}: {words}"
    finally:
        for process in pair:
            process.kill()
            process.wait(10)


def test_the_lock_never_exists_without_its_content(tmp_path, monkeypatch):
    lock = tmp_path / "fotolote.lock"
    seen = []
    dump = json.dump

    def watched(data, handle, **kwargs):
        seen.append(lock.exists())
        dump(data, handle, **kwargs)

    monkeypatch.setattr(launcher.json, "dump", watched)
    assert launcher.acquire_lock(lock, "http://127.0.0.1:1/?token=a") is True
    assert seen == [False] and launcher.read_lock(lock)["url"].endswith("a")
    assert [p.name for p in tmp_path.iterdir()] == ["fotolote.lock"]


def test_the_lock_still_works_on_a_disk_without_hard_links(tmp_path, monkeypatch):
    def refuse(*args):
        raise OSError("sem suporte")

    monkeypatch.setattr(launcher.os, "link", refuse)
    monkeypatch.setattr(launcher.os, "rename", refuse)
    lock = tmp_path / "fotolote.lock"
    assert launcher.acquire_lock(lock, "http://127.0.0.1:1/?token=a") is True
    assert launcher.acquire_lock(lock, "http://127.0.0.1:2/?token=b") is False
    assert launcher.read_lock(lock)["url"].endswith("a")


# ------------------------------------------------------------------ who answers on the port


@pytest.fixture
def serve():
    servers = []

    def start(answer):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    answer(self)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/?token=x"

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def page(body, status=200, **headers):
    def answer(handler):
        handler.send_response(status)
        for name, value in headers.items():
            handler.send_header(name, value)
        handler.end_headers()
        handler.wfile.write(body)

    return answer


def test_only_a_page_of_fotolote_counts_as_fotolote(serve):
    ours = b"<!doctype html><head>\n  <title>Fotolote</title>" + b"x" * 200_000
    assert launcher.instance_alive(serve(page(ours))) is True
    assert launcher.instance_alive(serve(page(b"<title>Outro</title>"))) is False
    assert launcher.instance_alive(serve(page(ours, status=403))) is False
    far = b" " * 100_000 + b"<title>Fotolote</title>"
    assert launcher.instance_alive(serve(page(far))) is False
    away = serve(page(ours))
    assert launcher.instance_alive(serve(page(b"", 302, Location=away))) is False


def test_a_proxy_of_the_computer_is_never_asked(serve):
    url = serve(page(b"<title>Fotolote</title>"))
    script = (
        "import sys; from fotolote import launcher; print(launcher.instance_alive(sys.argv[1]))"
    )
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(PYTHONPATH=str(ROOT), http_proxy="http://127.0.0.1:1")
    out = subprocess.run(
        [sys.executable, "-c", script, url],
        check=True,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.stdout.strip() == "True"


def test_the_real_server_is_recognised(tmp_path):
    server = web.create_server(tmp_path / "db.sqlite", tmp_path / "previas")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert launcher.instance_alive(f"{server.base_url}/?token={server.token}") is True
    finally:
        server.shutdown()
        server.server_close()


def test_something_that_is_not_http_or_never_ends_is_not_fotolote(serve):
    def garbage(handler):
        handler.wfile.write(b"ola\r\n\r\n")

    def drip(handler):
        for _ in range(100):
            handler.wfile.write(b"H")
            handler.wfile.flush()
            time.sleep(0.1)

    assert launcher.instance_alive(serve(garbage)) is False
    started = time.monotonic()
    assert launcher.instance_alive(serve(drip), timeout=0.5) is False
    assert time.monotonic() - started < 3


def test_a_port_reused_by_another_program_does_not_stop_the_opening(serve, tmp_path):
    other = serve(page(b"outro"))
    (tmp_path / "fotolote.lock").write_text(
        json.dumps({"pid": 999999, "url": other}), encoding="utf-8"
    )
    opened = []
    threads = []

    def open_browser(url):
        opened.append(url)
        threads.append(threading.Thread(target=stop_via_api, args=(url,)))
        threads[0].start()

    code = launcher.main(
        [], env={"FOTOLOTE_HOME": str(tmp_path)}, platform="linux", open_browser=open_browser,
        logging_setup=noop_logging, update_transport=None,
    )  # fmt: skip
    threads[0].join(10)
    assert code == 0 and len(opened) == 1 and opened[0] != other


# ------------------------------------------------------------------ half installed screen


@pytest.mark.parametrize("missing", ["js/84-detalhe.js", "css/40-bancada.css", "index.html"])
def test_a_missing_screen_part_asks_to_install_again(tmp_path, monkeypatch, caplog, missing):
    static = tmp_path / "tela"
    for folder, names in web.SCREEN_PARTS.values():
        (static / folder).mkdir(parents=True, exist_ok=True)
        for name in names:
            (static / folder / name).write_bytes(b"")
    (static / "index.html").write_bytes(b"")
    (static / missing).unlink()
    monkeypatch.setattr(web, "STATIC_DIR", static)
    shown = []
    caplog.set_level("INFO", logger="fotolote")
    monkeypatch.setattr(launcher.LOG.parent, "propagate", True)
    code = launcher.main(
        ["--no-browser"], env={"FOTOLOTE_HOME": str(tmp_path / "h")}, platform="win32",
        create_server=lambda *a, **k: pytest.fail("no server"), logging_setup=noop_logging,
        message_box=lambda title, text: shown.append(text),
    )  # fmt: skip
    assert code == 1 and "Instale o Fotolote de novo" in shown[0]
    assert "janelas" not in shown[0] and str(tmp_path) not in shown[0]
    part = Path(missing).stem.replace("-", " ")
    assert part in caplog.text and str(tmp_path) not in caplog.text


# ------------------------------------------------------------------ C17


def test_no_sentence_speaks_in_first_person():
    spoken = re.compile(r"(?i)\b(consegui|não consigo|vou|fiz|guardei|encontrei|estou)\b")
    for module in ("update", "launcher", "diagnostics"):
        text = (ROOT / "fotolote" / f"{module}.py").read_text(encoding="utf-8")
        assert not spoken.findall(text), module
