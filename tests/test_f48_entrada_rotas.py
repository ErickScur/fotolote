"""F48: the refusals written for her reach the screen; anything unexpected stays generic."""

import json
import threading
import time
import urllib.error
import urllib.request

import pytest
from PIL import Image

from fotolote import session, web
from fotolote.selection import SelectionRefused

GENERIC = "Não foi possível concluir a operação solicitada."
SECRET = "/Users/alguem/Fotos/Casamento/DSC_0001.JPG"


@pytest.fixture
def server(tmp_path):
    srv = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "cache")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()
    thread.join(5)


def call(srv, path, payload=None):
    request = urllib.request.Request(
        srv.base_url + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"X-Fotolote-Token": srv.token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as refused:
        return refused.code, json.load(refused)


def folder(tmp_path, *names, photos=("DSC_0001.JPG",)):
    source = tmp_path / "evento"
    source.mkdir()
    for name in photos:
        Image.new("RGB", (8, 8)).save(source / name, "JPEG")
    for name in names:
        (source / name).write_bytes(b"x")
    return source


def choose(srv, source):
    code, view = call(srv, "/api/selection", {"source_dir": str(source)})
    assert code == 200
    return view["token"]


@pytest.mark.parametrize(
    ("names", "sentence"),
    [
        (
            ["a.arw"],
            "1 arquivo ARW não é aceito e ficou de fora. O programa abre fotos JPG e NEF.",
        ),
        ([], "Nenhuma foto foi escolhida."),
    ],
)
def test_a_folder_without_photos_says_why(server, tmp_path, names, sentence):
    source = folder(tmp_path, *names, photos=())
    assert call(server, "/api/selection", {"source_dir": str(source)}) == (400, {"erro": sentence})


def test_chosen_files_of_two_folders(server, tmp_path):
    server.files_picker = lambda: [str(tmp_path / "a" / "1.jpg"), str(tmp_path / "b" / "2.jpg")]
    assert call(server, "/api/selection/files", {}) == (
        400,
        {"erro": "Escolha fotos de uma única pasta."},
    )


@pytest.mark.parametrize(
    ("route", "more", "sentence"),
    [
        ("page", {"token": "velho"}, "Esta escolha terminou. Escolha novamente."),
        ("open", {"token": "velho"}, "Esta escolha terminou. Escolha novamente."),
        ("cancel", {"token": "velho"}, "Esta escolha terminou. Escolha novamente."),
        ("page", {"offset": -1}, "Página inválida."),
        ("open", {"ids": []}, "Marque as fotos que deseja abrir."),
    ],
)
def test_the_refusals_of_a_choice(server, tmp_path, route, more, sentence):
    payload = {"token": choose(server, folder(tmp_path)), **more}
    assert call(server, f"/api/selection/{route}", payload) == (400, {"erro": sentence})


def test_photos_changed_since_the_choice(server, tmp_path):
    source = folder(tmp_path)
    token = choose(server, source)
    (source / "DSC_0001.JPG").write_bytes(b"outra")
    assert call(server, "/api/selection/open", {"token": token}) == (
        400,
        {"erro": "As fotos mudaram desde a escolha. Confira a pasta novamente."},
    )


@pytest.mark.parametrize("failure", [ValueError, OSError])
def test_an_unexpected_failure_keeps_the_generic_sentence(server, tmp_path, monkeypatch, failure):
    def broken(*args, **more):
        raise failure(SECRET)

    monkeypatch.setattr(server.selections, "start", broken)
    source = folder(tmp_path)
    assert call(server, "/api/selection", {"source_dir": str(source)}) == (400, {"erro": GENERIC})


def opened_job(srv, source):
    code, view = call(srv, "/api/sessions", {"source_dir": str(source)})
    assert code == 202
    for _ in range(600):
        if view["estado"] == "falhou":
            return view
        time.sleep(0.02)
        view = call(srv, f"/api/open-jobs/{view['trabalho']}")[1]
    raise AssertionError(view)


@pytest.mark.parametrize(
    ("failure", "sentence"),
    [
        (SelectionRefused("A seleção contém um atalho."), "A seleção contém um atalho."),
        (ValueError(SECRET), web.OPEN_FAILED_TEXT),
    ],
)
def test_a_refusal_found_while_opening(server, tmp_path, monkeypatch, failure, sentence):
    def refuse(*args, **more):
        raise failure

    monkeypatch.setattr(session, "create_session", refuse)
    view = opened_job(server, folder(tmp_path))
    assert view["erro"] == view["texto"] == sentence
