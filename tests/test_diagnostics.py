"""F08 diagnostic package: counts and states only, never photos, paths, names or EXIF."""

import getpass
import hashlib
import json
import logging
import re
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fotolote import applog, diagnostics, export, session


class NoFaces:
    available = True

    def detect(self, linear):
        return []


def write_jpeg(path, shift):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif[315] = "Maria Autora"
    exif.get_ifd(34665).update(
        {36867: "2026:06:15 18:00:00", 34855: 400, 40961: 1, 42033: "SERIAL-9"}
    )
    xs, ys = np.meshgrid(np.arange(120), np.arange(90))
    pixels = np.stack([60 + xs // 2 + shift, 90 + ys // 2, 150 - xs // 3], axis=-1)
    Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB").save(
        path, "JPEG", exif=exif, quality=94, subsampling=0
    )


@pytest.fixture(autouse=True)
def _reset_logger():
    yield
    logger = logging.getLogger("fotolote")
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()


@pytest.fixture
def world(tmp_path):
    source = tmp_path / "Maria José" / "Casamento Ana & Zé"
    source.mkdir(parents=True)
    for i, name in enumerate(["DSC_5507.JPG", "DSC_5508.JPG", "DSC_5509.JPG"]):
        write_jpeg(source / name, i * 9)
    data = tmp_path / "dados"
    db = data / "revisao.sqlite"
    rev = session.create_session(db, source, detector=NoFaces())
    for photo in rev.get_state()["photos"]:
        rev.set_approval(photo["id"], "approved")
    dest = tmp_path / "Entrega Casamento"
    dest.mkdir()
    export.run_export(rev, dest, copyright="Copyright Maria José", creator="Maria Autora")
    rev.close()
    cache = data / "previas"
    cache.mkdir()
    (cache / ("fotolote-" + "a" * 32 + ".jpg")).write_bytes(b"\xff\xd8\xff" + b"0" * 100)
    logs = data / "logs"
    logger = applog.setup_logging(logs)
    logger.info("abrindo %s", source / "DSC_5507.JPG")
    logger.info("usuaria %s", getpass.getuser())
    return {"tmp": tmp_path, "source": source, "db": db, "cache": cache, "logs": logs, "dest": dest}


def build(world, out=None, **kw):
    out = out or world["tmp"] / "saida"
    return diagnostics.build_package(
        db_path=world["db"],
        cache_dir=world["cache"],
        log_dir=kw.pop("log_dir", world["logs"]),
        out_dir=out,
        **kw,
    )


def members(path):
    with zipfile.ZipFile(path) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


def test_package_has_three_members_and_no_private_bytes(world):
    package = build(world)
    data = members(package)
    assert sorted(data) == ["LEIA.txt", "registro.txt", "resumo.json"]
    needles = [str(world["tmp"]), "Maria", "Casamento", "DSC_55", "Zé", "SERIAL-9"]
    login = getpass.getuser()
    # The login is looked for as a word of its own: a login such as "user" also lives inside
    # field names of the summary ("user_version"), which say nothing about the person.
    login_word = re.compile(
        rb"(?<![A-Za-z0-9_])" + re.escape(login.encode("utf-8")) + rb"(?![A-Za-z0-9_])"
    )
    assert login_word.search(b"C:\\Users\\" + login.encode("utf-8") + b"\\AppData")
    for name, blob in data.items():
        assert not blob.startswith(b"\xff\xd8\xff") and b"\xff\xd8\xff" not in blob, name
        for needle in needles:
            assert needle.encode("utf-8") not in blob, (name, needle)
        if len(login) >= 4:
            assert not login_word.search(blob), (name, "login")
        assert b"SQLite format" not in blob
    assert package.name.startswith("fotolote-diagnostico-") and package.suffix == ".zip"


def test_summary_counts_and_environment(world):
    summary = json.loads(members(build(world))["resumo.json"])
    assert summary["programa"]["versao"] == diagnostics.APP_VERSION
    assert summary["sistema"]["sistema"] and "python" in summary["programa"]
    assert set(summary["bibliotecas"]) >= {"rawpy", "Pillow", "numpy", "tifffile"}
    db = summary["banco"]
    assert db["estado"] == "ok" and db["quick_check"] == "ok"
    assert db["user_version"] == session.SCHEMA_VERSION and db["bytes"] > 0
    counts = db["contagens"]
    assert counts["sessoes"] == 1 and counts["fotos_por_tipo"] == {"jpeg": 3}
    assert counts["aprovacoes_por_estado"] == {"approved": 3}
    assert sum(counts["fotos_por_camera"].values()) == 3
    assert counts["trabalhos_exportacao_por_estado"] == {"concluida": 1}
    assert counts["itens_exportacao_por_estado"] == {"exportada": 3}
    assert counts["revisoes"] >= 3 and counts["grupos"] >= 1
    assert summary["cache_previas"] == {"quantidade": 1, "bytes": 103}
    assert summary["disco"]["livre_gib"] >= 0


def test_failure_reasons_are_sanitised(world):
    with closing(session.load_session(world["db"], detector=NoFaces())) as rev:
        job = rev.export_latest_job()
        items = rev.export_items(job["id"])
        rev.export_update_item(
            items[0]["id"], "falhou", reason="erro em /Users/Maria/DSC_5507.NEF para ana@x.com"
        )
    summary = json.loads(members(build(world))["resumo.json"])
    reasons = summary["banco"]["contagens"]["itens_exportacao_por_motivo"]
    text = json.dumps(reasons)
    assert "Maria" not in text and "DSC_5507" not in text and "ana@x.com" not in text
    assert summary["banco"]["contagens"]["itens_exportacao_por_estado"]["falhou"] == 1


def test_log_lines_are_sanitised_again_and_limited(world):
    raw = world["logs"] / "fotolote.log"
    raw.write_text(
        "\n".join(f"linha {i}" for i in range(2500))
        + "\nvazou /Users/Maria/DSC_5507.NEF e Maria@ex.com\n",
        encoding="utf-8",
    )
    text = members(build(world))["registro.txt"].decode("utf-8")
    assert len(text.splitlines()) <= 2000 and "vazou" in text
    assert "Maria" not in text and "DSC_5507" not in text and "linha 0\n" not in text


def test_log_dir_none_and_missing_log_are_fine(world):
    package = build(world, log_dir=None)
    assert "registro.txt" in members(package)
    empty = world["tmp"] / "sem-logs"
    assert "registro.txt" in members(build(world, out=world["tmp"] / "o2", log_dir=empty))


def test_missing_database_still_produces_package(tmp_path):
    package = diagnostics.build_package(
        db_path=tmp_path / "nao" / "existe.sqlite",
        cache_dir=tmp_path / "nada",
        log_dir=None,
        out_dir=tmp_path / "out",
    )
    summary = json.loads(members(package)["resumo.json"])
    assert summary["banco"]["estado"] == "ausente"
    assert not (tmp_path / "nao").exists()


def test_corrupted_database_is_reported_not_raised(tmp_path):
    db = tmp_path / "ruim.sqlite"
    db.write_bytes(b"isto nao e um banco " * 200)
    package = diagnostics.build_package(
        db_path=db, cache_dir=tmp_path / "c", log_dir=None, out_dir=tmp_path / "out"
    )
    summary = json.loads(members(package)["resumo.json"])
    assert summary["banco"]["estado"] == "ilegivel"
    assert str(tmp_path) not in json.dumps(summary)


def test_existing_name_gets_numeric_suffix_and_is_never_overwritten(world, monkeypatch):
    monkeypatch.setattr(diagnostics, "_now", lambda: datetime(2026, 12, 20, 10, 0, 0))
    first = build(world)
    before = first.read_bytes()
    second = build(world)
    third = build(world)
    assert first.name == "fotolote-diagnostico-20261220-100000.zip"
    assert second.name == "fotolote-diagnostico-20261220-100000-2.zip"
    assert third.name == "fotolote-diagnostico-20261220-100000-3.zip"
    assert first.read_bytes() == before


def test_out_dir_inside_photo_source_is_refused(world):
    before = sorted(p.name for p in world["source"].iterdir())
    with pytest.raises(ValueError):
        build(world, out=world["source"] / "diagnostico")
    assert sorted(p.name for p in world["source"].iterdir()) == before


def test_database_is_opened_read_only_and_untouched(world):
    def snapshot():
        files = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in world["db"].parent.glob("*")
            if p.is_file()
        }
        return files

    before = snapshot()
    build(world)
    assert snapshot() == before


def test_older_schema_is_reported_without_migration(world):
    import sqlite3

    with closing(sqlite3.connect(world["db"])) as conn:
        conn.execute("PRAGMA user_version = 1")
        conn.commit()
    summary = json.loads(members(build(world))["resumo.json"])
    assert summary["banco"]["user_version"] == 1
    with closing(sqlite3.connect(world["db"])) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_db_without_export_tables_still_counts_basics(world):
    import sqlite3

    with closing(sqlite3.connect(world["db"])) as conn:
        for table in ("export_items", "export_jobs", "export_leases"):
            conn.execute(f"DROP TABLE {table}")
        conn.commit()
    summary = json.loads(members(build(world))["resumo.json"])
    counts = summary["banco"]["contagens"]
    assert counts["sessoes"] == 1 and counts["itens_exportacao_por_estado"] == {}


def test_invalid_cache_dir_is_reported(world):
    package = diagnostics.build_package(
        db_path=world["db"],
        cache_dir=world["source"] / "previas",
        log_dir=None,
        out_dir=world["tmp"] / "saida",
    )
    summary = json.loads(members(package)["resumo.json"])
    assert summary["cache_previas"]["estado"] == "indisponivel"


def test_leia_explains_contents_in_portuguese(world):
    text = members(build(world))["LEIA.txt"].decode("utf-8")
    assert "não" in text.lower() and "fotos" in text.lower()
    assert Path(world["tmp"]).name not in text
