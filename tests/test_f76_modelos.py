"""F76: her own models (save only what she changed, update) and no model in the learning."""

import numpy as np
import pytest
from PIL import Image
from test_library import call, folder, ids, new_session, open_one, server  # noqa: F401

from fotolote import learning, learnstore, presets, session, tone


@pytest.fixture(autouse=True)
def _close_sessions(monkeypatch):
    opened = []
    real = session.create_session

    def create(*args, **kwargs):
        opened.append(real(*args, **kwargs))
        return opened[-1]

    monkeypatch.setattr(session, "create_session", create)
    yield
    for rev in opened:
        rev.close()


def open_photos(tmp_path, count=6):
    return open_one(tmp_path, folder(tmp_path, count=count))


def photos(rev):
    return {p["id"]: p for p in rev.get_state()["photos"]}


def controls_of(rev, pid):
    return photos(rev)[pid]["controls"]


def tap(rev, pid, key="t", **changes):
    """One autosaved gesture of hers, the way the screen sends it."""
    photo = photos(rev)[pid]
    rev.autosave_controls(
        pid,
        {**photo["controls"], **changes},
        key=key + pid[-8:],
        expected_revision=photo["recipe_revision_id"],
    )


def examples(rev):
    found = learnstore.load_records(rev._conn, learning.engine_id(), rev.session_id)
    return {r.source: r for r in found}


def revise(rev, pid, author, **changes):
    controls = {**controls_of(rev, pid), **changes}
    with rev._conn:
        number = rev._insert_revision(pid, controls, author)
        rev._conn.execute("UPDATE sources SET current_revision_id = ? WHERE id = ?", (number, pid))


def model_on_all(rev, reference, preset_id):
    reach = rev.preview_all_apply(
        {"exposure_ev": 0.8}, mode="copiar", reference_source_id=reference, preset_id=preset_id
    )
    rev.apply_all_controls(reach["plano"])


# --- factory models ----------------------------------------------------------------------------


@pytest.mark.parametrize("model", presets.BUILTIN, ids=lambda m: m["id"])
@pytest.mark.parametrize("highlights", [-0.6, 0.0, 0.4])
def test_no_factory_model_lowers_the_highlights(model, highlights):
    base = {**tone.neutral(), "highlights": highlights}
    assert presets.resolve(base, model, 1.0, 3200)["highlights"] >= highlights


def test_the_factory_models_that_changed_have_a_newer_revision():
    assert {m["id"]: m["revisao"] for m in presets.BUILTIN} == {
        "palco": 2,
        "quadra": 1,
        "contraluz": 2,
    }


# --- learning ----------------------------------------------------------------------------------


def test_a_model_on_all_and_then_a_tap_is_never_an_example(tmp_path):
    rev = open_photos(tmp_path)
    first, touched = ids(rev)[:2]
    model = rev.save_preset("Meu", "", {"exposure_ev": 0.8, "shadows": 0.5})
    model_on_all(rev, first, model["id"])
    tap(rev, touched, highlights=-0.1)
    assert examples(rev) == {}


def test_a_model_on_all_stays_out_after_another_change_over_a_selection(tmp_path):
    rev = open_photos(tmp_path)
    first = ids(rev)[0]
    model = rev.save_preset("Meu", "", {"shadows": 0.5})
    model_on_all(rev, first, model["id"])
    plan = rev.preview_selection_apply(ids(rev), {"exposure_ev": 0.2}, mode="somar")
    rev.apply_selection_controls(
        ids(rev), {"exposure_ev": 0.2}, mode="somar", plan_token=plan["plano"]
    )
    assert examples(rev) == {}


def test_a_copy_without_a_later_change_is_still_an_example(tmp_path):
    rev = open_photos(tmp_path)
    chosen = ids(rev)[:3]
    plan = rev.preview_selection_apply(chosen, {"exposure_ev": 0.3}, mode="somar")
    rev.apply_selection_controls(
        chosen, {"exposure_ev": 0.3}, mode="somar", plan_token=plan["plano"]
    )
    assert {pid: r.origin for pid, r in examples(rev).items()} == dict.fromkeys(chosen, "copia")


def test_a_crop_after_a_copy_keeps_the_example(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    revise(rev, pid, "selecao", exposure_ev=0.3)
    rev.set_geometry(pid, rotate_deg=1.0)
    assert examples(rev)[pid].origin == "copia"


def test_a_redone_automatic_clears_what_igualar_did(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    revise(rev, pid, "igualar", exposure_ev=0.3)
    revise(rev, pid, "automática", exposure_ev=0.0)
    revise(rev, pid, "individual", exposure_ev=0.2)
    assert examples(rev)[pid].origin == "individual"


@pytest.mark.parametrize("after", [None, "individual", "individual-auto", "geometria"])
def test_what_igualar_did_is_never_learned_as_hers(tmp_path, after):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    revise(rev, pid, "igualar", exposure_ev=0.3)
    if after == "geometria":
        revise(rev, pid, after)
    elif after:
        revise(rev, pid, after, shadows=0.2)
    assert pid not in examples(rev)


def select_copy(rev, reference, targets):
    rev.apply_selection_controls(targets, None, reference_source_id=reference)


def current_author(rev, pid):
    return rev.get_revision_history(pid)[-1]["author"]


def test_apply_to_all_without_a_model_then_her_taps_keeps_every_example(tmp_path):
    rev = open_photos(tmp_path, 40)
    everything = ids(rev)
    tap(rev, everything[0], temperature=0.2)
    plan = rev.preview_all_apply(
        {"temperature": 0.2}, mode="copiar", reference_source_id=everything[0]
    )
    rev.apply_all_controls(plan["plano"])
    for pid in everything[1:6]:
        tap(rev, pid, shadows=0.6)
    assert len(examples(rev)) == 40
    assert current_author(rev, everything[10]) == "selecao"


def test_a_model_on_all_is_written_as_a_model(tmp_path):
    rev = open_photos(tmp_path, 3)
    model = rev.save_preset("Meu", "", {"shadows": 0.5})
    model_on_all(rev, ids(rev)[0], model["id"])
    assert {current_author(rev, pid) for pid in ids(rev)} == {"modelo"}


@pytest.mark.parametrize("source", ["mark", "tapped", "igualar"])
def test_a_copy_from_a_reference_with_a_model_or_igualar_teaches_nothing(tmp_path, source):
    rev = open_photos(tmp_path, 3)
    reference, other = ids(rev)[:2]
    if source == "igualar":
        revise(rev, reference, "igualar", exposure_ev=0.3)
    else:
        model = rev.save_preset("Meu", "", {"shadows": 0.5})
        rev.apply_preset_to_photo(model["id"], reference)
    if source == "tapped":
        tap(rev, reference, temperature=0.2)  # the mark goes, the model stays in the values
    select_copy(rev, reference, [other])
    assert current_author(rev, other) == "modelo"
    assert other not in examples(rev)


def test_an_undone_model_on_all_does_not_count(tmp_path):
    rev = open_photos(tmp_path, 3)
    first, other = ids(rev)[:2]
    model = rev.save_preset("Meu", "", {"shadows": 0.5})
    model_on_all(rev, first, model["id"])
    rev.undo()
    tap(rev, other, temperature=0.2)
    assert examples(rev)[other].origin == "individual"
    select_copy(rev, other, [first])
    assert current_author(rev, first) == "selecao"


@pytest.mark.parametrize("author", ["modelo", "igualar"])
def test_an_undone_single_step_of_the_program_does_not_count(tmp_path, author):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    if author == "modelo":
        rev.apply_preset_to_photo("quadra", pid)
    else:
        with rev._conn:  # the revision and its undo, as the selection writes them
            rev._push_undo("selection_controls", rev._capture_snapshot())
        revise(rev, pid, "igualar", exposure_ev=0.3)
    rev.undo()
    tap(rev, pid, temperature=0.2)
    assert examples(rev)[pid].origin == "individual"
    assert set(saved(rev, pid)["controles"]) == {"temperature"}


# --- saving only what she changed --------------------------------------------------------------


def saved(rev, pid, name="Meu"):
    return rev.save_preset(name, "", controls_of(rev, pid), source_id=pid)


def test_saving_one_change_keeps_only_it_and_leaves_the_exposure_of_others(tmp_path):
    rev = open_photos(tmp_path, 3)
    first, other = ids(rev)[:2]
    before = controls_of(rev, other)
    tap(rev, first, temperature=0.2)
    model = saved(rev, first)
    assert model["controles"] == {"temperature": {"op": "definir", "valor": 0.2}}
    rev.apply_preset_to_photo(model["id"], other)
    after = controls_of(rev, other)
    assert after == {**before, "temperature": 0.2}


def test_exposure_is_saved_as_a_difference_and_black_and_white_only_when_on(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    auto = controls_of(rev, pid)["exposure_ev"]
    tap(rev, pid, exposure_ev=round(auto + 0.4, 4), bw=True)
    rev.set_geometry(pid, rotate_deg=1.0)
    assert saved(rev, pid)["controles"] == {
        "exposure_ev": {"op": "somar", "valor": pytest.approx(0.4)},
        "bw": {"op": "definir", "valor": True},
        "denoise": {"op": "adaptar", "valor": 0.0},
        "sharpen": {"op": "adaptar", "valor": 0.0},
    }


def test_nothing_changed_is_refused(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    rev.set_geometry(pid, rotate_deg=1.0)
    with pytest.raises(presets.PresetError, match="ainda não mudou nada"):
        saved(rev, pid)
    assert len(rev.list_presets()["modelos"]) == len(presets.BUILTIN)


def test_a_restored_photo_is_compared_with_the_automatic_measured_again(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    with rev._conn:  # what a restore leaves: her copy of the values, no automatic revision
        rev._conn.execute("UPDATE recipe_revisions SET author = 'restaurada'")
    tap(rev, pid, temperature=0.2)
    assert set(saved(rev, pid)["controles"]) == {"temperature"}
    with rev._conn:
        rev._conn.execute("DELETE FROM learning_bases")
    with pytest.raises(presets.PresetError, match="ajuste automático"):
        saved(rev, pid, "Outro")


@pytest.mark.parametrize("source_id", ["nada", 7])
def test_saving_from_an_unknown_photo_is_refused(tmp_path, source_id):
    rev = open_photos(tmp_path, 3)
    with pytest.raises(presets.PresetError, match="foto válida"):
        rev.save_preset("Meu", "", {"shadows": 0.2}, source_id=source_id)


def iso_photos(tmp_path, iso, count=2):
    source = tmp_path / f"iso{iso}"
    source.mkdir()
    for i in range(count):
        exif = Image.Exif()
        exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
        exif.get_ifd(34665).update({34855: iso, 36867: f"2026:07:01 10:0{i}:00", 40961: 1})
        pixels = np.full((96, 144, 3), (110 + i, 110, 105), np.uint8)
        Image.fromarray(pixels).save(source / f"f{i}.jpg", quality=94, exif=exif.tobytes())
    return open_one(tmp_path, source)


def test_noise_and_sharpening_redone_by_the_program_are_not_hers(tmp_path):
    rev = iso_photos(tmp_path, 1600)
    pid = ids(rev)[0]
    before = controls_of(rev, pid)
    photo = photos(rev)[pid]
    sliders = ("exposure_ev", "highlights", "shadows", "whites", "blacks", "temperature", "bw")
    rev.autosave_controls(  # like the screen: no noise nor sharpening, the program redoes them
        pid,
        {**{k: before[k] for k in sliders}, "exposure_ev": round(before["exposure_ev"] + 2, 4)},
        key="s",
        expected_revision=photo["recipe_revision_id"],
    )
    assert controls_of(rev, pid)["denoise"] != before["denoise"]
    assert saved(rev, pid)["controles"] == {
        "exposure_ev": {"op": "somar", "valor": pytest.approx(2.0, abs=1e-4)},
        "denoise": {"op": "adaptar", "valor": 0.0},
        "sharpen": {"op": "adaptar", "valor": 0.0},
    }


def test_noise_she_moved_is_kept(tmp_path):
    rev = iso_photos(tmp_path, 1600)
    pid = ids(rev)[0]
    rev.apply_individual_controls(pid, {**controls_of(rev, pid), "denoise": 0.1})
    assert saved(rev, pid)["controles"]["denoise"] == {"op": "definir", "valor": 0.1}


def test_what_the_screen_only_rounded_is_not_a_change(tmp_path):
    automatic = {**tone.neutral(), "exposure_ev": 0.559, "shadows": 0.1234}
    shown = {"exposure_ev": 0.55, "shadows": 0.12, "temperature": 0.0, "bw": False}
    with pytest.raises(presets.PresetError, match="ainda não mudou nada"):
        presets.from_changes("M", "", automatic, shown)
    moved = presets.from_changes("M", "", automatic, {**shown, "shadows": 0.14})
    assert set(moved["controles"]) == {"shadows"}


def test_updating_a_copy_of_a_factory_model_keeps_what_adapts(tmp_path):
    rev = iso_photos(tmp_path, 1600)
    pid = ids(rev)[0]
    copy = rev.duplicate_preset("palco", "Meu palco")
    rev.apply_preset_to_photo(copy["id"], pid)
    tap(rev, pid, temperature=0.2)
    new = rev.update_preset(copy["id"], controles=controls_of(rev, pid), source_id=pid)
    assert new["controles"]["denoise"] == {"op": "adaptar", "valor": 0.0}
    assert new["controles"]["temperature"] == {"op": "definir", "valor": 0.2}


def test_after_igualar_only_what_she_changed_on_its_result_is_saved(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    revise(rev, pid, "igualar", exposure_ev=0.6, temperature=0.15)
    tap(rev, pid, shadows=0.6)
    assert set(saved(rev, pid)["controles"]) == {"shadows"}


def test_an_automatic_revision_she_undid_is_not_the_comparison(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    revise(rev, pid, "automática", shadows=0.6)
    with rev._conn:
        number = rev.get_revision_history(pid)[-1]["id"]
        learnstore.record_applied(rev._conn, number, pid, rev.session_id, {}, None, "desfeito")
    revise(rev, pid, "individual", shadows=0.8)
    first = rev.get_revision_history(pid)[0]["controls"]
    assert saved(rev, pid)["controles"] == {"shadows": {"op": "definir", "valor": 0.8}}
    assert first["shadows"] != 0.8 and first["shadows"] != 0.6
    revise(rev, pid, "individual", shadows=0.6)  # what only the undone one had
    assert set(saved(rev, pid, "Outro")["controles"]) == {"shadows"}


def test_a_later_automatic_than_the_current_revision_is_not_the_comparison(tmp_path):
    rev = open_photos(tmp_path, 3)
    pid = ids(rev)[0]
    tap(rev, pid, shadows=0.6)
    current = rev.get_revision_history(pid)[-1]["id"]
    revise(rev, pid, "automática", shadows=0.6)
    with rev._conn:
        rev._conn.execute("UPDATE sources SET current_revision_id = ? WHERE id = ?", (current, pid))
    assert set(saved(rev, pid)["controles"]) == {"shadows"}


def test_the_exposure_difference_stays_within_the_range():
    model = presets.from_changes(
        "M", "", {**tone.neutral(), "exposure_ev": -2.0}, {"exposure_ev": 2.0}
    )
    assert model["controles"]["exposure_ev"]["valor"] == presets.ADD_RANGE["exposure_ev"][1]


def test_detail_and_black_and_white_the_automatic_already_had_are_not_saved():
    detail = {"luma": {"amount": 0.5}}
    automatic = tone.normalize_controls({**tone.neutral(), "bw": True, "detail": detail})
    model = presets.from_changes("M", "", automatic, {**automatic, "shadows": 0.4})
    assert set(model["controles"]) == {"shadows"}


# --- updating ----------------------------------------------------------------------------------


def test_update_raises_the_revision_and_leaves_the_photos_alone(tmp_path):
    rev = open_photos(tmp_path, 3)
    first, other = ids(rev)[:2]
    model = rev.save_preset("Meu", "Quadra", {"shadows": 0.5})
    rev.apply_preset_to_photo(model["id"], other)
    before = photos(rev)
    renamed = rev.update_preset(model["id"], nome="Novo")
    assert (renamed["nome"], renamed["cena"], renamed["revisao"]) == ("Novo", "Quadra", 2)
    assert renamed["controles"] == model["controles"]
    tap(rev, first, temperature=0.2)
    changed = rev.update_preset(
        model["id"], cena="", controles=controls_of(rev, first), source_id=first
    )
    assert (changed["nome"], changed["cena"], changed["revisao"]) == ("Novo", "", 3)
    # the model was saved whole, so it adapted noise and sharpening, and still does
    assert set(changed["controles"]) == {"temperature", "denoise", "sharpen"}
    assert photos(rev)[other] == before[other]


def test_update_may_keep_or_recase_its_own_name(tmp_path):
    rev = open_photos(tmp_path, 3)
    model = rev.save_preset("Meu", "", {"shadows": 0.5})
    assert rev.update_preset(model["id"], nome="MEU")["nome"] == "MEU"


@pytest.mark.parametrize(
    ("target", "changes", "message"),
    [
        ("mine", {"nome": "OUTRO"}, "Já existe"),
        ("mine", {"nome": "palco"}, "Já existe"),
        ("mine", {"nome": " "}, "não pode ficar vazio"),
        ("mine", {"cena": 3}, "precisa ser um texto"),
        ("mine", {"controles": {"shadows": "alto"}, "source_id": "first"}, "inválido"),
        ("mine", {"controles": {"shadows": 0.2}}, "foto válida"),
        ("mine", {}, "Nada para mudar"),
        ("palco", {"nome": "Meu palco"}, "fábrica"),
    ],
)
def test_update_refusals_change_nothing(tmp_path, target, changes, message):
    rev = open_photos(tmp_path, 3)
    mine = rev.save_preset("Meu", "", {"shadows": 0.5})
    rev.save_preset("Outro", "", {"shadows": 0.1})
    before = rev.list_presets()["modelos"]
    if changes.get("source_id") == "first":
        changes = {**changes, "source_id": ids(rev)[0]}
    with pytest.raises(presets.PresetError, match=message):
        rev.update_preset(mine["id"] if target == "mine" else target, **changes)
    assert rev.list_presets()["modelos"] == before


def test_updating_a_deleted_model_is_refused(tmp_path):
    rev = open_photos(tmp_path, 3)
    model = rev.save_preset("Meu", "", {"shadows": 0.5})
    rev.remove_preset(model["id"])
    with pytest.raises(presets.PresetNotFound):
        rev.update_preset(model["id"], nome="Outro")


# --- routes ------------------------------------------------------------------------------------


def test_routes_save_only_changes_and_update(tmp_path, server):  # noqa: F811
    srv = server()
    state = new_session(srv, folder(tmp_path, count=3))
    base = f"/api/sessions/{state['session_id']}/presets"
    photo = state["photos"][0]
    moved = {**photo["controls"], "temperature": 0.2}
    rev = srv.get_session(state["session_id"])
    rev.apply_individual_controls(photo["id"], moved)
    body = {"nome": "Meu", "controles": moved, "source_id": photo["id"]}
    code, made = call(srv, base, "POST", body)
    assert code == 200 and set(made["modelo"]["controles"]) == {"temperature"}
    url = f"{base}/{made['modelo']['id']}/update"
    code, out = call(srv, url, "POST", {"nome": "Novo"})
    assert code == 200 and (out["modelo"]["nome"], out["modelo"]["revisao"]) == ("Novo", 2)
    assert "Novo" in [m["nome"] for m in out["modelos"]]
    code, out = call(srv, f"{base}/palco/update", "POST", {"nome": "X"})
    assert code == 400 and "fábrica" in out["erro"]
    code, out = call(srv, f"{base}/m_nada/update", "POST", {"nome": "X"})
    assert code == 404


def test_a_failed_write_of_an_update_is_told_as_not_saved():
    from fotolote import web

    assert web.SAVE_ROUTE.fullmatch("/api/sessions/s/presets/m_1/update")
