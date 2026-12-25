"""F50: an empty file that cannot be proved ours stays, and she is told which one it is."""

import pytest
from test_export import NoFaces, _close_sessions, build, items_by_name  # noqa: F401
from test_f50_fila_reserva import brighten, die_after_reserving

from fotolote import export

SENTENCE = "está vazio"


@pytest.fixture(autouse=True)
def reserving(monkeypatch):
    monkeypatch.setattr(export, "_promote_exclusive", lambda tmp, final: False)


def unconfirmed(monkeypatch):
    """A remounted exFAT drive: every file changes identity."""
    real = export._ident
    monkeypatch.setattr(export, "_ident", lambda info: "remontado:" + real(info))


@pytest.mark.parametrize("profile", ["pen_drive", "banlek", "prova"])
def test_wanted_name_left_empty_is_named_in_the_failure(tmp_path, monkeypatch, profile):
    rev, _source, out = build(tmp_path, names=("a.jpg", "b.jpg"))
    empty = die_after_reserving(rev, out, profile)
    unconfirmed(monkeypatch)
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, out, profile=profile)
    assert empty.stat().st_size == 0
    reason = items_by_name(rev, result["job_id"])[empty.name]["reason"]
    assert reason == (
        f"o arquivo {empty.name} está vazio nesta pasta. Apague esse arquivo e grave de novo."
    )
    assert SENTENCE not in result["summary"]["left_behind_text"]  # said once
    empty.unlink()
    assert export.run_export(rev, out, profile=profile)["summary"]["failed"] == 0


@pytest.mark.parametrize("what", ["receita", "de_fora"])
def test_empty_name_no_longer_wanted_is_named_in_the_result(tmp_path, monkeypatch, what):
    rev, _source, out = build(tmp_path, names=("a.jpg", "b.jpg"))
    export.run_export(rev, out, profile="banlek")
    brighten(rev, 0.3)
    empty = die_after_reserving(rev, out, "banlek")
    if what == "receita":
        brighten(rev, 0.6)
    else:
        rev.set_left_out(rev.get_state()["photos"][0]["id"], True)
    unconfirmed(monkeypatch)
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, out, profile="banlek")
    assert empty.stat().st_size == 0
    text = result["summary"]["left_behind_text"]
    assert f"{empty.name} {SENTENCE} na pasta" in text and "Apague esse arquivo" in text
    assert str(tmp_path) not in text and text in result["summary"]["text"]
    empty.unlink()
    assert SENTENCE not in export.summarize(rev, result["job_id"])["text"]


def test_death_before_the_identity_was_recorded_is_still_told(tmp_path, monkeypatch):
    rev, _source, out = build(tmp_path, names=("a.jpg",))

    class Killed(BaseException):
        pass

    def die(info):
        raise Killed

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(export, "_ident", die)
        with pytest.raises(Killed):
            export.run_export(rev, out, profile="banlek")
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, out, profile="banlek")
    assert "a.jpg está vazio" in items_by_name(rev, result["job_id"])["a.jpg"]["reason"]


def test_reservation_being_written_is_not_accused(tmp_path, monkeypatch):
    rev, _source, out = build(tmp_path, names=("a.jpg",))
    seen = []
    real = rev.export_set_reservation

    def look(item_id, marker, *args):
        if marker == export.RESERVED:  # created, identity not recorded yet
            seen.append(export.summarize(rev)["text"])
        real(item_id, marker, *args)

    monkeypatch.setattr(rev, "export_set_reservation", look)
    export.run_export(rev, out, profile="banlek")
    assert seen and SENTENCE not in seen[0]
