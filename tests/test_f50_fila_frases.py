"""C17: the sentences of the queue, the copy and the recording: "1 foto", no first person."""

import re

import pytest

from fotolote import archive, queue

FIRST_PERSON = re.compile(
    r"\b(Encontrei|encontrei|Criei|Não consegui|Já estou|Estou|Vou|Guardei|Gravei)\b"
)


@pytest.mark.parametrize(
    "found, missing, total, expected",
    [
        (1, 0, 1, "A foto está nesta pasta."),
        (0, 1, 1, "A foto não está nesta pasta."),
        (6, 0, 6, "As 6 fotos estão nesta pasta."),
        (0, 3, 3, "Nenhuma das 3 fotos está nesta pasta."),
        (1, 2, 3, "1 de 3 fotos está nesta pasta. 2 fotos não estão aqui."),
        (2, 1, 3, "2 de 3 fotos estão nesta pasta. 1 foto não está aqui."),
    ],
)
def test_found_photos_are_told_in_good_portuguese(found, missing, total, expected):
    assert archive.relink_text(found, missing, 0, total) == expected


@pytest.mark.parametrize("module", [archive, queue], ids=["archive", "queue"])
def test_fixed_sentences_are_not_in_first_person(module):
    texts = [v for k, v in vars(module).items() if k.isupper() and isinstance(v, str)]
    assert texts and not [t for t in texts if FIRST_PERSON.search(t) or "Não encontrei" in t]
