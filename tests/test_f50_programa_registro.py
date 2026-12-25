"""F50: nothing of a folder or photo name survives the log cleaning; numbers and codes stay."""

import pytest

from fotolote import applog

LEAKS = [
    "foto Maria Silva.heic falhou",
    "IMG_77.webp",
    "retrato de Ana.heif",
    "clip da Ana.mov",
    "Ana Paula.jpg",
    "ana paula.jpg",
    "abrindo ~/Fotos/Casamento Ana e Joao",
    "~\\Ensaio Ana",
    "pasta Casamento Ana/Fulana",
    "pasta Casamento Ana\\sub",
    "Casamento Ana/",
    "/opt/Casamento Ana",
    "/private/var/x/Casamento Ana",
    "motivo=Casamento Ana/Fulana",
]


@pytest.mark.parametrize("text", LEAKS)
def test_no_part_of_the_name_survives(text):
    out = applog.sanitize(text).lower()
    for piece in ("ana", "maria", "silva", "paula", "casamento", "fulana", "img_77", "joao"):
        assert piece not in out, out


@pytest.mark.parametrize(
    "text",
    [
        "exportacao fotos=12 ok=true perfil=pen_drive tempo=1.5",
        "queue_run_ended entries=3 phase=concluida",
        "Consulta de versão sem resposta (TimeoutError)",
        "http 403 em 25/12/2026, 1/3 das fotos, erro 0x80070005",
        "GET http://127.0.0.1:8000/?x=1 respondeu 200",
    ],
)
def test_numbers_and_codes_that_help_stay(text):
    assert applog.sanitize(text) == text


def test_key_and_code_before_a_name_stay():
    out = applog.sanitize("falha erro=OSError fotos=12 Ana Paula.jpg")
    assert out == "falha erro=OSError fotos=12 <arquivo>"
    assert applog.sanitize("sessao 3: Ana Paula.heic") == "sessao 3: <arquivo>"
