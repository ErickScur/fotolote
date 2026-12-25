"""F50: a destination paused in an earlier pass is only told; today's recording is not its."""

import shutil
import time

import pytest
from test_export import _close_sessions, build  # noqa: F401  (autouse: closes what build opens)
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)

from fotolote import export, web

TOLD = "parou antes do fim"


def paused(rev, dest, **kw):
    control = export.ExportControl()
    control.pause()
    export.run_export(rev, dest, control=control, **kw)


def done(server, rev):  # noqa: F811
    deadline = time.monotonic() + 30
    while server.exports.status(rev)["estado"] == "em_andamento":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return server.exports.status(rev)


def told(view):
    return view["resumo"]["na_pasta_texto"]


def places(view):
    return [(row["destino"], row["estado"]) for row in view["destinos"]]


def old_then(tmp_path, then="concluded"):
    rev, _source, current = build(tmp_path)
    old = tmp_path / "pen" / "velho"
    old.parent.mkdir()
    paused(rev, old)
    if then == "paused":
        paused(rev, current)
    else:
        export.run_export(rev, current)
    return rev, old, str(current.resolve())


def test_it_is_told_by_folder_name_and_changes_nothing_else(server, tmp_path):  # noqa: F811
    rev, _old, current = old_then(tmp_path)
    view = server.exports.status(rev)
    assert view["estado"] == "concluida" and places(view) == [(current, "concluida")]
    assert view["paradas_antes"] == [{"destino": "velho", "rotulo": "Pen Drive"}]
    assert "“velho” (Pen Drive) " + TOLD in told(view) and str(tmp_path) not in told(view)
    with pytest.raises(web.ExportBusy, match="Não há gravação pausada"):
        server.exports.resume(rev)
    with pytest.raises(web.ExportBusy, match="Não há gravação para cancelar"):
        server.exports.cancel(rev)


@pytest.mark.parametrize("fate", ["gone", "a file now"])
def test_continue_records_only_the_current_pass(server, tmp_path, fate):  # noqa: F811
    rev, old, current = old_then(tmp_path, "paused")
    shutil.rmtree(old.parent)
    if fate == "a file now":
        old.parent.write_text("x", encoding="utf8")
    server.exports.resume(rev)
    view = done(server, rev)
    assert view["estado"] == "concluida" and places(view) == [(current, "concluida")]
    assert TOLD in told(view)


def test_cancel_leaves_the_old_one_alone(server, tmp_path):  # noqa: F811
    rev, old, _current = old_then(tmp_path, "paused")
    view = server.exports.cancel(rev)
    assert view["estado"] == "cancelada" and TOLD in told(view)
    assert [
        j["state"] for j in rev.export_all_jobs() if j["destination"] == str(old.resolve())
    ] == ["pausada"]


@pytest.mark.parametrize("profile", ["pen_drive", "banlek"])
def test_the_same_folder_and_profile_today_hides_the_old_one(server, tmp_path, profile):  # noqa: F811
    rev, _source, folder = build(tmp_path)
    paused(rev, folder, profile=profile)
    paused(rev, folder, profile="pen_drive", creator="outra")  # signed otherwise: a new job
    server.exports.resume(rev)
    view = done(server, rev)
    assert view["estado"] == "concluida"
    expected = [] if profile == "pen_drive" else [{"destino": "destino", "rotulo": "Banlek"}]
    assert view["paradas_antes"] == expected


def test_recording_it_again_clears_the_notice(server, tmp_path):  # noqa: F811
    rev, old, _current = old_then(tmp_path)
    export.run_export(rev, old)
    view = server.exports.status(rev)
    assert view["paradas_antes"] == [] and TOLD not in told(view)
