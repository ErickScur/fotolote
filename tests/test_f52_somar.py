"""F52: somar a mesma mudança às fotos marcadas, cada uma mantendo o próprio ajuste."""

import sqlite3

import pytest
from PIL import Image
from test_web import assert_plain_error, call, l05, l05_state, make_server  # noqa: F401

from fotolote import session, tone

LIMIT_KEYS = (
    "Somar só vale para Exposição, Realces, Sombras, Brancos, Pretos, Temperatura, "
    "Contraste, Matiz e Vibração."
)
EMPTY = "Escolha o que somar antes de continuar."
ZERO = "Nada para somar: a mudança está em zero."
RANGE = "A mudança pedida passa da faixa do controle."
NO_PLAN = "Confira o alcance antes de somar."
OLD_PLAN = "Esse alcance não vale mais. Confira de novo antes de somar."


class NoFaces:
    def detect(self, *args, **kwargs):
        return []


def folder(tmp_path, count):
    source = tmp_path / "ensaio"
    source.mkdir()
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({34855: 400, 40961: 1})
    for i in range(count):
        exif.get_ifd(34665)[36867] = f"2026:08:01 {10 + i // 3600}:{i // 60 % 60:02d}:{i % 60:02d}"
        image = Image.new("RGB", (48, 32), (60 + i % 120, 110, 100))
        image.save(source / f"A_{i:04d}.jpg", "JPEG", exif=exif.tobytes())
    return source


@pytest.fixture
def make_review(tmp_path):
    opened = []

    def make(count):
        rev = session.create_session(
            tmp_path / "db" / "s.sqlite", folder(tmp_path, count), detector=NoFaces(), sample_seed=7
        )
        opened.append(rev)
        return rev

    yield make
    for rev in opened:
        rev.close()


def ids_of(rev):
    return [p["id"] for p in rev.get_state()["photos"]]


def recipes(rev):
    return {p["id"]: p["controls"] for p in rev.get_state()["photos"] if p["readable"]}


def put(rev, source_id, **changes):
    """Store a recipe directly: the starting point of a test, without an undo step."""
    with rev._lock, rev._conn:
        number = rev._insert_revision(
            source_id, tone.normalize_controls({**tone.neutral(), **changes}), "teste"
        )
        rev._conn.execute(
            "UPDATE sources SET current_revision_id = ? WHERE id = ?", (number, source_id)
        )


def undo_count(rev):
    return rev._conn.execute("SELECT COUNT(*) FROM undo_entries").fetchone()[0]


def preview(rev, ids, controls, **kwargs):
    return rev.preview_selection_apply(ids, controls, mode="somar", **kwargs)


def apply(rev, ids, controls, plan, **kwargs):
    return rev.apply_selection_controls(ids, controls, mode="somar", plan_token=plan, **kwargs)


def add(rev, ids, controls):
    return apply(rev, ids, controls, preview(rev, ids, controls)["plano"])


def test_200_different_photos_keep_their_differences_and_one_undo_returns_all(make_review):
    rev = make_review(200)
    ids = ids_of(rev)
    for i, pid in enumerate(ids):
        put(rev, pid, exposure_ev=(i - 100) / 100, shadows=(i % 50) / 100, temperature=0.1)
    before, undos = recipes(rev), undo_count(rev)
    wanted = {"exposure_ev": 0.3, "shadows": -0.2, "whites": 0}
    reach = preview(rev, ids, wanted)
    assert (reach["modo"], reach["selecionadas"], reach["vao_mudar"]) == ("somar", 200, 200)
    assert reach["no_limite"] == 0 and reach["texto"] == "200 fotos vão mudar."
    assert recipes(rev) == before and undo_count(rev) == undos
    done = apply(rev, ids, wanted, reach["plano"])
    assert done["alteradas"] == 200 and done["texto"] == "200 fotos ajustadas."
    after = recipes(rev)
    for pid in ids:
        assert after[pid]["exposure_ev"] == pytest.approx(before[pid]["exposure_ev"] + 0.3)
        assert after[pid]["shadows"] == pytest.approx(before[pid]["shadows"] - 0.2)
        for key in ("highlights", "whites", "blacks", "temperature", "wb", "bw"):
            assert after[pid][key] == before[pid][key]
    assert undo_count(rev) == undos + 1
    rev.undo()
    assert recipes(rev) == before


def test_adding_twice_adds_twice_and_noise_follows_the_exposure(make_review):
    rev = make_review(2)
    ids = ids_of(rev)
    for pid in ids:
        put(rev, pid)
    add(rev, ids, {"exposure_ev": 0.5})
    add(rev, ids, {"exposure_ev": 0.5})
    denoise, sharpen = tone.noise(400, 1.0)
    for got in recipes(rev).values():
        assert got["exposure_ev"] == 1.0
        assert (got["denoise"], got["sharpen"]) == (tone.r4(denoise), tone.r4(sharpen))


@pytest.mark.parametrize("flag", [False, True])
def test_only_this_photo_is_included_and_keeps_its_mark(make_review, flag):
    rev = make_review(2)
    own, plain = ids_of(rev)
    rev.apply_individual_controls(own, {"exposure_ev": -0.3})
    reach = preview(rev, [own, plain], {"exposure_ev": 0.2}, include_exceptions=flag)
    assert reach["vao_mudar"] == 2 and reach["excecoes_preservadas"] == 0
    assert reach["excecao_ids"] == []
    apply(rev, [own, plain], {"exposure_ev": 0.2}, reach["plano"], include_exceptions=not flag)
    marks = {p["id"]: p["is_exception"] for p in rev.get_state()["photos"]}
    assert marks == {own: True, plain: False}
    assert recipes(rev)[own]["exposure_ev"] == pytest.approx(-0.1)


def test_crop_black_and_white_and_manual_detail_stay(make_review):
    rev = make_review(1)
    ids = ids_of(rev)
    crop = {"crop": [0.1, 0.1, 0.6, 0.6]}
    put(rev, ids[0], bw=True, geometry=crop, detail={"luma": {"amount": 0.4}})
    before = recipes(rev)[ids[0]]
    assert before["bw"] and before["geometry"] and before["detail"]
    add(rev, ids, {"blacks": 0.1})
    after = recipes(rev)[ids[0]]
    assert after["blacks"] == 0.1
    for key in ("bw", "geometry", "detail", "wb"):
        assert after[key] == before[key]


@pytest.mark.parametrize(
    ("key", "limit"),
    [
        ("exposure_ev", tone.MANUAL_EV_LIMIT),
        ("highlights", 1.0),
        ("shadows", 1.0),
        ("whites", 1.0),
        ("blacks", 1.0),
        ("temperature", 1.0),
    ],
)
@pytest.mark.parametrize("sign", [1, -1])
def test_photos_stopping_at_the_end_of_the_range_are_counted(make_review, key, limit, sign):
    rev = make_review(3)
    over, exact, inside = ids = ids_of(rev)
    put(rev, over, **{key: sign * (limit - 0.05)})
    put(rev, exact, **{key: sign * (limit - 0.1)})
    put(rev, inside)
    reach = preview(rev, ids, {key: sign * 0.1})
    assert reach["no_limite"] == 1
    assert reach["texto"] == "3 fotos vão mudar. 1 foto chegou ao limite do controle."
    done = apply(rev, ids, {key: sign * 0.1}, reach["plano"])
    assert done["no_limite"] == 1
    assert done["texto"] == "3 fotos ajustadas. 1 foto chegou ao limite do controle."
    got = recipes(rev)
    assert got[over][key] == got[exact][key] == sign * limit


def test_a_photo_already_at_the_end_does_not_change(make_review):
    rev = make_review(3)
    ids = ids_of(rev)
    for pid in ids[:2]:
        put(rev, pid, shadows=1.0)
    put(rev, ids[2])
    before = recipes(rev)
    reach = preview(rev, ids, {"shadows": 0.1})
    assert (reach["vao_mudar"], reach["sem_mudanca"], reach["no_limite"]) == (1, 2, 2)
    assert reach["texto"] == "1 foto vai mudar. 2 fotos chegaram ao limite do controle."
    apply(rev, ids, {"shadows": 0.1}, reach["plano"])
    assert all(recipes(rev)[pid] == before[pid] for pid in ids[:2])


@pytest.mark.parametrize(
    ("controls", "text"),
    [
        (None, EMPTY),
        ({}, EMPTY),
        ([0.1], EMPTY),
        ({"bw": True}, LIMIT_KEYS),
        ({"exposure_ev": 0.1, "denoise": 0.1}, LIMIT_KEYS),
        ({"geometry": None}, LIMIT_KEYS),
        ({"exposure_ev": float("nan")}, session.BAD_CONTROLS_TEXT),
        ({"shadows": float("inf")}, session.BAD_CONTROLS_TEXT),
        ({"shadows": "0.1"}, session.BAD_CONTROLS_TEXT),
        ({"shadows": True}, session.BAD_CONTROLS_TEXT),
        ({"shadows": None}, session.BAD_CONTROLS_TEXT),
        ({"exposure_ev": 0, "shadows": 0.0}, ZERO),
        ({"exposure_ev": 0.00001}, ZERO),
        ({"exposure_ev": tone.MANUAL_EV_LIMIT + 0.1}, RANGE),
        ({"temperature": -1.1}, RANGE),
        ({"temperature": 10**400}, RANGE),
    ],
)
def test_bad_differences_are_refused(make_review, controls, text):
    rev = make_review(1)
    with pytest.raises(session.ReviewRefused) as refused:
        preview(rev, ids_of(rev), controls)
    assert str(refused.value) == text


def test_apply_needs_the_plan_of_this_very_request_only_once(make_review, monkeypatch):
    rev = make_review(2)
    ids = ids_of(rev)
    wanted = {"exposure_ev": 0.2}
    clock = [100.0]
    monkeypatch.setattr(session, "_plan_clock", lambda: clock[0])

    def refused(controls, plan, text, chosen=ids):
        before, undos = recipes(rev), undo_count(rev)
        with pytest.raises(session.ReviewRefused) as got:
            apply(rev, chosen, controls, plan)
        assert str(got.value) == text
        assert recipes(rev) == before and undo_count(rev) == undos

    refused(wanted, None, NO_PLAN)
    refused(wanted, "inventado", OLD_PLAN)
    refused({"exposure_ev": 0.4}, preview(rev, ids, wanted)["plano"], OLD_PLAN)
    refused(wanted, preview(rev, ids, wanted)["plano"], OLD_PLAN, ids[:1])
    old = preview(rev, ids, wanted)["plano"]
    clock[0] += session.PLAN_TTL + 1
    refused(wanted, old, OLD_PLAN)
    copy = rev.preview_selection_apply(ids, wanted, reference_source_id=ids[0])["plano"]
    refused(wanted, copy, OLD_PLAN)
    plan = preview(rev, ids, wanted)["plano"]
    apply(rev, ids, wanted, plan)
    refused(wanted, plan, OLD_PLAN)


def test_a_photo_changed_in_between_stays_and_is_counted(make_review):
    rev = make_review(2)
    moved, other = ids = ids_of(rev)
    plan = preview(rev, ids, {"whites": 0.2})["plano"]
    put(rev, moved, whites=-0.4)
    done = apply(rev, ids, {"whites": 0.2}, plan)
    assert (done["alteradas"], done["mudaram_no_meio"]) == (1, 1)
    assert recipes(rev)[moved]["whites"] == -0.4
    assert recipes(rev)[other]["whites"] == pytest.approx(0.2)


def test_a_failed_write_keeps_the_plan_for_trying_again(make_review, monkeypatch):
    rev = make_review(1)
    ids = ids_of(rev)
    plan = preview(rev, ids, {"blacks": 0.1})["plano"]
    before = recipes(rev)

    def full(*args):
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(rev, "_push_undo", full)
        with pytest.raises(sqlite3.OperationalError):
            apply(rev, ids, {"blacks": 0.1}, plan)
    assert recipes(rev) == before
    assert apply(rev, ids, {"blacks": 0.1}, plan)["alteradas"] == 1


def test_the_reference_is_ignored_and_an_unreadable_photo_stays_out(l05):  # noqa: F811
    server, sid, ids, _ = l05
    base = f"/api/sessions/{sid}/selection"
    payload = {
        "source_ids": [ids["A_01.jpg"], ids["B_01.jpg"], ids["QUEBRADA.jpg"]],
        "controls": {"exposure_ev": 0.25},
        "modo": "somar",
        "reference_source_id": "nao_existe",
    }
    before = l05_state(server, sid)["photos"]
    code, reach = call(server, f"{base}/preview-apply", "POST", payload)
    assert code == 200 and "state" not in reach, reach
    assert (reach["vao_mudar"], reach["ignoradas"], reach["no_limite"]) == (2, 1, 0)
    assert reach["texto"] == "2 fotos vão mudar. 1 foto não pôde ser lida e ficou de fora."
    code, body = call(server, f"{base}/apply", "POST", payload)
    assert_plain_error(code, body)
    assert body["erro"] == NO_PLAN and l05_state(server, sid)["photos"] == before
    code, done = call(server, f"{base}/apply", "POST", {**payload, "plano": reach["plano"]})
    assert code == 200 and done["alteradas"] == 2 and "plano" not in done and done["state"]


def test_the_group_all_and_model_routes_refuse_the_new_mode(l05):  # noqa: F811
    server, sid, ids, _ = l05
    state = l05_state(server, sid)
    group = state["groups"][0]["id"]
    body = {
        "controls": {"exposure_ev": 0.2},
        "modo": "somar",
        "reference_source_id": ids["A_00.jpg"],
    }
    routes = [
        (f"/api/sessions/{sid}/groups/{group}/preview-apply", body),
        (f"/api/sessions/{sid}/groups/{group}/apply", body),
        (f"/api/sessions/{sid}/all/preview-apply", body),
        (f"/api/sessions/{sid}/all/preview-apply", {**body, "preset_id": "natural"}),
    ]
    for path, payload in routes:  # the group route words its refusal its own way
        code, got = call(server, path, "POST", payload)
        assert_plain_error(code, got)
        if "/groups/" not in path:
            assert got["erro"] == "Modo de aplicação inválido.", path
    assert l05_state(server, sid)["photos"] == state["photos"]
