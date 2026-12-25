"""F50: the result of a recording tells what it delivered; later adjustments do not change it."""

import time

import pytest
from test_export import _close_sessions, build  # noqa: F401  (autouse: closes what build opens)
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)

from fotolote import export


def recorded(tmp_path, places=1):
    rev, _source, first = build(tmp_path)
    dests = [first, *(tmp_path / f"d{n}" for n in range(1, places))]
    for extra in dests[1:]:
        extra.mkdir()
    export.run_export_multi(
        rev, [{"dest": str(d), "profile": "pen_drive", "color_space": "srgb"} for d in dests]
    )
    return rev, dests


def ids(rev):
    return [p["id"] for p in rev.get_state()["photos"]]


def told(view):
    return [
        (row["resumo"]["exportadas"], row["resumo"]["a_exportar"], row["resumo"]["pendentes"])
        for row in view["destinos"]
    ]


@pytest.mark.parametrize("places", [1, 2])
@pytest.mark.parametrize("how_many", [1, 3])
def test_a_later_adjustment_does_not_change_it(server, tmp_path, places, how_many):  # noqa: F811
    rev, _dests = recorded(tmp_path, places)
    before = server.exports.status(rev)
    for pid in ids(rev)[:how_many]:
        rev.apply_individual_controls(pid, {"exposure_ev": 0.7})
    view = server.exports.status(rev)
    assert view["estado"] == "concluida" and told(view) == [(3, 0, 0)] * places
    assert view["resumo"]["exportadas"] == 3 * places
    assert view["resumo"]["texto"] == before["resumo"]["texto"]


def test_leaving_one_out_afterwards_does_not_change_it(server, tmp_path):  # noqa: F811
    rev, _dests = recorded(tmp_path)
    time.sleep(1.1)  # the marks are kept to the second
    rev.set_left_out(ids(rev)[0], True)
    view = server.exports.status(rev)
    assert told(view) == [(3, 0, 0)]
    assert "na pasta" in view["resumo"]["na_pasta_texto"]  # what is stale, said apart


def test_one_left_out_before_recording_again_is_not_counted(server, tmp_path):  # noqa: F811
    rev, dests = recorded(tmp_path)
    rev.set_left_out(ids(rev)[0], True)
    time.sleep(1.1)
    export.run_export(rev, dests[0])
    assert told(server.exports.status(rev)) == [(2, 0, 1)]


def test_a_failed_recording_stays_told(server, tmp_path):  # noqa: F811
    rev, _source, dest = build(tmp_path)

    def render(path, kind, controls):
        if path.name == "b.jpg":
            raise OSError("x")
        return export.render_linear(path, kind, controls)

    export.run_export(rev, dest, render=render)
    rev.apply_individual_controls(ids(rev)[1], {"exposure_ev": 0.7})
    view = server.exports.status(rev)
    assert told(view) == [(2, 0, 0)] and view["resumo"]["falhas"] == 1
    assert [f["nome"] for f in view["falhas"]] == ["b.jpg"]
