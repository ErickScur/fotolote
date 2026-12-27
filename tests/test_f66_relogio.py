"""F66: two cameras in the order it happened. Synthetic photos only."""

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from contextlib import closing

import numpy as np
import pytest
from PIL import Image

from fotolote import archive, groups, regroup, session, web

BIG, SMALL = "NIKON D750", "NIKON D7000"


@pytest.fixture(autouse=True)
def one_group_per_photo(monkeypatch):
    """The division is not what is tested here: every photo starts in a group of its own."""
    monkeypatch.setattr(groups, "propose", lambda stream, *_: (list(stream["order"]), {}))


def make_photo(path, clock, camera, seed):
    """`clock` = "HH:MM" (or "DD HH:MM") read by the camera, None for a photo without time."""
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update({34855: 400, 40961: 1})
    if clock:
        day, _, hour = f"01 {clock}".rpartition(" ")
        sub[36867] = f"2026:07:{day[-2:]} {hour}:00"
    pixels = np.full((64, 96, 3), 60 + seed * 12, dtype=np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94)


def shoot(tmp_path, small=("09:57", "10:12"), big=("10:00", "10:10", "10:20"), name="s"):
    """a1.. from the camera with more photos (the reference), b1.. from the other one."""
    source = tmp_path / "ensaio"
    for number, clock in enumerate(big, 1):
        make_photo(source / f"a{number}.jpg", clock, BIG, number)
    for number, clock in enumerate(small, 1):
        make_photo(source / f"b{number}.jpg", clock, SMALL, number + len(big))
    return session.create_session(tmp_path / f"db_{name}" / "s.sqlite", source)


def ids(rev):
    return {p["filename"][:-4]: p["id"] for p in rev.get_state()["photos"]}


def groups_of(rev):
    state = rev.get_state()
    name = {p["id"]: p["filename"][:-4] for p in state["photos"]}
    return [[name[i] for i in g["member_ids"]] for g in state["groups"]]


def mark(rev, first="a1", second="b1", apply=True):
    found = ids(rev)
    return regroup.clock(rev, [found[first], found[second]], apply)


def test_without_using_it_the_order_is_one_camera_after_the_other(tmp_path):
    with shoot(tmp_path) as rev:
        assert groups_of(rev) == [["b1"], ["b2"], ["a1"], ["a2"], ["a3"]]


def test_preview_says_camera_difference_and_groups_and_writes_nothing(tmp_path):
    with shoot(tmp_path) as rev:
        before = rev.get_state()
        found = mark(rev, apply=False)
        assert found == {
            "camera": SMALL,
            "diferenca": 180,
            "grupos_mudam": 3,
            "aplicado": False,
            "texto": "O relógio da NIKON D7000 está 3 min atrasado. 3 grupos mudam de lugar.",
        }
        assert rev.get_state() == before
        assert rev.camera_clock() == {}


def test_three_minutes_apart_are_interleaved_and_the_read_time_stays(tmp_path):
    with shoot(tmp_path) as rev:
        read = {p["id"]: p["capture"] for p in rev.get_state()["photos"]}
        answer = mark(rev, "b1", "a1")  # the order of the marks does not matter
        assert (answer["camera"], answer["diferenca"], answer["aplicado"]) == (SMALL, 180, True)
        assert groups_of(rev) == [["b1"], ["a1"], ["a2"], ["b2"], ["a3"]]
        assert answer["state"] == rev.get_state()
        assert {p["id"]: p["capture"] for p in rev.get_state()["photos"]} == read
        assert rev.camera_clock() == {BIG: 0, SMALL: 180}


def test_zero_difference_interleaves_too(tmp_path):
    with shoot(tmp_path, small=("10:00", "10:15")) as rev:
        answer = mark(rev)
        assert answer["diferenca"] == 0
        assert "mesma hora" in answer["texto"]
        assert groups_of(rev) == [["b1"], ["a1"], ["a2"], ["b2"], ["a3"]]


def test_clock_ahead_has_a_negative_difference(tmp_path):
    with shoot(tmp_path, small=("10:03", "10:18")) as rev:
        answer = mark(rev, apply=False)
        assert answer["diferenca"] == -180
        assert "3 min adiantado" in answer["texto"]


def test_undo_gives_the_order_back_with_every_choice(tmp_path):
    with shoot(tmp_path) as rev:
        found = ids(rev)
        rev.apply_individual_controls(found["a2"], {"exposure_ev": 0.5})
        rev.set_left_out(found["b2"], True)
        before = rev.get_state()
        saved = rev.saved_info()["mudancas"]
        mark(rev)
        after = rev.get_state()
        keep = ("controls", "is_exception", "left_out", "recipe_revision_id", "group_id")
        assert {p["id"]: [p[k] for k in keep] for p in after["photos"]} == {
            p["id"]: [p[k] for k in keep] for p in before["photos"]
        }
        assert rev.saved_info()["mudancas"] > saved  # the copy of the session goes out of date
        marked = rev.saved_info()["mudancas"]
        undone = rev.undo()
        assert undone.pop("biblioteca") and before.pop("biblioteca")  # "saved at" moved on
        assert undone == before
        assert rev.camera_clock() == {}
        assert rev.saved_info()["mudancas"] > marked


def test_marking_the_same_again_changes_nothing_and_adds_no_undo(tmp_path):
    with shoot(tmp_path) as rev:
        before = groups_of(rev)
        mark(rev)
        again = mark(rev)
        assert again["grupos_mudam"] == 0
        assert "Nada mudou" in again["texto"]
        rev.undo()
        assert groups_of(rev) == before


def test_a_difference_that_moves_nothing_is_still_kept_in_the_saved_copy(tmp_path):
    with shoot(tmp_path, small=("09:00",), big=("10:00", "10:10")) as rev:
        before, saved = groups_of(rev), rev.saved_info()["mudancas"]
        answer = mark(rev)
        assert (answer["diferenca"], answer["grupos_mudam"]) == (3600, 0)
        assert groups_of(rev) == before
        assert rev.saved_info()["mudancas"] > saved


def test_group_with_two_cameras_is_ordered_and_untimed_follows_the_previous(tmp_path):
    with shoot(tmp_path, big=("10:00", "10:10", "10:20", None)) as rev:
        groups = rev.get_state()["groups"]
        where = {name: g["id"] for g, names in zip(groups, groups_of(rev)) for name in names}
        together = [where[n] for n in ("a2", "a4", "b1", "a3")]
        for other in together[1:]:
            if other != together[0]:
                rev.merge_groups(together[0], other)
        merged = next(g for g in groups_of(rev) if "b1" in g)
        assert merged.index("a2") < merged.index("b1")
        previous = merged[merged.index("a4") - 1]
        mark(rev)
        merged = next(g for g in groups_of(rev) if "b1" in g)
        assert merged.index("b1") < merged.index("a2")
        assert merged[merged.index("a4") - 1] == previous


@pytest.mark.parametrize(
    "pair, text",
    [
        (("a1", "a2"), regroup.SAME_CAMERA_TEXT),
        (("a1", "a1"), regroup.PICK_TWO_TEXT),
        (("a1", "nada"), regroup.PICK_TWO_TEXT),
        (("a1",), regroup.PICK_TWO_TEXT),
        (("a1", "b1", "b2"), regroup.PICK_TWO_TEXT),
        (("a1", "b2"), regroup.NO_TIME_TEXT),
    ],
)
def test_refusals_write_nothing(tmp_path, pair, text):
    with shoot(tmp_path, small=("09:57", None)) as rev:
        found = ids(rev)
        before = rev.get_state()
        with pytest.raises(ValueError, match=text.split(".")[0]):
            regroup.clock(rev, [found.get(n, n) for n in pair], True)
        assert rev.get_state() == before
        assert rev.camera_clock() == {}


def test_regroup_and_a_late_photo_use_the_corrected_time(tmp_path):
    with shoot(tmp_path) as rev:
        mark(rev)
        layout = regroup._layout(rev)
        times = {m["rel_path"]: m["capture"] for g in layout for m in g["members"]}
        assert times["b1.jpg"] == "2026:07:01 10:00:00"
        assert times["a1.jpg"] == "2026:07:01 10:00:00"
        found = {p["filename"][:-4]: p["group_id"] for p in rev.get_state()["photos"]}
        with rev._lock:  # no difference of its own; b2 is 10:12 as read, 10:15 corrected
            late = {"camera": "OUTRA", "capture": "2026:07:01 10:16:00"}
            assert rev._place_adopted(late, "x")[0] == found["b2"]
            # its camera has one: 10:05 as read is 10:08, nearer b2 (10:15) than b1 (10:00)
            late = {"camera": SMALL, "capture": "2026:07:01 10:05:00"}
            assert rev._place_adopted(late, "x")[0] == found["b2"]


def test_saved_copy_restores_the_difference_and_the_order(tmp_path):
    copies = tmp_path / "copias"
    copies.mkdir()
    with shoot(tmp_path) as rev:
        assert "relogios" not in archive.build_document(rev)
        groups = rev.get_state()["groups"]
        rev.merge_groups(groups[0]["id"], groups[2]["id"])  # b1 and a1 together
        rev.apply_individual_controls(ids(rev)["a1"], {"exposure_ev": 0.5})
        mark(rev)
        order = groups_of(rev)
        assert order[0] == ["b1", "a1"]
        target = archive.export_archive(rev, copies)
    document = archive.read_document(target)
    assert document["relogios"] == {BIG: 0, SMALL: 180}
    source = tmp_path / "ensaio"
    with session.create_session(tmp_path / "outro" / "s.sqlite", source) as new:
        plan = archive.plan_restore(document, source)
        archive.apply_restore(new, document, plan, plan["mapa"])
        assert new.camera_clock() == {BIG: 0, SMALL: 180}
        assert groups_of(new) == order


@pytest.mark.parametrize("bad", [[], {"x": 1.5}, {"x": True}, {"x": "1"}, {"x": 10**12}])
def test_a_copy_with_a_broken_clock_is_refused(tmp_path, bad):
    with shoot(tmp_path) as rev:
        document = archive.build_document(rev)
    document["relogios"] = bad
    with pytest.raises(ValueError, match="cópia"):
        archive.validate_document(json.loads(json.dumps(document)))


def test_route_previews_applies_refuses_and_undoes(tmp_path):
    with shoot(tmp_path, name="local") as rev:
        session_id, found, db = rev.session_id, ids(rev), tmp_path / "db_local" / "s.sqlite"
    server = web.create_server(db, tmp_path / "cache", host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(path, payload):
        request = urllib.request.Request(
            server.base_url + f"/api/sessions/{session_id}{path}",
            data=json.dumps(payload).encode(),
            headers={"X-Fotolote-Token": server.token, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    try:
        pair = [found["a1"], found["b1"]]
        status, body = post("/clock", {"fotos": pair, "aplicar": False})
        assert (status, body["diferenca"], "state" in body) == (200, 180, False)
        status, body = post("/clock", {"fotos": pair, "aplicar": True})
        assert (status, body["aplicado"], body["state"]["summary"]["can_undo"]) == (200, True, True)
        status, body = post("/clock", {"fotos": [found["a1"], found["a2"]], "aplicar": False})
        assert (status, body) == (400, {"erro": regroup.SAME_CAMERA_TEXT})
        for payload in ({"fotos": pair, "aplicar": "sim"}, {"fotos": "a1"}, {}):
            status, body = post("/clock", payload)
            assert status == 400 and set(body) == {"erro"}
        assert post("/undo", {})[0] == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM camera_clock").fetchone()[0] == 0
    assert web.SAVE_ROUTE.fullmatch(f"/api/sessions/{session_id}/clock")


THIRD, FOURTH = "NIKON Z5", "NIKON D90"


def cameras(tmp_path, *spec):
    """`spec`: (prefix, camera, times)."""
    source, seed = tmp_path / "ensaio", 0
    for prefix, camera, clocks in spec:
        for number, clock in enumerate(clocks, 1):
            seed += 1
            make_photo(source / f"{prefix}{number}.jpg", clock, camera, seed)
    return session.create_session(tmp_path / "db_c" / "s.sqlite", source)


def three(tmp_path):
    """a1, b1 and c1 are the same moment: b is 3 min behind a, c is 1 h ahead."""
    big = ["10:00", "10:10", "10:20", "10:30"]
    return cameras(
        tmp_path, ("a", BIG, big), ("b", SMALL, ["09:57"]), ("c", THIRD, ["11:00", "11:12"])
    )


def moments(rev):
    layout = regroup._layout(rev)
    return {m["rel_path"][:-4]: m["capture"][11:16] for g in layout for m in g["members"]}


AB, AC, BC = ("a1", "b1"), ("a1", "c1"), ("b1", "c1")


@pytest.mark.parametrize("marks", [(AB, AC), (AB, BC), (AC, AB), (AC, BC), (BC, AB), (BC, AC)])
def test_a_third_camera_keeps_what_was_already_right(tmp_path, marks):
    with three(tmp_path) as rev:
        for pair in marks:
            mark(rev, *pair)
        times = moments(rev)
        assert times["a1"] == times["b1"] == times["c1"]
        rest = next(pair for pair in (AB, AC, BC) if pair not in marks)
        assert mark(rev, *rest, apply=False)["grupos_mudam"] == 0


def test_the_camera_named_is_the_one_adjusted(tmp_path):
    with three(tmp_path) as rev:
        mark(rev, *AB)
        answer = mark(rev, *BC)  # c has more photos than b, but b is already right
        assert (answer["camera"], answer["diferenca"]) == (THIRD, -3600)
        assert answer["texto"].startswith("O relógio da NIKON Z5 está 1 h adiantado.")
        assert rev.camera_clock() == {BIG: 0, SMALL: 180, THIRD: -3600}


def test_a_second_pair_apart_from_the_first_is_refused(tmp_path):
    spec = [("a", BIG, ["10:00", "10:10", "10:20"]), ("b", SMALL, ["09:57"])]
    with cameras(tmp_path, *spec, ("c", THIRD, ["11:00"]), ("d", FOURTH, ["11:05"])) as rev:
        mark(rev, *AB)
        before = rev.get_state()
        with pytest.raises(ValueError, match="já acertada"):
            mark(rev, "c1", "d1")
        assert rev.get_state() == before
        assert rev.camera_clock() == {BIG: 0, SMALL: 180}
        mark(rev, "a1", "c1")
        mark(rev, "c1", "d1")  # now c is linked, so d joins the others
        assert rev.camera_clock() == {BIG: 0, SMALL: 180, THIRD: -3600, FOURTH: -3900}


def order_inside(rev):
    mark_groups = rev.get_state()["groups"]
    for _ in mark_groups[1:]:
        first, second = rev.get_state()["groups"][:2]
        rev.merge_groups(first["id"], second["id"])
    return groups_of(rev)


def test_undo_gives_back_the_order_inside_a_group_after_reopening(tmp_path):
    with shoot(tmp_path, name="r") as rev:
        before, session_id = order_inside(rev), rev.session_id
        mark(rev)
        assert groups_of(rev) != before
    with session.load_session(tmp_path / "db_r" / "s.sqlite", session_id) as rev:
        assert rev.camera_clock() == {BIG: 0, SMALL: 180}
        rev.undo()
        assert groups_of(rev) == before
        assert rev.camera_clock() == {}


def test_the_turn_of_midnight(tmp_path):
    with shoot(
        tmp_path, small=("01 23:56", "01 23:59"), big=("02 00:01", "02 00:03", "02 00:10")
    ) as rev:
        assert mark(rev)["diferenca"] == 300
        assert groups_of(rev) == [["b1"], ["a1"], ["a2"], ["b2"], ["a3"]]


def said(rev, apply):
    return mark(rev, apply=apply)["texto"].split("atrasado. ", 1)[1]


def test_text_when_groups_change_place(tmp_path):
    with shoot(tmp_path) as rev:
        assert said(rev, False) == "3 grupos mudam de lugar."
        assert said(rev, True) == "A ordem foi acertada. Use Desfazer para voltar."


def test_text_when_only_the_order_inside_the_groups_changes(tmp_path):
    with shoot(tmp_path) as rev:
        order_inside(rev)
        assert said(rev, False) == (
            "Os grupos ficam no lugar; muda a ordem das fotos dentro deles."
        )
        assert said(rev, True) == (
            "A ordem das fotos dentro dos grupos foi acertada. Use Desfazer para voltar."
        )


def test_text_when_the_order_she_sees_stays_the_same(tmp_path):
    """One group per camera: groups are not mixed, so nothing on the screen moves."""
    with shoot(tmp_path) as rev:
        first, second = rev.get_state()["groups"][:2]  # b1, b2
        rev.merge_groups(first["id"], second["id"])
        for _ in range(2):  # a1, a2, a3
            _, one, other = rev.get_state()["groups"][:3]
            rev.merge_groups(one["id"], other["id"])
        before = groups_of(rev)
        assert before == [["b1", "b2"], ["a1", "a2", "a3"]]
        assert said(rev, False) == (
            "A ordem das fotos não muda na tela. Só a diferença entre os relógios fica guardada."
        )
        assert said(rev, True) == (
            "A ordem das fotos não mudou na tela. A diferença entre os relógios foi guardada. "
            "Use Desfazer para voltar."
        )
        assert groups_of(rev) == before
        assert said(rev, True) == "A ordem das fotos não muda. Nada mudou."
