"""F09: with nothing learned, the first automatic edit is the one of the code before F09.

The expected recipes were written by commit c756113 (before any learning code existed).
L12 changed one number on purpose: Shadows of the two backlit photos (no learning involved).
"""

import json
from pathlib import Path

import identity_folder

from fotolote import session

EXPECTED = Path(__file__).parent / "data" / "identidade_f09.json"


def _recipes(rev):
    return {name: json.loads(text) for name, text in identity_folder.recipes(rev).items()}


def test_without_history_the_automatic_edit_is_the_same_number_by_number(tmp_path):
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    source = identity_folder.build(tmp_path / "fotos")
    with session.create_session(tmp_path / "db.sqlite", source) as rev:
        assert _recipes(rev) == expected
        assert rev.redo_automatic()["mudadas"] == 0
        assert _recipes(rev) == expected


def test_a_second_session_with_no_corrections_is_still_the_same(tmp_path):
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    source = identity_folder.build(tmp_path / "fotos")
    for _ in range(3):
        with session.create_session(tmp_path / "db.sqlite", source) as rev:
            assert _recipes(rev) == expected
