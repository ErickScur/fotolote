"""F46/C3: marking photos answers only with what changed, equal to the whole state."""

from test_export import _close_sessions, build  # noqa: F401  (autouse: closes what build opens)


def parts(rev, ids):
    state = rev.get_state()
    return {
        "fotos": [p for p in state["photos"] if p["id"] in ids],
        "summary": state["summary"],
        "groups": state["groups"],
    }


def ids_of(rev):
    return [p["id"] for p in rev.get_state()["photos"]]


def test_one_photo_answers_with_it_alone_the_summary_and_the_groups(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    second = ids_of(rev)[1]
    for left_out in (True, False):
        result = rev.set_left_out(second, left_out)
        assert result == {"mudou": True, **parts(rev, {second})}
        assert [p["left_out"] for p in result["fotos"]] == [left_out]
        assert result["summary"]["can_undo"] is True
    same = rev.set_left_out(second, False)
    assert same == {"mudou": False, **parts(rev, set())}


def test_several_photos_answer_only_with_the_ones_that_changed(tmp_path):
    rev, _source, _dest = build(tmp_path, approve=False)
    first, second, third = ids_of(rev)
    rev.set_left_out(second, True)
    result = rev.set_left_out_many([first, second, third], True)
    assert result == {"mudaram": 2, "sem_leitura": 0, **parts(rev, {first, third})}
    same = rev.set_left_out_many([first, second], True)
    assert same == {"mudaram": 0, "sem_leitura": 0, **parts(rev, set())}
