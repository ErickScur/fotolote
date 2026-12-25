"""F50: two identical photos that shared one file and get two again both stay in the session."""

from test_f50_fila_iguais import exposures, renamed, twins

from fotolote import archive, session


def relinked(rev, folder):
    archive.apply_relink(rev, folder, archive.plan_relink(rev, folder))
    return sorted(rev.source_scope()["membros"])


def test_both_go_back_to_the_member_list_with_their_decisions(tmp_path):
    source, rev = twins(tmp_path)
    one = renamed(tmp_path, source, ("x.jpg",), "um")
    assert relinked(rev, one) == ["x.jpg"]
    two = renamed(tmp_path, source, ("y.jpg", "z.jpg"), "dois")
    assert relinked(rev, two) == ["y.jpg", "z.jpg"]
    sid = rev.session_id
    db = rev.db_path
    rev.close()
    again = session.load_session(db, sid)
    assert exposures(again) == [-0.4, 0.4]
    assert len(again.get_state()["photos"]) == 2
    again.close()
