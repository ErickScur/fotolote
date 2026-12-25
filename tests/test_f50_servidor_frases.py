"""F50: a refused folder and a picture that cannot be made say why, without any path."""

import pytest
from test_export import NoFaces, write_source
from test_f48_entrada_rotas import call, server  # noqa: F401  (fixture)
from test_f50_servidor_previa import get

from fotolote import preview, web


def refused_folders(srv, tmp_path):
    (tmp_path / "arquivo.txt").write_text("x", encoding="utf8")
    return {
        "missing": (tmp_path / "nao_existe", preview.MISSING_FOLDER_TEXT),
        "file": (tmp_path / "arquivo.txt", preview.NOT_A_FOLDER_TEXT),
        "data": (srv.cache.cache_dir.parent, web.PROGRAM_FOLDER_TEXT),
    }


@pytest.mark.parametrize("route", ["/api/selection", "/api/sessions"])
@pytest.mark.parametrize("which", ["missing", "file", "data"])
def test_the_folder_choice_says_why(server, tmp_path, route, which):  # noqa: F811
    server.cache.cache_dir.mkdir(parents=True, exist_ok=True)
    path, sentence = refused_folders(server, tmp_path)[which]
    assert call(server, route, {"source_dir": str(path)}) == (400, {"erro": sentence})


def test_a_shortcut_folder_says_why(server, tmp_path, monkeypatch):  # noqa: F811
    source = tmp_path / "atalho"
    source.mkdir()
    monkeypatch.setattr(preview, "linked", lambda path: path == source)
    assert call(server, "/api/selection", {"source_dir": str(source)}) == (
        400,
        {"erro": preview.LINKED_FOLDER_TEXT},
    )


@pytest.fixture
def photo(server, tmp_path):  # noqa: F811
    write_source(tmp_path / "evento" / "a.jpg")
    server.detector = NoFaces()
    rev = server.open_new_session(tmp_path / "evento")
    server.cache.clear()
    pid = rev.get_state()["photos"][0]["id"]
    return server, f"/api/sessions/{rev.session_id}", pid


@pytest.mark.parametrize(
    ("error", "preview_text", "thumb_text"),
    [
        (RuntimeError("/x/y"), web.PREVIEW_FAILED_TEXT, web.THUMB_FAILED_TEXT),
        (PermissionError("/x/y"), web.UNREACHABLE_TEXT, web.UNREACHABLE_TEXT),
    ],
)
def test_a_picture_that_fails_says_why(photo, monkeypatch, error, preview_text, thumb_text):
    srv, base, pid = photo

    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(preview, "_load_proxy_linear", broken)
    assert get(srv, f"{base}/preview/{pid}") == (400, preview_text)
    assert get(srv, f"{base}/photos/{pid}/thumb") == (400, thumb_text)
    for light in (True, False):
        payload = {"controls": {}, "ultimo_vale": light}
        assert call(srv, f"{base}/preview/{pid}", payload) == (400, {"erro": preview_text})
