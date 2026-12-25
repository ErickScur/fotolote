"""F50 (C17): applying to a group by adapting, or to all, is a long work she can see and stop."""

import pytest
from test_export import _close_sessions, build  # noqa: F401  (autouse: closes what build opens)

from fotolote import session

CONTROLS = {"exposure_ev": 0.6}


def shoot(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    return rev, rev.get_state()["groups"][0]["id"], rev.get_state()["photos"][0]["id"]


def spy(rev, monkeypatch, name, on_call):
    real = getattr(rev, name)

    def wrapped(*args, **kwargs):
        on_call()
        return real(*args, **kwargs)

    monkeypatch.setattr(rev, name, wrapped)


def revisions(rev):
    return [p["recipe_revision_id"] for p in rev.get_state()["photos"]]


def adapt_group(rev, group, reference):
    return rev.apply_group_controls(group, CONTROLS, mode="adaptar", reference_source_id=reference)


def to_all(rev, _group, reference):
    reach = rev.preview_all_apply(CONTROLS, mode="copiar", reference_source_id=reference)
    return reach if reach.get("parado") else rev.apply_all_controls(reach["plano"])


def group_preview(rev, group, reference):
    return rev.preview_group_apply(group, CONTROLS, mode="adaptar", reference_source_id=reference)


ACTIONS = {
    "group": (adapt_group, "_read_for_adapt"),
    "group preview": (group_preview, "_read_for_adapt"),
    "all": (to_all, "_evaluate_photo_alerts"),
}


@pytest.mark.parametrize("which", ACTIONS)
def test_it_is_told_while_it_runs_and_refuses_another(tmp_path, monkeypatch, which):
    rev, group, reference = shoot(tmp_path)
    act, hook = ACTIONS[which]
    seen, refused = [], []

    def look():
        seen.append(rev.work_view())
        try:
            rev.redo_automatic()
        except session.ReviewRefused as no:
            refused.append(str(no))

    spy(rev, monkeypatch, hook, look)
    act(rev, group, reference)
    assert seen and all(view and view["total"] > 0 for view in seen)
    assert len(refused) == len(seen)
    assert rev.work_view() is None


@pytest.mark.parametrize("which", ACTIONS)
def test_stop_changes_nothing(tmp_path, monkeypatch, which):
    rev, group, reference = shoot(tmp_path)
    act, hook = ACTIONS[which]
    before = revisions(rev)
    spy(rev, monkeypatch, hook, rev.work_cancel)
    result = act(rev, group, reference)
    assert result["parado"] is True
    assert revisions(rev) == before
    assert rev.work_view() is None


def test_stop_between_the_preview_and_the_writing_of_all(tmp_path, monkeypatch):
    rev, _group, reference = shoot(tmp_path)
    reach = rev.preview_all_apply(CONTROLS, mode="copiar", reference_source_id=reference)
    before = revisions(rev)
    spy(rev, monkeypatch, "_selection_alerts", rev.work_cancel)
    assert rev.apply_all_controls(reach["plano"])["parado"] is True
    assert revisions(rev) == before


def test_stop_after_the_reading_of_a_group_writes_nothing(tmp_path, monkeypatch):
    rev, group, reference = shoot(tmp_path)
    before = revisions(rev)
    spy(rev, monkeypatch, "_write_adapted", rev.work_cancel)
    assert adapt_group(rev, group, reference)["parado"] is True
    assert revisions(rev) == before
