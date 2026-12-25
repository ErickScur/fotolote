"""F50: what changed since the recording is told; a recording of the queue is a recording."""

from pathlib import Path

import pytest
from test_export import (
    NoFaces,
    _close_sessions,  # noqa: F401  (autouse: closes what build opens)
    approve_all,
    build,
    write_source,
)
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)
from test_f50_servidor_entregue import ids, recorded

from fotolote import export, preview, session, web

AGAIN = "Grave de novo para atualizar a entrega."


def changed(view):
    return view["resumo"].get("mudaram_texto", "")


def adjust(rev, pid, value=0.7):
    rev.apply_individual_controls(pid, {"exposure_ev": value})


@pytest.mark.parametrize("places", [1, 2])
def test_nothing_changed_says_nothing(server, tmp_path, places):  # noqa: F811
    rev, _dests = recorded(tmp_path, places)
    assert changed(server.exports.status(rev)) == ""


@pytest.mark.parametrize("places", [1, 2])
@pytest.mark.parametrize(
    ("how_many", "sentence"),
    [(1, "1 foto mudou depois desta gravação."), (3, "3 fotos mudaram depois desta gravação.")],
)
def test_each_changed_photo_is_told_once(server, tmp_path, places, how_many, sentence):  # noqa: F811
    rev, _dests = recorded(tmp_path, places)
    for pid in ids(rev)[:how_many]:
        adjust(rev, pid)
    rev_again = session.load_session(rev.db_path, rev.session_id)  # as after reloading
    assert changed(server.exports.status(rev_again)) == f"{sentence} {AGAIN}"
    rev_again.close()


def test_it_goes_away_when_undone_or_recorded_again(server, tmp_path):  # noqa: F811
    rev, dests = recorded(tmp_path)
    adjust(rev, ids(rev)[0])
    rev.undo()
    assert changed(server.exports.status(rev)) == ""
    adjust(rev, ids(rev)[0])
    export.run_export(rev, dests[0])
    assert changed(server.exports.status(rev)) == ""


def test_one_left_out_afterwards_is_not_a_change_to_record(server, tmp_path):  # noqa: F811
    rev, _dests = recorded(tmp_path)
    adjust(rev, ids(rev)[0])
    rev.set_left_out(ids(rev)[0], True)
    assert changed(server.exports.status(rev)) == ""


def test_while_the_queue_records_the_shoot_is_recording(server, tmp_path):  # noqa: F811
    write_source(tmp_path / "evento" / "a.jpg")
    server.detector = NoFaces()
    rev = server.open_new_session(tmp_path / "evento")
    approve_all(rev)
    dest = tmp_path / "destino"
    dest.mkdir()
    control = export.ExportControl()
    control.pause()
    export.run_export(rev, dest, control=control)  # paused, then handed to the queue
    server.queue.add(
        rev, [{"dest": str(dest), "profile": "pen_drive", "color_space": "srgb"}], None, None
    )
    assert server.queue.store.all_entries()[0]["state"] == "aguardando"
    assert server.exports.status(rev)["estado"] == "pausada"
    assert server.queue.store.claim(server.queue.store.all_entries()[0]["id"])
    view = server.exports.status(rev)
    assert (view["estado"], view["na_fila"], view["espera_segundos"]) == ("em_andamento", True, 0)
    assert view["motivo_pausa"] is None
    assert [d["estado"] for d in view["destinos"]] == ["em_andamento"]
    for act in (server.exports.pause, server.exports.cancel, server.exports.resume):
        with pytest.raises(web.ExportBusy, match="fila"):
            act(rev)


def test_a_failure_in_two_destinations_is_one_photo(server, tmp_path):  # noqa: F811
    rev, _source, dest = build(tmp_path)
    (tmp_path / "outro").mkdir()

    def render(path, kind, controls):
        if Path(path).name == "b.jpg":
            raise OSError("x")
        return export.render_linear(path, kind, controls)

    lines = [
        {"dest": str(d), "profile": "pen_drive", "color_space": "srgb"}
        for d in (dest, tmp_path / "outro")
    ]
    export.run_export_multi(rev, lines, render=render)
    assert "1 foto com falha" in server.exports.status(rev)["resumo"]["texto"]


@pytest.mark.parametrize("sentence", [preview.CHANGED_TEXT, export.REASON_CHANGED])
def test_the_advice_for_a_changed_original_is_one_that_works(sentence):
    assert "devolva o arquivo original ou deixe a foto de fora" in sentence.lower()
    assert "abra o ensaio" not in sentence
