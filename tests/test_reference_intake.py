# F38-BEGIN
import hashlib
import json
from contextlib import closing

import pytest
from PIL import Image


def fixture(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    files = []
    for role in ("antes", "depois"):
        path = source / f"{role}.jpg"
        Image.new("RGB", (8, 6), "red").save(path)
        data = path.read_bytes()
        files.append(
            {
                "ensaio_id": "e001",
                "pair_id": "p001",
                "role": role,
                "path": path.name,
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "format": "JPEG",
                "width": 8,
                "height": 6,
                "icc": None,
            }
        )
    manifest = {
        "version": 1,
        "correspondencias_confirmadas": True,
        "ensaios": [
            {
                "ensaio_id": "e001",
                "particao": "desenvolvimento",
                "permissions": ["receber", "manter", "inspecionar", "descartar"],
                "granted_at": "2026-12-21",
                "external_copy_limit_ack": True,
            }
        ],
        "arquivos": files,
    }
    return source, manifest


def test_intake_idempotent_and_revoke(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    assert store.intake(manifest, source)["pares_completos"] == 1
    assert store.intake(manifest, source)["repetidos"] == 2
    assert store.revoke("e001", "2026-12-22")["removed"] == 2
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    assert len(list(source.iterdir())) == 2


@pytest.mark.parametrize("change", ["hash", "missing", "traversal", "confirmation", "permission"])
def test_invalid_batch_never_commits(tmp_path, change):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    if change == "hash":
        manifest["arquivos"][0]["sha256"] = "0" * 64
    elif change == "missing":
        manifest["arquivos"].pop()
    elif change == "traversal":
        manifest["arquivos"][0]["path"] = "../outside.jpg"
    elif change == "confirmation":
        manifest["correspondencias_confirmadas"] = False
    else:
        manifest["ensaios"][0]["permissions"] = []
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    assert not list(store.root.glob("objects/*"))


# F38-END


def test_artifact_access_partition_and_cli(tmp_path, capsys):
    from photoqa.__main__ import main
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    with pytest.raises(ValueError):
        store.artifact("e001", "medir", b"result")
    assert (
        main(
            [
                "references",
                "status",
                "--destination",
                str(store.root),
                "--repository",
                str(tmp_path / "repo"),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["ok"]


def test_blind_partition_and_artifacts(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    grant = manifest["ensaios"][0]
    grant["particao"] = "reserva_cega"
    grant["permissions"] += ["medir"]
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    with pytest.raises(ValueError):
        store.require("e001", "medir", partition="calibracao")
    artifact = store.artifact("e001", "medir", b"result")
    assert artifact["sha256"]
    assert store.revoke("e001", "2026-12-22")["removed"] == 3


@pytest.mark.parametrize(
    "mutation",
    [
        "dimensions",
        "icc",
        "format",
        "role",
        "duplicate",
        "id",
        "date",
        "partition",
        "ack",
        "purpose",
        "xmp",
        "oversized",
        "symlink",
        "hardlink",
        "absolute",
    ],
)
def test_adversarial(tmp_path, mutation):
    import os

    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    row = manifest["arquivos"][0]
    grant = manifest["ensaios"][0]
    if mutation == "dimensions":
        row["width"] = 99
    elif mutation == "icc":
        row["icc"] = "fake"
    elif mutation == "format":
        row["format"] = "PNG"
    elif mutation == "role":
        row["role"] = "unknown"
    elif mutation == "duplicate":
        manifest["arquivos"].append(dict(row))
    elif mutation == "id":
        grant["ensaio_id"] = "person"
    elif mutation == "date":
        grant["granted_at"] = "yesterday"
    elif mutation == "partition":
        grant["particao"] = "unknown"
    elif mutation == "ack":
        grant["external_copy_limit_ack"] = False
    elif mutation == "purpose":
        grant["permissions"].append("unknown")
    elif mutation in {"xmp", "oversized"}:
        row["xmp"] = "side.xmp"
        (source / "side.xmp").write_text("<!DOCTYPE x><x/>" if mutation == "xmp" else "a" * 65537)
    elif mutation == "symlink":
        (source / "link.jpg").symlink_to(source / row["path"])
        row["path"] = "link.jpg"
    elif mutation == "hardlink":
        os.link(source / row["path"], source / "link.jpg")
    else:
        row["path"] = str((source / row["path"]).absolute())
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    if mutation in {"xmp", "oversized"}:
        store.intake(manifest, source)
        assert "inválido" in (store.root / "state.json").read_text(encoding="utf-8")
    else:
        with pytest.raises(ValueError):
            store.intake(manifest, source)


def test_xmp_allowlist_and_recovery(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore, candidates, xmp_fields

    source, manifest = fixture(tmp_path)
    side = source / "side.xmp"
    side.write_text(
        '<x xmlns:c="http://ns.adobe.com/camera-raw-settings/1.0/" '
        'c:Temperature="5000" Name="Private"/>'
    )
    assert xmp_fields(side) == {"Temperature": "5000"}
    assert candidates({"p001": {"antes": ["a"], "depois": ["b"]}})["p001"]["antes"] == "a"
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    original_save = store._save
    monkeypatch.setattr(store, "_save", lambda state: (_ for _ in ()).throw(RuntimeError()))
    with pytest.raises(RuntimeError):
        store.intake(manifest, source)
    monkeypatch.setattr(store, "_save", original_save)
    assert store.intake(manifest, source)["pares_completos"] == 1
    manifest["ensaios"][0]["particao"] = "calibracao"
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    (store.root / "lock").touch()
    with pytest.raises(ValueError):
        store.status()


def test_destination_and_denied_discard(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    with pytest.raises(ValueError):
        ReferenceStore(repo / "private", tmp_path / "other")
    manifest["ensaios"][0]["permissions"].remove("descartar")
    store = ReferenceStore(tmp_path / "private", repo)
    store.intake(manifest, source)
    assert store.require("e001", "inspecionar")["allowed"]
    assert store.revoke("e001", "2026-12-22")["removed"] == 0
    assert len(list((store.root / "objects").iterdir())) == 2


def test_cli_intake_revoke(tmp_path, capsys):
    from photoqa.__main__ import main

    source, manifest = fixture(tmp_path)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    common = ["--destination", str(tmp_path / "private"), "--repository", str(tmp_path / "repo")]
    assert (
        main(["references", "intake", *common, "--manifest", str(path), "--source", str(source)])
        == 0
    )
    assert json.loads(capsys.readouterr().out)["data"]["pares_completos"] == 1
    assert main(["references", "require", *common, "--ensaio", "e001", "--purpose", "medir"]) == 2
    assert "source" not in capsys.readouterr().out
    assert main(["references", "revoke", *common, "--ensaio", "e001", "--date", "2026-12-22"]) == 0


def test_interrupted_write_resumes(tmp_path, monkeypatch):
    import os

    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    fdopen = os.fdopen

    class Interrupted:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:8])
            raise RuntimeError("interrupted")

    monkeypatch.setattr(
        os, "fdopen", lambda fd, mode, **kwargs: Interrupted(fdopen(fd, mode, **kwargs))
    )
    with pytest.raises(RuntimeError):
        store.intake(manifest, source)
    monkeypatch.setattr(os, "fdopen", fdopen)
    assert store.intake(manifest, source)["pares_completos"] == 1


def test_revoke_preserves_linked_objects(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    objects = store.root / "objects"
    moved = store.root / "foreign"
    objects.rename(moved)
    objects.symlink_to(moved, target_is_directory=True)
    with pytest.raises(ValueError):
        store.revoke("e001", "2026-12-22")
    assert len(list(moved.iterdir())) == 2
    with pytest.raises(ValueError):
        store.require("e001", "inspecionar")


def test_quarantine_counts_and_utf16_xmp(tmp_path):
    from photoqa.reference_intake import ReferenceStore, xmp_fields

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    manifest["arquivos"].pop()
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    receipt = store.status()["receipts"][-1]
    assert receipt["reason"] == "par_incompleto"
    assert receipt["counts"]["ausentes"] == 1
    side = source / "side.xmp"
    side.write_bytes("<!DOCTYPE x><x/>".encode("utf-16"))
    with pytest.raises(ValueError):
        xmp_fields(side)


def test_blind_calibration_explicitly_denied(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    manifest["ensaios"][0]["permissions"].append("calibrar")
    manifest["ensaios"][0]["particao"] = "reserva_cega"
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    with pytest.raises(ValueError):
        store.require("e001", "calibrar")


@pytest.mark.parametrize(
    "attack", ["version", "traversal", "pending", "object_pending", "root", "raw"]
)
def test_review_regressions(tmp_path, attack):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    if attack in {"version", "traversal"}:
        store.intake(manifest, source)
        path = store.root / "state.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        if attack == "version":
            state["version"] = 999
        else:
            state["arquivos"]["../../foreign"] = dict(next(iter(state["arquivos"].values())))
        path.write_text(json.dumps(state), encoding="utf-8")
        with pytest.raises(ValueError):
            store.status()
    elif attack in {"pending", "object_pending"}:
        alien = store.root / "pending.json"
        if attack == "object_pending":
            (store.root / "objects").mkdir()
            alien = store.root / "objects" / "e001-p001-antes-JPEG.pending"
        alien.write_bytes(b"foreign")
        store.intake(manifest, source)
        assert alien.read_bytes() == b"foreign"
    elif attack == "root":
        store.root.rename(tmp_path / "moved")
        store.root.symlink_to(source, target_is_directory=True)
        with pytest.raises(ValueError):
            store.intake(manifest, source)
        assert len(list(source.iterdir())) == 2
    else:
        manifest["arquivos"][0]["format"] = "NEF"
        with pytest.raises(ValueError):
            store.intake(manifest, source)


def test_failed_confirm_revoke_covers_orphans(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    for row in manifest["arquivos"]:
        row["pair_id"] = "p002"
    save = store._save
    monkeypatch.setattr(store, "_save", lambda state: (_ for _ in ()).throw(OSError()))
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    monkeypatch.setattr(store, "_save", save)
    store.revoke("e001", "2026-12-22")
    assert not list((store.root / "objects").iterdir())


def test_cli_subprocess_raw_error(tmp_path):
    import subprocess
    import sys

    source, manifest = fixture(tmp_path)
    manifest["arquivos"][0]["format"] = "NEF"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "photoqa",
            "references",
            "intake",
            "--destination",
            str(tmp_path / "private"),
            "--repository",
            str(tmp_path / "repo"),
            "--source",
            str(source),
            "--manifest",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 2
    assert not json.loads(run.stdout)["ok"]
    assert run.stderr == ""
    assert str(source) not in run.stdout


def test_process_crash_owned_partial_revoked(tmp_path):
    import subprocess
    import sys

    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    destination = tmp_path / "private"
    repository = tmp_path / "repo"
    store = ReferenceStore(destination, repository)
    store.intake(manifest, source)
    for row in manifest["arquivos"]:
        row["pair_id"] = "p002"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    script = """
import json, os, sys
from photoqa.reference_intake import ReferenceStore
store = ReferenceStore(sys.argv[1], sys.argv[2])
real = os.fdopen
class Crash:
    def __init__(self, fd, mode, **kwargs):
        self.stream = real(fd, mode, **kwargs)
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def write(self, content):
        self.stream.write(content[:20])
        self.stream.flush()
        os.fsync(self.stream.fileno())
        os._exit(9)
os.fdopen = Crash
with open(sys.argv[4], encoding='utf-8') as file:
    manifest = json.load(file)
store.intake(manifest, sys.argv[3])
"""
    run = subprocess.run(
        [sys.executable, "-c", script, str(destination), str(repository), str(source), str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 9
    assert len(list((destination / "objects").iterdir())) == 3
    # An operator verifies that this process exited before releasing its stale lock.
    (destination / "lock").unlink()
    assert store.revoke("e001", "2026-12-22")["removed"] == 3
    assert not list((destination / "objects").iterdir())


def test_artifact_commit_failure_owned(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    manifest["ensaios"][0]["permissions"].append("medir")
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    save = store._save
    monkeypatch.setattr(store, "_save", lambda state: (_ for _ in ()).throw(OSError()))
    with pytest.raises(ValueError):
        store.artifact("e001", "medir", b"private derivative")
    monkeypatch.setattr(store, "_save", save)
    assert store.revoke("e001", "2026-12-22")["removed"] == 3


@pytest.mark.parametrize("field", ["size", "width", "height"])
def test_boolean_dimensions_rejected(tmp_path, field):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    manifest["arquivos"][0][field] = True
    with pytest.raises(ValueError):
        ReferenceStore(tmp_path / "private", tmp_path / "repo").intake(manifest, source)


def test_partial_retry_does_not_accumulate(tmp_path):
    import os
    import sqlite3

    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    objects = store.root / "objects"
    objects.mkdir()
    name = "a" * 32
    partial = objects / name
    partial.write_bytes(b"partial")
    stat = partial.stat()
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
            (
                name,
                "e001-p001-antes-JPEG",
                "e001",
                manifest["arquivos"][0]["sha256"],
                stat.st_dev,
                stat.st_ino,
            ),
        )
    store.intake(manifest, source)
    assert len(list(objects.iterdir())) == 2
    assert not partial.exists()
    obj = next(objects.iterdir())
    os.link(obj, tmp_path / "alien-link")
    with pytest.raises(ValueError):
        store.revoke("e001", "2026-12-22")
    assert (tmp_path / "alien-link").exists()


def test_statefile_journal_cleans_owned_only(tmp_path):
    import sqlite3

    from photoqa.reference_intake import ReferenceStore

    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    owned = store.root / ("state-" + "a" * 32)
    owned.write_bytes(b"private index")
    stat = owned.stat()
    alien = store.root / ("state-" + "b" * 32)
    alien.write_bytes(b"foreign")
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO statefiles VALUES (?,?,?)", (owned.name, stat.st_dev, stat.st_ino)
        )
    store.status()
    assert not owned.exists()
    assert alien.read_bytes() == b"foreign"


def test_three_hundred_synthetic_pairs_incremental(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    templates = manifest["arquivos"]
    rows = []
    for pair in range(1, 301):
        for template in templates:
            name = f"p{pair:03d}-{template['role']}.jpg"
            (source / name).write_bytes((source / template["path"]).read_bytes())
            rows.append({**template, "path": name, "pair_id": f"p{pair:03d}"})
    initial_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    first = {**manifest, "arquivos": rows[:300]}
    second = {**manifest, "arquivos": rows[300:]}
    assert store.intake(first, source)["pares_completos"] == 150
    assert store.intake(second, source)["pares_completos"] == 150
    assert store.intake(second, source)["repetidos"] == 300
    status = store.status()
    assert status["arquivos"] == 600
    assert status["pares_completos"] == 300
    assert initial_hashes == {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()
    }


def test_first_batch_confirmation_failure_can_revoke(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    save = store._save
    calls = 0

    def fail_once(state):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("interrupted confirmation")
        save(state)

    monkeypatch.setattr(store, "_save", fail_once)
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    with pytest.raises(ValueError):
        store.require("e001", "inspecionar")
    assert store.revoke("e001", "2026-12-22")["removed"] == 2
    assert not list((store.root / "objects").iterdir())
    with pytest.raises(ValueError):
        store.intake(manifest, source)


@pytest.mark.parametrize("suffix", ["-journal", "-wal", "-shm"])
def test_foreign_sqlite_sidecar_preserved(tmp_path, suffix):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    foreign = store.root / ("ownership.sqlite3" + suffix)
    foreign.write_bytes(b"foreign-data")
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    assert foreign.read_bytes() == b"foreign-data"


def test_pending_consent_does_not_invent_discard(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    manifest["ensaios"][0]["permissions"].remove("descartar")
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    save = store._save
    monkeypatch.setattr(store, "_save", lambda state: (_ for _ in ()).throw(OSError()))
    with pytest.raises(ValueError):
        store.intake(manifest, source)
    monkeypatch.setattr(store, "_save", save)
    assert store.revoke("e001", "2026-12-22")["removed"] == 0
    assert len(list((store.root / "objects").iterdir())) == 2
    with pytest.raises(ValueError):
        store.require("e001", "inspecionar")


def test_revoke_index_failure_still_blocks_access(tmp_path, monkeypatch):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    store.intake(manifest, source)
    save = store._save
    monkeypatch.setattr(store, "_save", lambda state: (_ for _ in ()).throw(OSError()))
    with pytest.raises(ValueError):
        store.revoke("e001", "2026-12-22")
    monkeypatch.setattr(store, "_save", save)
    with pytest.raises(ValueError):
        store.require("e001", "inspecionar")
    assert store.revoke("e001", "2026-12-22")["removed"] == 2


def camera_mpo():
    """What a Nikon writes as .JPG: an MPO, the photo first and its previews after it."""
    import io

    out = io.BytesIO()
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"  # Pillow drops an Exif that only has inner tables
    exif.get_ifd(34665)[40961] = 1
    Image.new("RGB", (8, 6), "red").save(
        out, "MPO", save_all=True, append_images=[Image.new("RGB", (4, 3), "blue")], exif=exif
    )
    with Image.open(io.BytesIO(out.getvalue())) as image:
        assert image.format == "MPO"
    return out.getvalue()


def test_camera_jpeg_with_embedded_previews_is_received(tmp_path):
    from photoqa.reference_intake import ReferenceStore

    source, manifest = fixture(tmp_path)
    data = camera_mpo()
    (source / "antes.jpg").write_bytes(data)
    manifest["arquivos"][0].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    store = ReferenceStore(tmp_path / "private", tmp_path / "repo")
    assert store.intake(manifest, source)["pares_completos"] == 1


def test_camera_jpeg_with_embedded_previews_reads_the_photo():
    from photoqa.adapter import adapt_reference

    image, provenance = adapt_reference(camera_mpo(), "JPEG")
    with image:
        assert image.size == (8, 6)
        red, _, blue = image.getpixel((4, 3))
    assert red > 200 and blue < 60
    assert provenance["color_source"] == "exif_declared_srgb"


def test_camera_mpo_is_turned_upright_and_uses_its_own_profile():
    import io

    from PIL import ImageCms

    from photoqa.adapter import adapt_reference

    out, exif = io.BytesIO(), Image.Exif()
    exif[274] = 6
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (8, 6), "red").save(
        out,
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (4, 3), "blue")],
        exif=exif,
        icc_profile=icc,
    )
    image, provenance = adapt_reference(out.getvalue(), "JPEG")
    with image:
        assert image.size == (6, 8)
    assert provenance["color_source"] == "embedded_icc"
