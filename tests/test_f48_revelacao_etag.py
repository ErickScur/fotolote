"""F46 review, kept with F48: the kind of the file is part of the thumbnail's ETag and 304."""

import pytest
from test_f48_revelacao_nef import write_nef
from test_web import call, l05_photo, make_server, raw_get  # noqa: F401

from fotolote import preview


@pytest.mark.parametrize("kind,other", [("nef", "jpeg"), ("jpeg", "nef")])
def test_the_304_follows_the_calculation_of_the_file_kind(
    tmp_path,
    make_server,  # noqa: F811
    monkeypatch,
    kind,
    other,
):
    source = tmp_path / "ensaio"
    source.mkdir()
    write_nef(source / "A_01.NEF")
    l05_photo(source / "B_01.jpg", "NIKON D750", "2026:08:01 10:00:00", (120, 118, 116))
    server = make_server()
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    suffix = ".nef" if kind == "nef" else ".jpg"
    photo = next(p for p in state["photos"] if p["filename"].lower().endswith(suffix))
    base = f"/api/sessions/{state['session_id']}/photos/{photo['id']}/thumb"
    code, headers, _ = raw_get(server, base)
    assert code == 200
    seen = {"If-None-Match": headers["ETag"]}

    monkeypatch.setitem(preview.CALC_VERSION, other, preview.CALC_VERSION[other] + 1)
    code, same, empty = raw_get(server, base, seen)
    assert code == 304 and empty == b"" and same["ETag"] == headers["ETag"]

    monkeypatch.setitem(preview.CALC_VERSION, kind, preview.CALC_VERSION[kind] + 1)
    code, new, data = raw_get(server, base, seen)
    assert code == 200 and new["ETag"] != headers["ETag"] and data[:2] == b"\xff\xd8"
