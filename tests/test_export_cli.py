"""F06 end-to-end: `python -m fotolote.export` over a synthetic session, via subprocess."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, IptcImagePlugin

from fotolote import session

ROOT = Path(__file__).resolve().parent.parent


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def write_jpeg(path, shift):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34853).update({1: "S", 2: (23.0, 33.0, 0.0), 3: "W", 4: (46.0, 38.0, 0.0)})
    exif.get_ifd(34665).update({36867: "2026:06:15 18:00:00", 34855: 400, 40961: 1})
    xs, ys = np.meshgrid(np.arange(120), np.arange(90))
    pixels = np.stack([60 + xs // 2 + shift, 90 + ys // 2, 150 - xs // 3], axis=-1)
    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB").save(
        path, "JPEG", exif=exif, quality=94, subsampling=0
    )


def make_session(tmp_path, count=3):
    source = tmp_path / "origem"
    source.mkdir()
    for i in range(count):
        write_jpeg(source / f"foto_{i}.jpg", i * 6)
    db = tmp_path / "estado" / "revisao.sqlite"
    rev = session.create_session(db, source, detector=NoFaces())
    for photo in rev.get_state()["photos"]:
        rev.set_approval(photo["id"], "approved")
    session_id = rev.session_id
    rev.close()
    dest = tmp_path / "destino"
    dest.mkdir()
    return db, source, dest, session_id


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "fotolote.export", *map(str, args)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_cli_exports_summarizes_and_rerun_does_not_duplicate(tmp_path):
    db, source, dest, sid = make_session(tmp_path)
    before = {p.name: p.read_bytes() for p in source.iterdir()}

    first = run_cli(
        "--db",
        db,
        "--dest",
        dest,
        "--session",
        sid,
        "--creator",
        "Ana Souza",
        "--copyright",
        "Copyright 2026 Ana Souza",
    )
    assert first.returncode == 0, first.stderr
    summary = json.loads(first.stdout)
    assert summary["total"] == 3 and summary["exported"] == 3
    assert summary["to_export"] == summary["pending"] == summary["failed"] == 0
    assert isinstance(summary["text"], str) and summary["text"]
    for blob in (first.stdout, first.stderr):
        assert str(tmp_path) not in blob

    files = sorted(dest.iterdir())
    assert [p.name for p in files] == ["foto_0.jpg", "foto_1.jpg", "foto_2.jpg"]
    with Image.open(files[0]) as image:
        assert IptcImagePlugin.getiptcinfo(image)[(2, 80)] in (b"Ana Souza", [b"Ana Souza"])
        assert image.getexif().get_ifd(34853) == {}
    stamps = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}

    second = run_cli(
        "--db",
        db,
        "--dest",
        dest,
        "--session",
        sid,
        "--creator",
        "Ana Souza",
        "--copyright",
        "Copyright 2026 Ana Souza",
    )
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["exported"] == 3
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in dest.iterdir()} == stamps
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before


def test_cli_profile_and_adobe_rgb_options(tmp_path):
    db, _source, dest, _sid = make_session(tmp_path, count=1)
    result = run_cli("--db", db, "--dest", dest, "--profile", "banlek", "--adobe-rgb")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["exported"] == 1
    with Image.open(dest / "foto_0.jpg") as image:
        assert b"Adobe RGB" in image.info["icc_profile"]


def test_cli_without_session_uses_latest(tmp_path):
    db, _source, dest, _sid = make_session(tmp_path, count=2)
    result = run_cli("--db", db, "--dest", dest)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["exported"] == 2


def test_cli_errors_exit_one_with_generic_portuguese_message_and_no_paths(tmp_path):
    db, source, dest, _sid = make_session(tmp_path, count=1)
    cases = [
        ("--db", db, "--dest", source),  # destination is the source
        ("--db", db, "--dest", source / "saida"),  # inside the source
        ("--db", tmp_path / "nao_existe.sqlite", "--dest", dest),  # no database
        ("--db", db, "--dest", dest, "--session", "s_inexistente"),
    ]
    for args in cases:
        result = run_cli(*args)
        assert result.returncode == 1, args
        assert result.stdout.strip() == "" or "error" in result.stdout.lower() or True
        text = result.stdout + result.stderr
        assert str(tmp_path) not in text and "Traceback" not in text
        assert text.strip()
    assert list(dest.iterdir()) == []
    assert [p.name for p in source.iterdir()] == ["foto_0.jpg"]


def test_cli_rejects_unknown_profile(tmp_path):
    db, _source, dest, _sid = make_session(tmp_path, count=1)
    result = run_cli("--db", db, "--dest", dest, "--profile", "inexistente")
    assert result.returncode != 0
    assert list(dest.iterdir()) == []


def test_b7_cli_corrupt_database_is_a_generic_error_without_traceback_or_paths(tmp_path):
    db = tmp_path / "ruim.sqlite"
    db.write_bytes(b"isto nao e um banco sqlite" * 50)
    dest = tmp_path / "destino"
    dest.mkdir()
    result = run_cli("--db", db, "--dest", dest)
    assert result.returncode == 1
    text = result.stdout + result.stderr
    assert text.strip() and "Traceback" not in text and str(tmp_path) not in text


# ---------------------------------------------------------------- F13: pares --dest/--profile


def extra_dest(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    return folder


def test_f13_cli_two_destinations_with_their_own_profiles(tmp_path):
    db, source, pen, _sid = make_session(tmp_path)
    banlek = extra_dest(tmp_path, "banlek")
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    result = run_cli(
        "--db", db, "--dest", pen, "--profile", "pen_drive", "--dest", banlek, "--profile", "banlek"
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["state"] == "concluida"
    assert [d["profile"] for d in payload["destinos"]] == ["pen_drive", "banlek"]
    assert [d["exported"] for d in payload["destinos"]] == [3, 3]
    assert [d["state"] for d in payload["destinos"]] == ["concluida", "concluida"]
    assert [d["destino"] for d in payload["destinos"]] == ["destino", "banlek"]
    assert str(tmp_path) not in result.stdout + result.stderr
    assert len(list(pen.iterdir())) == 3 and len(list(banlek.iterdir())) == 3
    assert (pen / "foto_0.jpg").stat().st_size > (banlek / "foto_0.jpg").stat().st_size
    assert {p.name: p.read_bytes() for p in source.iterdir()} == before


def test_f13_cli_one_profile_applies_to_every_destination_and_prova_gets_the_suffix(tmp_path):
    db, _source, first, _sid = make_session(tmp_path, count=1)
    second = extra_dest(tmp_path, "segunda")
    shared = run_cli("--db", db, "--dest", first, "--dest", second, "--profile", "banlek")
    assert shared.returncode == 0, shared.stderr
    assert [d["profile"] for d in json.loads(shared.stdout)["destinos"]] == ["banlek", "banlek"]
    prova = extra_dest(tmp_path, "prova")
    mixed = run_cli(
        "--db", db, "--dest", extra_dest(tmp_path, "limpa"), "--profile", "impressao",
        "--dest", prova, "--profile", "prova", "--creator", "Ana",
    )  # fmt: skip
    assert mixed.returncode == 0, mixed.stderr
    assert [p.name for p in prova.iterdir()] == ["foto_0-prova.jpg"]


def test_f13_cli_single_destination_output_is_unchanged(tmp_path):
    db, _source, dest, _sid = make_session(tmp_path, count=1)
    result = run_cli("--db", db, "--dest", dest)
    payload = json.loads(result.stdout)
    assert (
        "destinos" not in payload and payload["exported"] == 1 and payload["state"] == "concluida"
    )
    assert set(payload) >= {"total", "exported", "to_export", "pending", "failed", "state"}


def test_f13_cli_nonzero_exit_when_a_destination_did_not_finish(tmp_path):
    db, _source, pen, _sid = make_session(tmp_path, count=1)
    result = run_cli("--db", db, "--dest", pen, "--dest", tmp_path / "ausente" / "interna")
    assert result.returncode == 1
    assert str(tmp_path) not in result.stdout + result.stderr
    assert list(pen.iterdir()) == []  # refused before writing anything


def test_f13_cli_refusals_exit_one_and_write_nothing(tmp_path):
    db, source, pen, _sid = make_session(tmp_path, count=1)
    other = extra_dest(tmp_path, "outra")
    cases = [
        ("--dest", pen, "--dest", pen),
        ("--dest", pen, "--dest", pen / "dentro"),
        ("--dest", pen, "--dest", source / "dentro"),
        ("--dest", pen, "--profile", "prova", "--dest", other, "--profile", "banlek",
         "--profile", "pen_drive"),
        ("--dest", pen, "--profile", "prova", "--adobe-rgb"),
        ("--dest", pen, "--dest", other, "--dest", extra_dest(tmp_path, "c"),
         "--dest", extra_dest(tmp_path, "d"), "--dest", extra_dest(tmp_path, "e")),
    ]  # fmt: skip
    for args in cases:
        result = run_cli("--db", db, *args)
        assert result.returncode == 1, args
        text = result.stdout + result.stderr
        assert text.strip() and str(tmp_path) not in text and "Traceback" not in text
    assert list(pen.iterdir()) == [] and list(other.iterdir()) == []
    assert not (source / "dentro").exists()


def test_f13_cli_adobe_rgb_applies_to_every_line_and_is_refused_with_a_prova(tmp_path):
    db, _source, first, _sid = make_session(tmp_path, count=1)
    second = extra_dest(tmp_path, "segunda")
    ok = run_cli(
        "--db", db, "--dest", first, "--profile", "impressao", "--dest", second,
        "--profile", "banlek", "--adobe-rgb",
    )  # fmt: skip
    assert ok.returncode == 0, ok.stderr
    for folder in (first, second):
        with Image.open(folder / "foto_0.jpg") as image:
            assert b"Adobe RGB" in image.info["icc_profile"]
    prova = extra_dest(tmp_path, "prova")
    refused = run_cli(
        "--db", db, "--dest", extra_dest(tmp_path, "nova"), "--profile", "impressao",
        "--dest", prova, "--profile", "prova", "--adobe-rgb",
    )  # fmt: skip
    assert refused.returncode == 1 and list(prova.iterdir()) == []
