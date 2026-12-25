"""F50: success is written to the log with numbers only; diagnostics tells no full folder."""

import time

from test_export import NoFaces, write_source
from test_f48_entrada_rotas import call, server  # noqa: F401  (fixture)

from fotolote import applog


def waited(srv, path, field, busy):
    deadline = time.monotonic() + 30
    while True:
        view = call(srv, path)[1]
        if view[field] not in busy:
            return view
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_opening_and_recording_leave_numbers_only(server, tmp_path, monkeypatch):  # noqa: F811
    events = []
    monkeypatch.setattr(applog, "log_event", lambda name, **f: events.append((name, f)))
    server.detector = NoFaces()
    write_source(tmp_path / "evento" / "a.jpg")
    write_source(tmp_path / "evento" / "b.jpg", shift=7)
    code, job = call(server, "/api/sessions", {"source_dir": str(tmp_path / "evento")})
    assert code == 202
    done = waited(
        server,
        f"/api/open-jobs/{job['trabalho']}",
        "estado",
        ("procurando", "lendo", "separando", "editando"),
    )
    sid = done["session_id"]
    assert ("ensaio_aberto", {"fotos": 2}) in events

    dest = tmp_path / "destino"
    dest.mkdir()
    rev = server.get_session(sid)
    for photo in rev.get_state()["photos"]:
        rev.set_approval(photo["id"], "approved", expected_revision=photo["recipe_revision_id"])
    payload = {"destino": str(dest)}
    code, _view = call(server, f"/api/sessions/{sid}/export", payload)
    assert code == 202
    waited(server, f"/api/sessions/{sid}/export", "estado", ("em_andamento",))
    server.exports._runs[sid].thread.join(30)
    assert ("gravacao_terminada", {"destinos": 1, "concluidos": 1}) in events


def test_diagnostics_names_the_folder_without_the_way_to_it(server, tmp_path):  # noqa: F811
    out = tmp_path / "Ana" / "diagnosticos"
    server.diagnostics_dir = out
    server.diagnostics_builder = lambda **kw: out / "pacote.zip"
    code, body = call(server, "/api/diagnostics", {})
    assert (code, body["pasta"], body["arquivo"]) == (200, "diagnosticos", "pacote.zip")
