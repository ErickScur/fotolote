"""F26: no approval step. Recording takes every readable photo not left out of it.

Synthetic pictures only. The old approval routes still exist in the server, so the tests build
"old" sessions with them and check that the marks they leave are ignored.
"""

import json
import subprocess
import sys
from pathlib import Path

from test_export import (
    CountingRender,
    NoFaces,
    _close_sessions,  # noqa: F401  (autouse: closes what build opens)
    build,
    listing,
)

from fotolote import export, session

ROOT = Path(__file__).resolve().parent.parent
CROP = {"geometry": {"rotate_deg": 2.0, "crop": [0.1, 0.1, 0.9, 0.9]}}


def ids_of(rev):
    return {p["rel_path"]: p["id"] for p in rev.get_state()["photos"]}


def planned(rev):
    return sorted(i["rel_path"] for i in export.build_plan(rev)["items"])


# ------------------------------------------------------------------ recording without approval


def test_plan_takes_every_readable_photo_without_any_approval(tmp_path):
    rev, source, dest = build(tmp_path, approve=False)
    (source / "quebrada.jpg").write_bytes(b"nao e jpeg")
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "outra.sqlite", source, detector=NoFaces())
    plan = export.build_plan(rev)
    assert planned(rev) == ["a.jpg", "b.jpg", "c.jpg"]
    assert (plan["pending"], plan["failed"]) == (0, 1)
    result = export.run_export(rev, dest)
    assert listing(dest) == ["a.jpg", "b.jpg", "c.jpg"]
    summary = result["summary"]
    assert (summary["exported"], summary["pending"], summary["failed"]) == (3, 0, 1)


def test_old_session_with_approvals_and_marks_records_all_but_the_marked(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg", "d.jpg"), approve=False)
    ids = ids_of(rev)
    rev.set_approval(ids["a.jpg"], "approved")  # what the old screen did
    rev.set_approval(ids["b.jpg"], "review")  # "marked to review" now means "left out"
    state = rev.get_state()
    assert {p["filename"]: p["left_out"] for p in state["photos"]} == {
        "a.jpg": False, "b.jpg": True, "c.jpg": False, "d.jpg": False
    }  # fmt: skip
    assert planned(rev) == ["a.jpg", "c.jpg", "d.jpg"]
    export.run_export(rev, dest)
    assert listing(dest) == ["a.jpg", "c.jpg", "d.jpg"]
    overview = rev.overview("fora")
    assert [i["nome"] for i in overview["itens"]] == ["b.jpg"]
    assert overview["itens"][0]["fora_da_gravacao"] is True
    assert overview["resumo"]["fora_da_gravacao"] == 1 and overview["resumo"]["a_gravar"] == 3


def test_a_photo_edited_after_an_old_approval_is_recorded_with_its_current_recipe(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",), approve=False)
    photo = ids_of(rev)["a.jpg"]
    rev.set_approval(photo, "approved")
    rev.apply_individual_controls(photo, {"exposure_ev": 0.4})  # used to drop the approval
    item = export.build_plan(rev)["items"][0]
    current = rev.get_state()["photos"][0]["recipe_revision_id"]
    assert item["recipe_revision_id"] == current
    export.run_export(rev, dest)
    assert listing(dest) == ["a.jpg"]


# ------------------------------------------------------------------------- leaving a photo out


def test_leaving_out_and_putting_back_is_one_click_and_one_undo_step(tmp_path):
    rev, _source, dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    result = rev.set_left_out(ids["b.jpg"], True)
    assert result["mudou"] is True
    assert planned(rev) == ["a.jpg", "c.jpg"]
    assert rev.set_left_out(ids["b.jpg"], True)["mudou"] is False  # nothing new, no undo step
    rev.undo()
    assert planned(rev) == ["a.jpg", "b.jpg", "c.jpg"]
    rev.set_left_out(ids["b.jpg"], True)
    rev.set_left_out(ids["b.jpg"], False)  # "Voltar a gravar"
    assert planned(rev) == ["a.jpg", "b.jpg", "c.jpg"]
    rev.undo()  # undoes "voltar a gravar": left out again
    assert planned(rev) == ["a.jpg", "c.jpg"]
    export.run_export(rev, dest)
    assert listing(dest) == ["a.jpg", "c.jpg"]


def test_a_photo_left_out_stays_out_after_it_is_edited_or_a_model_is_applied(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.set_left_out(ids["b.jpg"], True)
    rev.apply_individual_controls(ids["b.jpg"], {"exposure_ev": 0.3})
    rev.autosave_controls(ids["b.jpg"], {"exposure_ev": 0.5})
    assert planned(rev) == ["a.jpg", "c.jpg"]
    assert next(p for p in rev.get_state()["photos"] if p["filename"] == "b.jpg")["left_out"]


def test_unreadable_photo_cannot_be_left_out_or_put_back(tmp_path):
    rev, source, _dest = build(tmp_path, names=("a.jpg",), approve=False)
    (source / "quebrada.jpg").write_bytes(b"nao e jpeg")
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "outra.sqlite", source, detector=NoFaces())
    broken = ids_of(rev)["quebrada.jpg"]
    try:
        rev.set_left_out(broken, True)
    except session.ReviewRefused as err:
        assert "não foi lida" in str(err) and str(tmp_path) not in str(err)
    else:
        raise AssertionError("must refuse")
    try:
        rev.set_left_out(ids_of(rev)["a.jpg"], "sim")
    except session.ReviewRefused:
        pass
    else:
        raise AssertionError("must refuse a non-boolean")


# --------------------------------------------------------------- resume and "nothing changed"


def test_second_run_without_changes_writes_nothing_and_a_changed_photo_is_alone(tmp_path):
    rev, _source, dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.set_left_out(ids["c.jpg"], True)
    first = CountingRender()
    export.run_export(rev, dest, render=first)
    assert sorted(first.calls) == ["a.jpg", "b.jpg"]
    again = CountingRender()
    export.run_export(rev, dest, render=again)
    assert again.calls == []  # nothing changed: nothing is written again
    rev.apply_individual_controls(ids["b.jpg"], {"exposure_ev": 0.4})
    third = CountingRender()
    export.run_export(rev, dest, render=third)
    assert third.calls == ["b.jpg"]  # only the changed photo
    rev.set_left_out(ids["c.jpg"], False)  # put back: only it is new
    fourth = CountingRender()
    export.run_export(rev, dest, render=fourth)
    assert fourth.calls == ["c.jpg"]
    assert {"a.jpg", "c.jpg"} <= set(listing(dest))  # the old file of b stays, with a new one
    assert len(listing(dest)) == 4


def test_a_photo_left_out_while_the_job_runs_is_not_recorded(tmp_path):
    rev, _source, dest = build(tmp_path, approve=False)
    ids = ids_of(rev)

    def mutate(call):
        if call == 1:
            rev.set_left_out(ids["c.jpg"], True)

    export.run_export(rev, dest, render=CountingRender(mutate))
    assert listing(dest) == ["a.jpg", "b.jpg"]


def test_several_destinations_receive_the_same_photos_and_skip_the_left_out(tmp_path):
    rev, _source, first = build(tmp_path, approve=False)
    second = tmp_path / "segundo"
    second.mkdir()
    rev.set_left_out(ids_of(rev)["a.jpg"], True)
    lines = [
        {"dest": str(first), "profile": "pen_drive", "color_space": "srgb"},
        {"dest": str(second), "profile": "pen_drive", "color_space": "srgb"},
    ]
    export.run_export_multi(rev, lines)
    assert listing(first) == listing(second) == ["b.jpg", "c.jpg"]
    estimate = export.estimate_multi(rev, lines)
    assert estimate["photos"] == 0  # already recorded in both


def test_estimate_counts_without_approval(tmp_path):
    rev, _source, dest = build(tmp_path, approve=False)
    rev.set_left_out(ids_of(rev)["a.jpg"], True)
    estimate = export.estimate(rev, dest)
    assert estimate["photos"] == 2


def test_command_line_records_everything_not_left_out_without_approval(tmp_path):
    rev, _source, dest = build(tmp_path, approve=False)
    rev.set_left_out(ids_of(rev)["b.jpg"], True)
    db, sid = rev.db_path, rev.session_id
    rev.close()
    done = subprocess.run(
        [sys.executable, "-m", "fotolote.export", "--db", str(db), "--session", sid,
         "--dest", str(dest)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    payload = json.loads(done.stdout.strip().splitlines()[-1])
    assert (payload["exported"], payload["pending"]) == (2, 1)
    assert listing(dest) == ["a.jpg", "c.jpg"]
    assert "aprovad" not in done.stdout.lower()


# ------------------------------------------------------- "only this photo" is less intrusive


def exception_of(rev, name):
    return next(p for p in rev.get_state()["photos"] if p["filename"] == name)["is_exception"]


def test_crop_and_turn_never_make_an_exception_but_light_and_colour_do(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.autosave_controls(ids["a.jpg"], CROP)
    assert exception_of(rev, "a.jpg") is False
    rev.autosave_controls(ids["a.jpg"], {"exposure_ev": 0.3})
    assert exception_of(rev, "a.jpg") is True
    rev.autosave_controls(ids["a.jpg"], {"geometry": None})  # taking the crop off keeps the mark
    assert exception_of(rev, "a.jpg") is True
    rev.autosave_controls(ids["b.jpg"], {"exposure_ev": -0.35})
    rev.autosave_controls(ids["b.jpg"], CROP)
    assert exception_of(rev, "b.jpg") is True  # a geometry-only save never clears it


def test_a_cropped_photo_still_follows_the_group_and_keeps_its_own_crop(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.autosave_controls(ids["a.jpg"], CROP)
    photos = {p["filename"]: p for p in rev.get_state()["photos"]}
    group = photos["a.jpg"]["group_id"]
    assert photos["b.jpg"]["group_id"] == group
    rev.apply_group_controls(group, {"exposure_ev": 0.2})
    photos = {p["filename"]: p for p in rev.get_state()["photos"]}
    assert photos["a.jpg"]["controls"]["exposure_ev"] == 0.2  # it followed the group
    assert photos["a.jpg"]["geometria"]["rotate_deg"] == 2.0  # and kept its own crop
    assert photos["b.jpg"]["geometria"] is None  # the crop never went to the others
    assert photos["a.jpg"]["is_exception"] is False


def test_follow_the_group_again_clears_the_exception_keeps_the_adjustments_and_undoes(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.autosave_controls(ids["a.jpg"], {"exposure_ev": 0.3})
    before = next(p for p in rev.get_state()["photos"] if p["filename"] == "a.jpg")
    assert before["is_exception"] is True
    result = rev.follow_group_again(ids["a.jpg"])
    assert result["mudou"] is True
    after = next(p for p in result["state"]["photos"] if p["filename"] == "a.jpg")
    assert after["is_exception"] is False
    assert after["controls"] == before["controls"]
    assert after["recipe_revision_id"] == before["recipe_revision_id"]
    assert rev.follow_group_again(ids["a.jpg"])["mudou"] is False  # nothing to do, no step
    rev.undo()
    assert exception_of(rev, "a.jpg") is True


def test_leaving_several_out_is_one_undo_step_and_skips_unreadable_and_repeats(tmp_path):
    rev, source, _dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"), approve=False)
    (source / "quebrada.jpg").write_bytes(b"nao e jpeg")
    rev.close()
    rev = session.create_session(tmp_path / "estado" / "outra.sqlite", source, detector=NoFaces())
    ids = ids_of(rev)
    pick = [ids["a.jpg"], ids["b.jpg"], ids["quebrada.jpg"]]
    done = rev.set_left_out_many(pick, True)
    assert (done["mudaram"], done["sem_leitura"]) == (2, 1)
    assert planned(rev) == ["c.jpg"]
    assert rev.set_left_out_many(pick, True)["mudaram"] == 0  # nothing new: no undo step
    rev.undo()
    assert planned(rev) == ["a.jpg", "b.jpg", "c.jpg"]
    rev.set_left_out_many(pick, True)
    assert rev.set_left_out_many([ids["a.jpg"]], False)["mudaram"] == 1
    assert planned(rev) == ["a.jpg", "c.jpg"]
    for bad in (None, [], ["nao_existe"], [5]):
        try:
            rev.set_left_out_many(bad, True)
        except session.ReviewRefused:
            continue
        raise AssertionError(bad)
    try:
        rev.set_left_out_many(pick, "sim")
    except session.ReviewRefused:
        pass
    else:
        raise AssertionError("must refuse a non-boolean")


def test_marks_from_the_old_screen_are_told_apart_from_the_ones_of_this_version(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    ids = ids_of(rev)
    rev.set_approval(ids["a.jpg"], "review")  # the old "marked to review"
    rev.set_left_out(ids["b.jpg"], True)  # this version
    rev.set_left_out_many([ids["c.jpg"]], True)
    summary = rev.get_state()["summary"]
    assert summary["left_out_photos"] == 3 and summary["left_out_old_photos"] == 1
    photos = {p["filename"]: p for p in rev.get_state()["photos"]}
    assert photos["a.jpg"]["left_out_old"] is True and photos["b.jpg"]["left_out_old"] is False
    rev.set_left_out(ids["a.jpg"], False)
    rev.set_left_out(ids["a.jpg"], True)  # leaving it out again is a mark of this version
    assert rev.get_state()["summary"]["left_out_old_photos"] == 0


# F35-BEGIN
def test_f35_open_edit_and_redo_skip_aesthetic_evaluation(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("aesthetic evaluation called")

    monkeypatch.setattr(session.alerts, "evaluate_alerts", forbidden)
    rev, _source, _dest = build(tmp_path, approve=False)
    pid = next(iter(ids_of(rev).values()))
    rev.autosave_controls(pid, {"exposure_ev": 0.2})
    rev.redo_automatic()
    assert len(export.build_plan(rev)["items"]) == 3
    rev.close()


# F35-END


# F35-LEGACY-BEGIN
def test_f35_old_attention_filter_migrates_to_all(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    old = rev.overview(filtro="atencao")
    assert old["filtro"] == "todas"
    assert old["total_filtrado"] == rev.overview()["total_filtrado"] == 3
    assert rev.overview(filtro="falhas")["total_filtrado"] == 0
    rev.close()


# F35-LEGACY-END
