"""F50: a queue request before the database exists is answered, the connection stays up."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from fotolote import web


@pytest.fixture
def server(tmp_path):
    made = web.create_server(
        tmp_path / "banco.sqlite",
        tmp_path / "cache",
        log_dir=tmp_path / "logs",
        diagnostics_dir=tmp_path / "diag",
    )
    threading.Thread(target=made.serve_forever, daemon=True).start()
    yield made
    made.shutdown()
    made.server_close()


@pytest.mark.parametrize(
    "action, body, status",
    [
        ("summary/dismiss", {}, 200),
        ("1/move", {"direction": "subir"}, 404),
        ("1/remove", {}, 404),
        ("1/retry", {}, 404),
    ],
)
def test_queue_action_without_a_database_is_answered(server, action, body, status):
    request = urllib.request.Request(
        f"{server.base_url}/api/queue/{action}",
        data=json.dumps(body).encode("utf-8"),
        headers={"X-Fotolote-Token": server.token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            got, data = answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as refused:
        got, data = refused.code, json.loads(refused.read())
    assert got == status, data
    if status == 404:
        assert data["erro"] == "Este ensaio não está na fila."
