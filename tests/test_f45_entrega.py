"""F45: o nome final só aparece completo, sem sobra escondida e com o aviso do que ficou velho."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from test_export import NoFaces, _close_sessions, build, items_by_name, listing  # noqa: F401

from fotolote import export, session

NEEDS_EXCLUSIVE = pytest.mark.skipif(
    sys.platform not in ("darwin", "win32"), reason="só Windows e macOS renomeiam sem substituir"
)


@pytest.fixture(params=["renomeia", "reserva"])
def method(request, monkeypatch):
    if request.param == "reserva":
        monkeypatch.setattr(export, "_rename_exclusive", lambda tmp, final: False)
    return request.param


def spy_on_final(monkeypatch, dest, name="a.jpg"):
    """Size of the final name (None: absent) at each step before the photo gets it."""
    seen = []
    real = export._sha256_file

    def spy(path):
        final = dest / name
        seen.append(final.stat().st_size if final.exists() else None)
        return real(path)

    real_current = export._ensure_current

    def current(rev, item):
        final = dest / name
        seen.append(final.stat().st_size if final.exists() else None)
        return real_current(rev, item)

    monkeypatch.setattr(export, "_sha256_file", spy)
    monkeypatch.setattr(export, "_ensure_current", current)
    return seen


@NEEDS_EXCLUSIVE
@pytest.mark.parametrize("profile", ["pen_drive", "impressao", "prova"])
def test_final_name_does_not_exist_before_the_file_is_complete(tmp_path, monkeypatch, profile):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    name = "a-prova.jpg" if profile == "prova" else "a.jpg"
    seen = spy_on_final(monkeypatch, dest, name)
    assert export.run_export(rev, dest, profile=profile)["summary"]["exported"] == 1
    assert seen and set(seen) == {None}
    assert listing(dest) == [name]


def test_banlek_keeps_reserving_the_name_also_beside_a_renaming_destination(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    site = tmp_path / "site"
    pen, ban = spy_on_final(monkeypatch, dest), []
    real_promote = export._promote

    def promote(tmp, final):
        ban.append((final.parent.name, final.stat().st_size))
        real_promote(tmp, final)

    monkeypatch.setattr(export, "_promote", promote)
    result = export.run_export_multi(rev, [{"dest": dest}, {"dest": site, "profile": "banlek"}])
    assert result["state"] == "concluida"
    assert ("site", 0) in ban
    if sys.platform in ("darwin", "win32"):
        assert [n for n, _ in ban] == ["site"]
    assert pen


@pytest.mark.parametrize("profile", ["pen_drive", "banlek"])
def test_foreign_file_appearing_midway_is_kept_and_reported(tmp_path, method, profile):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real = rev.export_check_current
    calls = []

    def appear(source_id):
        calls.append(1)
        if len(calls) == 2:  # the last check before the photo gets its name
            (dest / "a.jpg").unlink(missing_ok=True)
            (dest / "a.jpg").write_bytes(b"ALHEIO")
        return real(source_id)

    rev.export_check_current = appear
    result = export.run_export(rev, dest, profile=profile)
    assert (dest / "a.jpg").read_bytes() == b"ALHEIO"
    assert "já existe" in items_by_name(rev, result["job_id"])["a.jpg"]["reason"]
    assert listing(dest) == ["a.jpg"]


def test_wrong_profile_for_the_destination_is_refused(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    real = export.encode_jpeg

    def adobe(linear, profile, color_space, *args):
        return real(linear, profile, "adobe_rgb", *args)

    monkeypatch.setattr(export, "encode_jpeg", adobe)
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 1 and listing(dest) == []


# ------------------------------------------------------------------------ quedas de verdade

CHILD = """
    import os, sys
    from fotolote import export, session

    class NoFaces:
        available = True
        def detect(self, linear):
            return []

    db, dest, profile, method, point = sys.argv[1:6]

    def dying(owner, name, before):
        real = getattr(owner, name)
        def call(*args, **kwargs):
            if before:
                os._exit(9)
            real(*args, **kwargs)
            os._exit(9)
        setattr(owner, name, call)

    if method == "reserva":
        export._rename_exclusive = lambda tmp, final: False
    rev = session.load_session(db, None, detector=NoFaces())
    renames = method == "renomeia" and profile != "banlek"
    publish = "_rename_exclusive" if renames else "_promote"
    if point == "temporario_registrado":
        dying(rev, "export_set_temp", False)
    elif point == "temporario_pela_metade":
        def half(path, data):
            path.write_bytes(data[: len(data) // 2])
            os._exit(9)
        export._write_temp = half
    elif point == "temporario_pronto":
        dying(export, "validate_output", False)
    elif point == "antes_de_publicar":
        dying(export, publish, True)
    elif point == "depois_de_publicar":
        dying(export, publish, False)
    elif point == "antes_de_confirmar":
        dying(rev, "export_update_item", True)
    export.LEASE_TTL = 0
    export.run_export(rev, dest, profile=profile)
"""

POINTS = [
    "temporario_registrado",
    "temporario_pela_metade",
    "temporario_pronto",
    "antes_de_publicar",
    "depois_de_publicar",
    "antes_de_confirmar",
]


def die_at(tmp_path, rev, dest, point, profile="pen_drive", method="renomeia"):
    script = tmp_path / "filho.py"
    script.write_text(textwrap.dedent(CHILD), encoding="utf8")
    db = rev.db_path
    rev.close()
    env_root = str(Path(__file__).resolve().parents[1])
    done = subprocess.run(
        [sys.executable, str(script), str(db), str(dest), profile, method, point],
        env={**__import__("os").environ, "PYTHONPATH": env_root},
        cwd=env_root,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 9, done.stderr.decode(errors="replace")
    return session.load_session(db, None, detector=NoFaces())


@pytest.mark.parametrize("profile", ["pen_drive", "banlek"])
@pytest.mark.parametrize("point", POINTS)
def test_killed_process_resumes_without_loss_duplicate_or_leftover(
    tmp_path, monkeypatch, method, profile, point
):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    rev = die_at(tmp_path, rev, dest, point, profile, method)
    if profile == "pen_drive" and method == "renomeia" and sys.platform in ("darwin", "win32"):
        assert all(p.stat().st_size for p in dest.glob("*.jpg"))
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, dest, profile=profile)
    assert result["state"] == "concluida", result
    assert result["summary"]["exported"] == 2 and result["summary"]["failed"] == 0
    assert listing(dest) == ["a.jpg", "b.jpg"]
    assert all(p.stat().st_size for p in dest.iterdir())


def test_empty_reservation_left_by_the_previous_version_is_finished(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    # the previous version always reserved: die there, then run the current code
    rev = die_at(tmp_path, rev, dest, "antes_de_publicar", "pen_drive", "reserva")
    assert (dest / "a.jpg").stat().st_size == 0
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    assert export.run_export(rev, dest)["summary"]["exported"] == 1
    assert listing(dest) == ["a.jpg"] and (dest / "a.jpg").stat().st_size > 0


def test_temporaries_of_other_jobs_of_this_session_leave_and_foreign_ones_stay(
    tmp_path, monkeypatch
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    rev = die_at(tmp_path, rev, dest, "temporario_pronto")
    ours = [p for p in dest.glob("*.part")]
    assert len(ours) == 1
    foreign = dest / ".fotolote-0123456789abcdef0123456789abcdef.part"
    foreign.write_bytes(b"de outro ensaio")
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    export.run_export(rev, dest, creator="Outra Assinatura")  # another job, same folder
    assert not ours[0].exists()
    assert foreign.read_bytes() == b"de outro ensaio"
    assert listing(dest) == [foreign.name, "a.jpg"]


# ------------------------------------------------------------------------ o que ficou velho


def test_old_files_after_changing_the_author_are_named(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    export.run_export(rev, dest, creator="Antes")
    summary = export.run_export(rev, dest, creator="Depois")["summary"]
    assert summary["left_behind"] == ["a.jpg", "b.jpg"]
    assert "na pasta" in summary["left_behind_text"]
    back = export.run_export(rev, dest, creator="Antes")["summary"]
    assert back["obsolete"] == 2 and all("_r" in n for n in back["left_behind"])


def test_old_files_of_every_destination_are_named(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    site = tmp_path / "site"
    lines = [{"dest": dest}, {"dest": site, "profile": "banlek"}]
    export.run_export_multi(rev, lines)
    (dest / "a.jpg").unlink()  # only the second destination still holds it
    rev.set_left_out(rev.get_state()["photos"][0]["id"], True)
    result = export.run_export_multi(rev, lines)
    for row in result["destinos"]:
        assert row["summary"]["left_behind"] == ["a.jpg"], row["profile"]
    both = export.run_export(rev, tmp_path / "terceira")["summary"]
    assert both["left_behind"] == ["a.jpg"] and both["obsolete"] == 1


# ------------------------------------------------------------------------------ cancelar


@pytest.mark.parametrize("cancel_at", [2, 3])
def test_one_cancel_ends_the_paused_destination_too(tmp_path, monkeypatch, cancel_at):
    rev, _source, dest = build(tmp_path, names=("a.jpg", "b.jpg", "c.jpg"))
    other = tmp_path / "outro"
    real = export._write_temp

    def full(path, data):
        if path.parent.name == "outro":
            raise OSError(28, "cheio")
        real(path, data)

    monkeypatch.setattr(export, "_write_temp", full)
    control = export.ExportControl()
    calls = []

    def render(path, kind, controls):
        calls.append(1)
        if len(calls) == cancel_at:
            control.cancel()
        return export.render_linear(path, kind, controls)

    result = export.run_export_multi(
        rev, [{"dest": dest}, {"dest": other}], control=control, render=render
    )
    first = "cancelada" if cancel_at == 2 else "concluida"  # at 3 the last photo was running
    assert [row["state"] for row in result["destinos"]] == [first, "cancelada"]
    assert [j["state"] for j in rev.export_batch_jobs()] == [first, "cancelada"]


# ------------------------------------------------------------- erros da renomeação nova


@pytest.mark.parametrize(
    "error,state,text",
    [
        (PermissionError(13, "em uso"), "concluida", "bloqueado"),
        (OSError(22, "x"), "concluida", "não foi possível gravar"),
        (OSError(28, "cheio"), "pausada", "disco cheio"),
        (OSError(5, "sumiu"), "pausada", "destino indisponível"),
    ],
)
def test_rename_errors_fail_or_pause_without_leftover(tmp_path, monkeypatch, error, state, text):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))

    def broken(tmp, final):
        raise error

    monkeypatch.setattr(export, "REPLACE_RETRY_DELAY", 0)
    monkeypatch.setattr(export, "_rename_exclusive", broken)
    result = export.run_export(rev, dest)
    reason = result["pause_reason"] or items_by_name(rev, result["job_id"])["a.jpg"]["reason"]
    assert result["state"] == state and text in reason and listing(dest) == []


# ------------------------------------------------------------------------ reparo da revisão


def brighten(rev, index=0):
    photo = rev.get_state()["photos"][index]["id"]
    rev.apply_individual_controls(photo, {"exposure": 0.5})


def test_notice_names_the_folder_and_only_files_already_replaced_there(tmp_path):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    other = tmp_path / "outra"
    export.run_export(rev, dest)
    brighten(rev)
    only_new = export.run_export(rev, other)["summary"]
    assert only_new["obsolete"] == 0 and only_new["left_behind_text"] == ""
    again = export.run_export(rev, dest)["summary"]
    assert again["obsolete"] == 1
    assert "na pasta “destino” " in again["left_behind_text"]
    assert str(tmp_path) not in again["left_behind_text"]


def test_redo_paused_at_one_of_three_accuses_only_the_replaced_one(tmp_path):
    rev, _source, dest = build(tmp_path)
    export.run_export(rev, dest, creator="Antes")
    control = export.ExportControl()

    def render(path, kind, controls):
        control.pause()
        return export.render_linear(path, kind, controls)

    result = export.run_export(rev, dest, creator="Depois", control=control, render=render)
    assert result["state"] == "pausada" and result["summary"]["left_behind"] == ["a.jpg"]


def test_same_name_counts_in_each_folder_and_equal_folder_names_are_told_apart(tmp_path):
    rev, _source, _dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    lines = []
    for parent in ("cartao", "disco"):
        (tmp_path / parent).mkdir()
        lines.append({"dest": tmp_path / parent / "prontas"})
    export.run_export_multi(rev, lines)
    rev.set_left_out(rev.get_state()["photos"][0]["id"], True)
    summary = export.run_export_multi(rev, lines)["destinos"][0]["summary"]
    text = summary["left_behind_text"]
    assert summary["obsolete"] == 2 and summary["left_behind"] == ["a.jpg", "a.jpg"]
    assert "“prontas” (dentro de cartao): a.jpg" in text
    assert "“prontas” (dentro de disco): a.jpg" in text
    assert str(tmp_path) not in text


@pytest.mark.parametrize("profile", ["pen_drive", "banlek"])
@pytest.mark.parametrize("point", ["depois_de_publicar", "antes_de_confirmar"])
def test_published_then_recipe_changed_gets_a_new_name(
    tmp_path, monkeypatch, method, profile, point
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    rev = die_at(tmp_path, rev, dest, point, profile, method)
    old = (dest / "a.jpg").read_bytes()
    brighten(rev)
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, dest, profile=profile)
    assert result["summary"]["exported"] == 1 and result["summary"]["failed"] == 0, result
    names = listing(dest)
    assert len(names) == 2 and "a.jpg" in names and any("_r" in n for n in names)
    assert (dest / "a.jpg").read_bytes() == old


def test_published_then_replaced_by_someone_else_stays_and_is_reported(tmp_path, monkeypatch):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    rev = die_at(tmp_path, rev, dest, "antes_de_confirmar")
    alien = b"x" * (dest / "a.jpg").stat().st_size  # same size, other bytes
    (dest / "a.jpg").write_bytes(alien)
    brighten(rev)
    monkeypatch.setattr(export, "LEASE_TTL", 0)
    result = export.run_export(rev, dest)
    assert result["summary"]["failed"] == 1 and listing(dest) == ["a.jpg"]
    assert (dest / "a.jpg").read_bytes() == alien


@pytest.mark.parametrize("profile", ["pen_drive", "banlek"])
@pytest.mark.parametrize("stand_in", [False, True])
def test_temporary_stays_registered_until_its_folder_comes_back(
    tmp_path, monkeypatch, profile, stand_in
):
    rev, _source, dest = build(tmp_path, names=("a.jpg",))
    away = tmp_path / "ausente"
    name = "_promote" if profile == "banlek" else "_promote_exclusive"
    real = getattr(export, name)

    def unplug(tmp, final):
        monkeypatch.setattr(export, name, real)
        dest.rename(away)  # the temporary is written, the photo not published yet
        return real(tmp, final)

    monkeypatch.setattr(export, name, unplug)
    assert export.run_export(rev, dest, profile=profile)["state"] == "pausada"
    assert len(list(away.glob("*.part"))) == 1
    if stand_in:  # another pen drive at the same path, recorded completely
        dest.mkdir()
        assert export.run_export(rev, dest, profile=profile)["state"] == "concluida"
        dest.rename(tmp_path / "segundo")
    away.rename(dest)
    result = export.run_export(rev, dest, profile=profile)
    assert result["state"] == "concluida" and list(dest.glob("*.part")) == []
    if not stand_in:  # the photo itself is delivered, with no empty file left
        assert result["summary"]["exported"] == 1 and result["summary"]["failed"] == 0
        assert listing(dest) == ["a.jpg"] and (dest / "a.jpg").stat().st_size > 0
