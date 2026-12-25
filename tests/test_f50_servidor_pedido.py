"""F50: a malformed request is answered with a sentence, never by dropping the connection."""

import json
import urllib.error
import urllib.request

import pytest
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)

BAD = "Dados enviados são inválidos."
BODIES = {
    "nested": '{"a":' + "[" * 100_000 + "]" * 100_000 + "}",
    "huge_integer": '{"limit":1' + "0" * 400 + ',"segundos":1' + "0" * 400 + "}",
    "endless_digits": '{"a":' + "9" * 5000 + "}",
    "huge_float": '{"a":1e400}',
    "not_a_number": '{"a":NaN}',
}
ROUTES = [
    "/api/selection",
    "/api/selection/page",
    "/api/sessions",
    "/api/queue",
    "/api/queue/start",
    "/api/sessions/s_x/timer",
    "/api/sessions/s_x/all/preview-apply",
    "/api/sessions/s_x/photos/p_x/autosave",
    "/api/sessions/s_x/relink",
    "/api/archive/inspect",
    "/api/cache/clear",
]


def post(srv, path, body):
    request = urllib.request.Request(
        srv.base_url + path,
        data=body.encode(),
        headers={"X-Fotolote-Token": srv.token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as refused:
        return refused.code, json.load(refused)


@pytest.mark.parametrize("body", BODIES.values(), ids=BODIES)
def test_every_post_route_refuses_it(server, body):  # noqa: F811
    assert {path: post(server, path, body) for path in ROUTES} == {
        path: (400, {"erro": BAD}) for path in ROUTES
    }


@pytest.mark.parametrize("error", [RecursionError, OverflowError])
def test_a_value_that_breaks_deeper_in_is_refused_too(server, monkeypatch, error):  # noqa: F811
    def broken(*args):
        raise error("x")

    monkeypatch.setattr(server.selections, "cancel", broken)
    assert post(server, "/api/selection/cancel", "{}") == (400, {"erro": BAD})
