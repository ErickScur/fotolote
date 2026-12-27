"""F79 "comparar já no rosto": the trecho starts on the face, stacks measure one same region.

Only synthetic pictures; the boxes are written as the detector would have kept them.
"""

import json

import numpy as np
import pytest
from test_export import NoFaces
from test_f59_perto import (  # noqa: F401  (server: fixture)
    SHIFT,
    SIZE,
    ask,
    error,
    moved,
    noisy,
    open_session,
    save_geometry,
    server,
    texture,
    write_jpeg,
)

from fotolote import closeup, session, stacks

FULL = (1024, 1536)


def box(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h, "score": 0.9}


def keep(rev, source_id, *boxes):
    """Store the boxes of one photo as the face search does."""
    with rev._lock, rev._conn:
        sha = rev.get_source_for_preview(source_id)["sha256"]
        found = {"estado": "ok" if boxes else "sem_rosto", "caixas": list(boxes)}
        rev._save_faces(source_id, sha, found)


def face_point(one):
    return one["x"] + one["w"] / 2, one["y"] + 0.4 * one["h"]


# ---------------------------------------------------------------- stacks: each face its own


def rajada(tmp_path, frames):
    """A session over `frames`, one second apart; the boxes are written by each test."""
    folder = tmp_path / "rajada"
    folder.mkdir()
    for second, picture in enumerate(frames):
        write_jpeg(folder / f"r{second}.jpg", picture, second)
    rev = session.create_session(tmp_path / "db" / "s.sqlite", folder, detector=NoFaces())
    ids = [p["id"] for p in sorted(rev.get_state()["photos"], key=lambda p: p["filename"])]
    return rev, ids


def search(rev, manager=None, criteria=None):
    own = manager or session.StackManager()
    own.build(rev, criteria)
    own._runs[rev.session_id].thread.join(60)
    (pile,) = own.body(rev)["pilhas"]
    if manager is None:
        own.shutdown()
    return pile


def suggested(pile):
    return [n for n, f in enumerate(pile["fotos"]) if f["sugerida"]]


def blur(plane, times=4):
    for _ in range(times):
        for axis in (0, 1):
            plane = (np.roll(plane, 1, axis) + 2 * plane + np.roll(plane, -1, axis)) / 4
    return plane


@pytest.fixture(scope="module")
def layers():
    """(large shapes, fine detail of the background, fine detail of skin)."""
    base = texture(3, FULL)
    base = 0.4 + (blur(base, 3) - base.mean())
    fine, skin = texture(9, FULL), texture(5, FULL)
    return base, fine - blur(fine), (skin - blur(skin)) * 0.6


def pixels(left, top, width, height):
    return box(left / 1536, top / 1024, width / 1536, height / 1024)


def shot(layers, faces, face_sharp):
    """Focus on the faces (`face_sharp`) or behind them; `faces` = (left, top, width, height)."""
    base, fine, skin = layers
    there = np.zeros((*FULL, 1), bool)
    for left, top, width, height in faces:
        there[top : top + height, left : left + width] = True
    face, back = base + skin, base + fine
    face, back = (face, blur(back)) if face_sharp else (blur(face), back)
    return np.clip(np.where(there, face, back), 0, 1)


def person(left):
    return [(left, 300, 200, 260)]


COUPLE = [(150, 300, 160, 220), (1200, 300, 160, 220)]
GUEST = [(660, 300, 200, 260), (1400, 120, 60, 80)]
CASES = {
    "anda 200": (person(500), person(700)),
    "anda 350": (person(500), person(850)),
    "anda 500": (person(500), person(1000)),
    "casal": (COUPLE, COUPLE),
    "convidado ao fundo": (GUEST, GUEST),
}


@pytest.mark.parametrize("case", CASES)
def test_the_sharp_face_wins_over_the_sharp_background(tmp_path, layers, case):
    first, second = CASES[case]
    rev, ids = rajada(tmp_path, [shot(layers, first, True), shot(layers, second, False)])
    with rev:
        keep(rev, ids[0], *(pixels(*f) for f in first))
        keep(rev, ids[1], *(pixels(*f) for f in second))
        pile = search(rev)
    sharp, soft = (f["nitidez"] for f in pile["fotos"])
    assert sharp == 100 and soft < 80
    assert suggested(pile) == [0]


def test_equal_pictures_with_one_box_missing_tie(tmp_path, layers):
    """The face is sharp and the frame is not: measured on the whole frame it would differ."""
    face = pixels(*person(660)[0])
    rev, ids = rajada(tmp_path, [shot(layers, person(660), True)] * 3)
    with rev:
        keep(rev, ids[0], face)
        keep(rev, ids[1], face)
        keep(rev, ids[2])
        pile = search(rev)
    assert [f["nitidez"] for f in pile["fotos"]] == [100, 100, 100]
    assert suggested(pile) == []


@pytest.mark.parametrize("boxless_sharp", [True, False])
def test_a_borrowed_region_never_suggests(tmp_path, layers, boxless_sharp):
    """The person walked and has no box: the neighbour's place shows something else."""
    frames = [
        shot(layers, person(500), not boxless_sharp),
        shot(layers, person(850), boxless_sharp),
    ]
    rev, ids = rajada(tmp_path, frames)
    with rev:
        keep(rev, ids[0], pixels(*person(500)[0]))
        keep(rev, ids[1])
        pile = search(rev)
    assert suggested(pile) == []
    assert {f["motivo"] for f in pile["fotos"]} == {stacks.REASON_TIE}


def test_without_sharpness_a_borrowed_region_changes_no_suggestion(tmp_path, layers):
    rev, ids = rajada(tmp_path, [shot(layers, person(660), True)] * 2)
    with rev:
        keep(rev, ids[0], pixels(*person(660)[0]))
        keep(rev, ids[1])
        pile = search(rev, criteria={"nitidez": False, "exposicao": True, "olhos": False})
    assert suggested(pile) == [0]


def test_a_neighbour_box_that_changed_is_read_again(tmp_path, layers, monkeypatch):
    rev, ids = rajada(tmp_path, [shot(layers, person(660), True)] * 3)
    asked, real = [], stacks.focus
    monkeypatch.setattr(stacks, "focus", lambda t, b=None: asked.append((t.shape, b)) or real(t, b))
    old, new = pixels(*person(660)[0]), pixels(*person(700)[0])
    manager = session.StackManager()
    with rev:
        keep(rev, ids[0], old)
        keep(rev, ids[1], old)
        keep(rev, ids[2])
        search(rev, manager)
        asked.clear()
        keep(rev, ids[1], new)
        search(rev, manager)
        manager.shutdown()
    large = [b for shape, b in asked if max(shape[:2]) > session.STACK_THUMB]
    assert [b["x"] for b in large] == [new["x"]] * 2  # its own and the one that borrows it


def test_a_choice_stored_by_the_previous_measure_stays_hers_or_not_as_it_was(tmp_path):
    """Measure 3 already wrote 2 for her picks: its suggestion is not turned into one."""
    rev, ids = rajada(tmp_path, [texture(3, FULL)] * 3)
    with rev:
        first, last = (
            {"id": i, "nitidez": 100, "sugerida": n == 0} for n, i in enumerate((ids[0], ids[1]))
        )
        result = [{"group_id": None, "members": [first, last]}]
        rev.replace_stacks(result, None)
        (pile,) = rev.get_stacks()["pilhas"]
        rev.set_stack_keep_all(pile["id"], True)  # she clicked the stack, then went back
        rev.set_stack_keep_all(pile["id"], False)
        with rev._lock, rev._conn:
            stored = {**rev._stack_stored(), "medida": 3}
            rev._conn.execute("UPDATE stack_state SET criteria_json = ?", (json.dumps(stored),))
        assert rev.stack_outdated()
        assert rev.chosen_by_her() == set()


# ---------------------------------------------------------------- close up

LEFT = box(0.20, 0.35, 0.10, 0.20)
RIGHT = box(0.55, 0.40, 0.10, 0.20)


def shifted(one):
    return {**one, "x": one["x"] + SHIFT[0] / 1536, "y": one["y"] + SHIFT[1] / 1024}


@pytest.fixture
def pair(server):  # noqa: F811
    made, tmp_path = server
    folder = tmp_path / "ensaio"
    folder.mkdir()
    first = texture(21, FULL)
    write_jpeg(folder / "a.jpg", first, 0)
    write_jpeg(folder / "b.jpg", moved(first, *SHIFT, 21, gain=0.7), 1)
    sid, (a, b) = open_session(made, folder)
    rev = made.get_session(sid)
    assert rev.wait_face_search(30)
    keep(rev, a, RIGHT, LEFT)  # stored order is not the screen order
    keep(rev, b, shifted(LEFT), shifted(RIGHT))
    return made, sid, a, b, rev


def face(made, sid, photo, reference, n, **extra):
    return ask(made, sid, photo, reference, **{"x": None, "y": None, "rosto": n, **extra})


def test_the_second_face_from_the_left_with_crop_and_turn(pair):
    made, sid, a, b, rev = pair
    crop_a = {"rotate_deg": 8.0, "crop": [0.1, 0.1, 0.9, 0.9], "origem": "manual"}
    crop_b = {"rotate_deg": -5.0, "crop": [0.15, 0.1, 0.85, 0.9], "origem": "manual"}
    save_geometry(made, sid, a, crop_a)
    save_geometry(made, sid, b, crop_b)
    geo = {p: rev.get_source_for_preview(p)["controls"]["geometry"] for p in (a, b)}
    expected = closeup.to_shown(face_point(RIGHT), 1536, 1024, geo[a])
    code, own, _ = face(made, sid, a, a, 1)
    assert code == 200 and own["achou"], own
    assert (own["rostos"], own["rosto"]) == (2, 1)
    assert (own["x"], own["y"]) == (own["ref_x"], own["ref_y"])
    assert error((own["x"], own["y"]), expected, (1024, 1536)) < 0.002
    code, other, _ = face(made, sid, b, a, 1)
    assert code == 200 and other["achou"], other
    assert (other["ref_x"], other["ref_y"]) == (own["x"], own["y"])
    there = closeup.to_shown(face_point(shifted(RIGHT)), 1536, 1024, geo[b])
    assert error((other["x"], other["y"]), there, (1024, 1536)) < 0.01


BIG = box(0.55, 0.30, 0.20, 0.36)


@pytest.mark.parametrize("turn", [0.0, 8.0])
def test_the_largest_face_answers_its_number_from_the_left(pair, turn):
    made, sid, a, b, rev = pair
    keep(rev, a, BIG, LEFT)
    keep(rev, b, shifted(BIG), shifted(LEFT))
    if turn:
        crop = {"rotate_deg": turn, "crop": [0.1, 0.1, 0.9, 0.9], "origem": "manual"}
        save_geometry(made, sid, a, crop)
    for photo in (a, b):
        code, got, _ = face(made, sid, photo, a, "maior")
        assert code == 200 and got["achou"], got
        assert (got["rostos"], got["rosto"]) == (2, 1)
    assert (got["ref_x"], got["ref_y"]) == tuple(face(made, sid, a, a, 1)[1][k] for k in "xy")


def test_the_largest_face_is_the_largest_that_shows(pair):
    """The crop leaves a strip of the big face: less of it shows than of the small one."""
    made, sid, a, _b, rev = pair
    keep(rev, a, box(0.20, 0.35, 0.30, 0.40), box(0.65, 0.40, 0.20, 0.35))
    code, got, _ = face(made, sid, a, a, "maior")
    assert code == 200 and got["rosto"] == 0
    crop = {"rotate_deg": 0.0, "crop": [0.34, 0.0, 1.0, 1.0], "origem": "manual"}
    save_geometry(made, sid, a, crop)
    code, got, _ = face(made, sid, a, a, "maior")
    assert code == 200 and (got["rostos"], got["rosto"]) == (2, 1)


def test_no_face_to_be_the_largest(pair):
    made, sid, a, b, rev = pair
    keep(rev, a)
    code, body, _ = face(made, sid, b, a, "maior")
    assert code == 400 and body == {"erro": closeup.NO_FACE_TEXT, "rostos": 0}


def test_a_click_answers_the_faces_too(pair):
    made, sid, a, b, _ = pair
    code, got, _ = ask(made, sid, b, a, x=0.4, y=0.5)
    assert code == 200 and got["achou"]
    assert (got["rostos"], got["rosto"], got["ref_x"], got["ref_y"]) == (2, None, 0.4, 0.5)


def test_a_face_cut_by_the_crop_is_not_counted(pair):
    made, sid, a, _b, _ = pair
    crop = {"rotate_deg": 0.0, "crop": [0.4, 0.0, 1.0, 1.0], "origem": "manual"}
    save_geometry(made, sid, a, crop)
    code, got, _ = face(made, sid, a, a, 0)
    assert code == 200 and got["rostos"] == 1
    assert got["x"] == pytest.approx((face_point(RIGHT)[0] - 0.4) / 0.6)


@pytest.mark.parametrize("n, boxes, total", [(0, (), 0), (2, (LEFT, RIGHT), 2)])
def test_a_face_that_is_not_there_is_refused_in_plain_words(pair, n, boxes, total):
    made, sid, a, b, rev = pair
    keep(rev, a, *boxes)
    for photo in (a, b):
        code, body, _ = face(made, sid, photo, a, n)
        assert code == 400
        text = closeup.NO_FACE_TEXT if not total else closeup.NO_SUCH_FACE_TEXT
        assert body == {"erro": text, "rostos": total}


@pytest.mark.parametrize("estado", ["pendente", "falha", "indisponivel"])
def test_a_photo_not_examined_does_not_claim_there_is_no_face(pair, monkeypatch, estado):
    made, sid, a, _b, rev = pair
    with rev._lock, rev._conn:
        rev._conn.execute("DELETE FROM photo_faces WHERE source_id = ?", (a,))
        if estado == "falha":
            sha = rev.get_source_for_preview(a)["sha256"]
            rev._save_faces(a, sha, {"estado": "falha", "caixas": []})
    if estado == "indisponivel":
        monkeypatch.setattr(rev, "_can_find_faces", lambda: False)
    assert rev.face_boxes(a)["estado"] == estado
    code, body, _ = face(made, sid, a, a, 0)
    pending = estado == "pendente"
    text = closeup.PENDING_FACES_TEXT if pending else closeup.UNSEARCHED_FACES_TEXT
    assert code == 400 and body == {"erro": text, "rostos": 0}
    assert "Clique no ponto" in text and text != closeup.NO_FACE_TEXT


@pytest.mark.parametrize(
    "extra",
    [
        {"rosto": -1},
        {"rosto": True},
        {"rosto": 1.0},
        {"rosto": "0"},
        {"rosto": "Maior"},
        {"rosto": ""},
        {"x": 0.5},
    ],
)
def test_a_bad_face_number_is_refused(pair, extra):
    made, sid, a, b, _ = pair
    code, body, _ = face(made, sid, b, a, 0, **extra)
    assert code == 400 and set(body) == {"erro"}


def test_a_finding_outside_every_box_of_the_other_photo_is_refused(pair):
    made, sid, a, b, rev = pair
    keep(rev, b, box(0.8, 0.8, 0.1, 0.15))
    code, got, _ = face(made, sid, b, a, 0)
    assert code == 200 and not got["achou"]
    assert (got["x"], got["y"]) == (got["ref_x"], got["ref_y"])


def test_the_other_photo_without_a_box_follows_the_old_rule(pair):
    made, sid, a, b, rev = pair
    keep(rev, b)
    code, got, _ = face(made, sid, b, a, 0)
    assert code == 200 and got["achou"]


def test_a_click_away_from_every_face_is_not_held_to_the_boxes(pair):
    made, sid, a, b, rev = pair
    keep(rev, b, box(0.8, 0.8, 0.1, 0.15))
    code, got, _ = ask(made, sid, b, a, x=0.4, y=0.75)
    assert code == 200 and got["achou"]


# ---------------------------------------------------------------- a still object next to the face


def beside_an_object(index, size, gap=0, gone=False):
    """(reference, target, boxes): a small face that moves, a still object against it."""
    width, height = size
    column, row = 384, 256
    back = texture(index)
    skin = texture(index + 100, (height, width))
    thing = np.clip((texture(index + 200, (60, 40)) - 0.25) * 2 + 0.3, 0, 1)

    def paint(x, y, person=True):
        out = back.copy()
        if person:
            out[y - height // 2 :, x - width // 2 :][:height, :width] = skin
        left = column + width // 2 + gap
        out[row - 30 : row + 30, left : left + 40] = thing
        return out

    def placed(x, y):
        return box((x - width // 2) / 768, (y - height // 2) / 512, width / 768, height / 512)

    reference = noisy(paint(column, row), index)
    target = noisy(paint(column - 50, row + 10, not gone), index + 1)
    return reference, target, placed(column, row), placed(column - 50, row + 10)


@pytest.mark.parametrize("size", [(30, 40), (40, 52)])
def test_it_follows_the_face_and_not_the_still_object_beside_it(size):
    right = wrong = 0
    for index in range(12):
        reference, target, here, there = beside_an_object(index, size)
        x, y, found = closeup.relocate(
            reference, target, face_point(here), None, None, [here], [there]
        )
        if found:
            near = error((x, y), face_point(there), SIZE) < 0.01
            right, wrong = right + near, wrong + (not near)
    assert wrong == 0 and right >= 10


def test_the_person_who_is_gone_is_not_found():
    for index in range(12):
        reference, target, here, there = beside_an_object(index, (40, 52), gone=True)
        point = face_point(here)
        answer = closeup.relocate(reference, target, point, None, None, [here], [there])
        assert answer == (*point, False)
