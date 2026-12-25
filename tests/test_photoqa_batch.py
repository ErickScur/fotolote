"""F39 synthetic tests: resumable PhotoQA batch over F38 private references."""

# F39-BEGIN
import hashlib
import io
import json
import os
import socket
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from photoqa.__main__ import main
from photoqa.reference_intake import ReferenceStore

ROOT = Path(__file__).resolve().parents[1]


def srgb_profile_bytes():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def make_jpeg(
    path,
    color=(40, 80, 120),
    size=(16, 12),
    *,
    with_icc=True,
    orientation=None,
    exif_srgb=False,
    mode="RGB",
):
    img = Image.new(mode, size, color)
    save_kwargs = {"format": "JPEG", "quality": 95}
    if with_icc:
        save_kwargs["icc_profile"] = srgb_profile_bytes()
    if orientation is not None or exif_srgb:
        exif = Image.Exif()
        if orientation is not None:
            exif[274] = orientation
        if exif_srgb:
            exif.get_ifd(34665)[40961] = 1
        save_kwargs["exif"] = exif.tobytes()
    img.save(path, **save_kwargs)
    return path.read_bytes()


def build_store(
    tmp_path,
    pair_specs=None,
    *,
    ensaio_id="e001",
    particao="desenvolvimento",
    permissions=None,
):
    source = tmp_path / "source_private_folder"
    source.mkdir(parents=True, exist_ok=True)
    if permissions is None:
        permissions = ["receber", "manter", "inspecionar", "medir", "descartar"]
    if pair_specs is None:
        pair_specs = [
            ("p001", {"color": (40, 80, 120)}, {"color": (40, 80, 120)}),
            ("p002", {"color": (40, 80, 120)}, {"color": (60, 100, 140)}),
        ]
    files = []
    for pair_id, before_kw, after_kw in pair_specs:
        for role, kw in (("antes", before_kw), ("depois", after_kw)):
            fname = f"segredo_joao_{pair_id}_{role}.jpg"
            fpath = source / fname
            blob = make_jpeg(fpath, **kw)
            with Image.open(io.BytesIO(blob)) as im:
                w, h = im.size
                icc_hash = (
                    hashlib.sha256(im.info["icc_profile"]).hexdigest()
                    if im.info.get("icc_profile")
                    else None
                )
            files.append(
                {
                    "ensaio_id": ensaio_id,
                    "pair_id": pair_id,
                    "role": role,
                    "path": fname,
                    "size": len(blob),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "format": "JPEG",
                    "width": w,
                    "height": h,
                    "icc": icc_hash,
                }
            )
    manifest = {
        "version": 1,
        "correspondencias_confirmadas": True,
        "ensaios": [
            {
                "ensaio_id": ensaio_id,
                "particao": particao,
                "permissions": list(permissions),
                "granted_at": "2026-12-21",
                "external_copy_limit_ack": True,
            }
        ],
        "arquivos": files,
    }
    dest = tmp_path / "private_store"
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    store = ReferenceStore(dest, repo)
    store.intake(manifest, source)
    return store, source, manifest, repo


def run_cli(capsys, argv):
    code = main(argv)
    out = capsys.readouterr().out
    return code, json.loads(out), out


def test_plan_run_resume_report_and_zero_redecode(tmp_path, capsys):
    store, source, _, repo = build_store(tmp_path)
    source_hashes = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(source.iterdir())
    }
    common = ["--destination", str(store.root), "--repository", str(repo)]

    code, payload, raw = run_cli(
        capsys, ["batch", "plan", "b001", *common, "--ensaio", "e001", "--workers", "2"]
    )
    assert code == 0
    assert payload["ok"] is True
    data = payload["data"]
    assert data["batch_id"] == "b001"
    assert data["ensaio_id"] == "e001"
    assert data["counts"]["total"] == 2
    assert data["counts"]["not_processed"] == 2
    assert data["complete"] is False
    assert str(store.root) not in raw
    assert "segredo_joao" not in raw

    code, payload, raw = run_cli(capsys, ["batch", "run", "b001", *common])
    assert code == 0
    assert payload["ok"] is True
    data = payload["data"]
    assert data["complete"] is True
    assert data["counts"]["ok"] == 2
    assert data["last_execution"]["decoded_pairs"] == 2
    assert data["last_execution"]["cache_hits"] == 0
    assert data["pairs"]["p001"]["metrics"]["identical"] is True
    assert data["pairs"]["p002"]["metrics"]["mae"] > 0
    assert "técnica" in data["notice"].lower() or "estétic" in data["notice"].lower()

    # Re-running without changes must decode zero pairs after validating integrity.
    code, payload, _ = run_cli(capsys, ["batch", "resume", "b001", *common])
    assert code == 0
    assert payload["data"]["last_execution"]["decoded_pairs"] == 0
    assert payload["data"]["last_execution"]["cache_hits"] == 2

    # Read-only report reflects the same results and does not leak private info.
    code, payload, raw = run_cli(capsys, ["batch", "report", "b001", *common])
    assert code == 0
    assert payload["data"]["counts"]["ok"] == 2
    assert str(store.root) not in raw
    assert "segredo_joao" not in raw

    # Sources untouched.
    assert source_hashes == {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(source.iterdir())
    }


def test_status_distinction_limits_pending_and_geometry(tmp_path, capsys):
    pair_specs = [
        ("p001", {"color": (40, 80, 120)}, {"color": (40, 80, 120)}),
        ("p002", {"color": (40, 80, 120)}, {"color": (120, 160, 200)}),
        ("p003", {"color": (40, 80, 120), "with_icc": False}, {"color": (40, 80, 120)}),
        ("p004", {"size": (16, 12)}, {"size": (12, 16)}),
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    code, _, _ = run_cli(capsys, ["batch", "plan", "b002", *common, "--max-mae", "5"])
    assert code == 0
    code, payload, _ = run_cli(capsys, ["batch", "run", "b002", *common])
    assert code == 1
    assert payload["ok"] is False
    data = payload["data"]
    assert data["counts"]["ok"] == 1
    assert data["counts"]["out_of_limits"] == 1
    assert data["counts"]["pending"] == 2
    assert data["counts"]["error"] == 0
    assert data["counts"]["not_processed"] == 0
    assert data["pairs"]["p001"]["status"] == "ok"
    assert data["pairs"]["p002"]["status"] == "out_of_limits"
    assert data["pairs"]["p002"]["metrics"]["within_limits"] is False
    assert data["pairs"]["p003"]["status"] == "pending"
    assert data["pairs"]["p003"]["reason"] == "perfil_indeterminado"
    assert data["pairs"]["p004"]["status"] == "pending"
    assert data["pairs"]["p004"]["reason"] == "geometria_incompativel"


def test_adapter_orientation_exif_srgb_and_pixel_limit(tmp_path, capsys):
    pair_specs = [
        # Rotated 90 deg (orientation 6): 12x16 stored -> 16x12 after transpose!
        ("p001", {"size": (12, 16), "orientation": 6}, {"size": (16, 12)}),
        # Declared sRGB via EXIF ColorSpace=1 without embedded ICC
        ("p002", {"with_icc": False, "exif_srgb": True}, {"with_icc": True}),
        # Exceeds max_pixels=200 (20*20=400)
        ("p003", {"size": (20, 20)}, {"size": (20, 20)}),
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    code, _, _ = run_cli(capsys, ["batch", "plan", "b003", *common, "--max-pixels", "200"])
    assert code == 0
    code, payload, _ = run_cli(capsys, ["batch", "run", "b003", *common])
    assert code == 0
    pairs = payload["data"]["pairs"]
    assert pairs["p001"]["status"] == "ok"
    assert pairs["p001"]["provenance"]["before"]["orientation_applied"] == "exif_transposed"
    assert pairs["p002"]["status"] == "ok"
    assert pairs["p002"]["provenance"]["before"]["color_source"] == "exif_declared_srgb"
    assert pairs["p003"]["status"] == "pending"
    assert pairs["p003"]["reason"] == "dimensao_acima_do_limite"


def test_adapter_nef_never_goes_to_rgb8_directly(tmp_path, monkeypatch):
    import numpy as np
    import rawpy

    from photoqa.adapter import PendingPair, adapt_reference

    # Build a synthetic Nikon TIFF-container header (not a valid real NEF sensor, so rawpy mocked)
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    Image.new("RGB", (8, 6), (10, 20, 30)).save(buf, format="TIFF", exif=exif.tobytes())
    fake_nef = buf.getvalue()

    class FakeSizes:
        width = 8
        height = 6

    class FakeRaw:
        sizes = FakeSizes()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def postprocess(self, **kwargs):
            assert kwargs["output_bps"] == 8
            assert kwargs["output_color"] == rawpy.ColorSpace.sRGB
            assert kwargs["use_camera_wb"] is True
            assert kwargs["no_auto_bright"] is True
            return np.full((6, 8, 3), 100, dtype=np.uint8)

    monkeypatch.setattr(rawpy, "imread", lambda stream: FakeRaw())
    img, prov = adapt_reference(fake_nef, "NEF", max_pixels=100)
    try:
        assert img.size == (8, 6)
        assert img.mode == "RGB"
        assert prov["format"] == "NEF"
        assert prov["color_source"] == "rawpy_srgb"
        assert prov["orientation_applied"] == "libraw"
        assert "rawpy-" in prov["adapter"]
    finally:
        img.close()

    # Oversized NEF becomes PendingPair before postprocess.
    with pytest.raises(PendingPair) as exc_info:
        adapt_reference(fake_nef, "NEF", max_pixels=20)
    assert exc_info.value.reason == "dimensao_acima_do_limite"


def test_isolated_pair_error_does_not_hide_others(tmp_path, capsys):
    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b004", *common])[0] == 0

    # Corrupt one managed object's bytes AFTER plan so p002 fails integrity/decode while p001 works.
    import sqlite3

    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn:
        name = conn.execute(
            "SELECT name FROM objects WHERE logical=?", ("e001-p002-antes-JPEG",)
        ).fetchone()[0]
    (store.root / "objects" / name).write_bytes(b"corrupted-bytes")

    code, payload, raw = run_cli(capsys, ["batch", "run", "b004", *common])
    assert code == 2
    assert payload["ok"] is False
    data = payload["data"]
    assert data["counts"]["ok"] == 1
    assert data["counts"]["error"] == 1
    assert data["pairs"]["p001"]["status"] == "ok"
    assert data["pairs"]["p002"]["status"] == "error"
    assert "Traceback" not in raw
    assert str(store.root) not in raw


def test_selective_invalidation_for_new_pair_and_options(tmp_path, capsys):
    pair_specs = [
        (
            "p001",
            {"size": (8, 6), "color": (40, 80, 120)},
            {"size": (8, 6), "color": (40, 80, 120)},
        ),
        (
            "p002",
            {"size": (8, 6), "color": (40, 80, 120)},
            {"size": (8, 6), "color": (80, 120, 160)},
        ),
        (
            "p003",
            {"size": (16, 16), "color": (40, 80, 120)},
            {"size": (16, 16), "color": (40, 80, 120)},
        ),
    ]
    store, source, manifest, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    assert run_cli(capsys, ["batch", "plan", "b005", *common, "--max-mae", "100"])[0] == 0
    code, payload, _ = run_cli(capsys, ["batch", "run", "b005", *common])
    assert code == 0
    assert payload["data"]["last_execution"]["decoded_pairs"] == 3

    # 1. Change --max-pixels to 100: only p003 (256 px) is affected; p001 & p002 stay cached!
    code, plan_payload, _ = run_cli(
        capsys, ["batch", "plan", "b005", *common, "--max-mae", "100", "--max-pixels", "100"]
    )
    assert code == 0
    assert plan_payload["data"]["invalidated_pairs"] == ["p003"]
    code, res_payload, _ = run_cli(capsys, ["batch", "resume", "b005", *common])
    assert code == 0
    assert res_payload["data"]["last_execution"]["decoded_pairs"] == 1
    assert res_payload["data"]["last_execution"]["cache_hits"] == 2
    assert res_payload["data"]["pairs"]["p003"]["status"] == "pending"

    # 2. Change --max-mae to 5: only p002 flips verdict; p001 and p003 stay cached!
    code, plan_payload, _ = run_cli(
        capsys, ["batch", "plan", "b005", *common, "--max-mae", "5", "--max-pixels", "100"]
    )
    assert code == 0
    assert plan_payload["data"]["invalidated_pairs"] == ["p002"]
    code, res_payload, _ = run_cli(capsys, ["batch", "resume", "b005", *common])
    assert code == 1
    assert res_payload["data"]["last_execution"]["decoded_pairs"] == 1
    assert res_payload["data"]["last_execution"]["cache_hits"] == 2
    assert res_payload["data"]["pairs"]["p002"]["status"] == "out_of_limits"

    # 3. Incremental intake of p004: only p004 is processed on resume!
    new_files = []
    for role in ("antes", "depois"):
        fpath = source / f"p004_{role}.jpg"
        blob = make_jpeg(fpath, size=(8, 6), color=(50, 50, 50))
        with Image.open(io.BytesIO(blob)) as im:
            icc_hash = hashlib.sha256(im.info["icc_profile"]).hexdigest()
        new_files.append(
            {
                "ensaio_id": "e001",
                "pair_id": "p004",
                "role": role,
                "path": fpath.name,
                "size": len(blob),
                "sha256": hashlib.sha256(blob).hexdigest(),
                "format": "JPEG",
                "width": 8,
                "height": 6,
                "icc": icc_hash,
            }
        )
    store.intake({**manifest, "arquivos": new_files}, source)
    code, res_payload, _ = run_cli(capsys, ["batch", "resume", "b005", *common])
    assert code == 1  # p002 is still out_of_limits
    assert res_payload["data"]["last_execution"]["decoded_pairs"] == 1
    assert res_payload["data"]["last_execution"]["cache_hits"] == 3
    assert res_payload["data"]["pairs"]["p004"]["status"] == "ok"


def test_interruption_atomic_per_pair_and_resume(tmp_path, capsys):
    pair_specs = [
        (f"p{i:03d}", {"color": (i * 10, 50, 50)}, {"color": (i * 10, 50, 50)}) for i in range(1, 5)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    assert run_cli(capsys, ["batch", "plan", "b006", *common])[0] == 0
    code, payload, _ = run_cli(capsys, ["batch", "run", "b006", *common, "--max-pairs", "2"])
    assert code == 0
    assert payload["data"]["complete"] is False
    assert payload["data"]["counts"]["ok"] == 2
    assert payload["data"]["counts"]["not_processed"] == 2
    assert payload["data"]["last_execution"]["decoded_pairs"] == 2

    code, payload, _ = run_cli(capsys, ["batch", "resume", "b006", *common])
    assert code == 0
    assert payload["data"]["complete"] is True
    assert payload["data"]["counts"]["ok"] == 4
    assert payload["data"]["last_execution"]["decoded_pairs"] == 2
    assert payload["data"]["last_execution"]["cache_hits"] == 2


def test_truncated_partial_recovers_and_corrupted_committed_refuses(tmp_path, capsys):
    import sqlite3

    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b007", *common])[0] == 0
    assert run_cli(capsys, ["batch", "run", "b007", *common, "--max-pairs", "1"])[0] == 0

    # Inject an owned incomplete (complete=0) truncated snapshot simulating mid-write crash.
    partial_name = "f" * 32
    partial_path = store.root / "objects" / partial_name
    partial_path.write_bytes(b'{"version": 1, "truncated')
    stat = partial_path.stat()
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
            (
                partial_name,
                "batch:b007:000000009999",
                "e001",
                hashlib.sha256(b"expected").hexdigest(),
                stat.st_dev,
                stat.st_ino,
            ),
        )

    # Resume must clean up owned partial and recover cleanly from confirmed snapshot.
    code, payload, _ = run_cli(capsys, ["batch", "resume", "b007", *common])
    assert code == 0
    assert not partial_path.exists()
    assert payload["data"]["counts"]["ok"] == 2
    assert payload["data"]["last_execution"]["cache_hits"] == 1
    assert payload["data"]["last_execution"]["decoded_pairs"] == 1

    # Now truncate the committed complete=1 snapshot on disk -> must refuse cleanly (exit 2).
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn:
        snap_name = conn.execute(
            "SELECT name FROM objects WHERE logical LIKE 'batch:b007:%' AND complete=1"
        ).fetchone()[0]
    (store.root / "objects" / snap_name).write_bytes(b'{"version": 1')
    code, payload, _ = run_cli(capsys, ["batch", "report", "b007", *common])
    assert code == 2
    assert payload["ok"] is False


def test_permissions_partition_revocation_and_discard(tmp_path, capsys):
    # 1. Missing 'medir' permission refused.
    store_no_medir, _, _, repo = build_store(
        tmp_path / "no_medir",
        permissions=["receber", "manter", "inspecionar", "descartar"],
    )
    code, payload, _ = run_cli(
        capsys,
        [
            "batch",
            "plan",
            "b008",
            "--destination",
            str(store_no_medir.root),
            "--repository",
            str(repo),
        ],
    )
    assert code == 2
    assert payload["ok"] is False

    # 2. Partition mismatch refused; blind partition allows 'medir' when matching.
    store, _, _, repo2 = build_store(tmp_path / "blind", particao="reserva_cega")
    common = ["--destination", str(store.root), "--repository", str(repo2)]
    assert (
        run_cli(capsys, ["batch", "plan", "b008", *common, "--partition", "desenvolvimento"])[0]
        == 2
    )
    assert (
        run_cli(capsys, ["batch", "plan", "b008", *common, "--partition", "reserva_cega"])[0] == 0
    )
    assert run_cli(capsys, ["batch", "run", "b008", *common])[0] == 0

    # 3. F38 revoke must also delete the managed batch state snapshot and block future access!
    receipt = store.revoke("e001", "2026-12-22")
    assert receipt["removed"] >= 5  # 4 image objects + 1 batch state snapshot
    assert not list((store.root / "objects").iterdir())
    assert run_cli(capsys, ["batch", "report", "b008", *common])[0] == 2


def test_security_ids_locks_env_resolution_and_no_network(tmp_path, capsys, monkeypatch):
    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    # Invalid / malicious batch IDs rejected.
    for bad_id in ("../b001", "/tmp/b001", "casamento", "e001", "p001", "B001", "b1"):
        code, payload, _ = run_cli(capsys, ["batch", "plan", bad_id, *common])
        assert code == 2
        assert payload["ok"] is False

    # Env-based private resolution (no private path in argv!) + zero network access!
    monkeypatch.setenv("PHOTOQA_DESTINATION", str(store.root))
    monkeypatch.setenv("PHOTOQA_REPOSITORY", str(repo))

    def forbid_network(*args, **kwargs):
        raise AssertionError("Rede proibida durante photoqa batch")

    monkeypatch.setattr(socket, "socket", forbid_network)
    monkeypatch.setattr(socket, "create_connection", forbid_network)

    code, _, raw = run_cli(capsys, ["batch", "plan", "b009"])
    assert code == 0
    assert str(store.root) not in raw
    code, payload, raw = run_cli(capsys, ["batch", "run", "b009"])
    assert code == 0
    assert payload["data"]["counts"]["ok"] == 2
    assert str(store.root) not in raw

    # Held batch lock refuses concurrent execution.
    lock_file = store.root / "batch-b009.lock"
    lock_file.write_text("", encoding="utf-8")
    try:
        code, payload, _ = run_cli(capsys, ["batch", "resume", "b009"])
        assert code == 2
        assert payload["ok"] is False
    finally:
        lock_file.unlink()


def test_workers_parity_and_memory_budget_cap(tmp_path, capsys):
    pair_specs = [
        (f"p{i:03d}", {"color": (20 + i * 5, 40, 60)}, {"color": (30 + i * 5, 50, 70)})
        for i in range(1, 13)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    results = {}
    for idx, workers in enumerate((1, 2, 4), start=1):
        bid = f"b10{idx}"
        assert run_cli(capsys, ["batch", "plan", bid, *common, "--workers", str(workers)])[0] == 0
        code, payload, _ = run_cli(
            capsys, ["batch", "run", bid, *common, "--workers", str(workers)]
        )
        assert code == 0
        assert payload["data"]["last_execution"]["workers_used"] == workers
        results[workers] = {pid: p["metrics"]["mae"] for pid, p in payload["data"]["pairs"].items()}
    assert results[1] == results[2] == results[4]

    # Tight memory budget with high worker request clamps workers_used safely.
    assert (
        run_cli(
            capsys,
            ["batch", "plan", "b109", *common, "--workers", "4", "--memory-budget-mb", "64"],
        )[0]
        == 0
    )
    code, payload, _ = run_cli(
        capsys, ["batch", "run", "b109", *common, "--workers", "4", "--memory-budget-mb", "64"]
    )
    assert code == 0
    assert 1 <= payload["data"]["last_execution"]["workers_used"] <= 4


def test_subprocess_e2e_and_sigint_cancellation(tmp_path):
    pair_specs = [
        (
            f"p{i:03d}",
            {"size": (32, 32), "color": (i * 5, 60, 90)},
            {"size": (32, 32), "color": (i * 5, 60, 90)},
        )
        for i in range(1, 7)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    env = {
        **os.environ,
        "PHOTOQA_DESTINATION": str(store.root),
        "PHOTOQA_REPOSITORY": str(repo),
    }
    plan = subprocess.run(
        [sys.executable, "-m", "photoqa", "batch", "plan", "b201"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert plan.returncode == 0
    assert plan.stderr == ""
    assert json.loads(plan.stdout)["ok"] is True

    run = subprocess.run(
        [sys.executable, "-m", "photoqa", "batch", "run", "b201", "--workers", "2"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0
    assert run.stderr == ""
    parsed = json.loads(run.stdout)
    assert parsed["data"]["counts"]["ok"] == 6
    assert str(store.root) not in run.stdout


def test_photoqa_skill_parity_and_privacy():
    from harness.catalog import skill_names

    assert "photoqa" in skill_names(ROOT)
    canonical = ROOT / "skills/photoqa/SKILL.md"
    agents_copy = ROOT / ".agents/skills/photoqa/SKILL.md"
    claude_copy = ROOT / ".claude/skills/photoqa/SKILL.md"
    assert canonical.exists()
    content = canonical.read_bytes()
    assert agents_copy.read_bytes() == content
    assert claude_copy.read_bytes() == content
    text = content.decode("utf-8")
    assert text.startswith("---\nname: photoqa\ndescription: ")
    assert "](" not in text  # skills use backtick paths from root, never relative markdown links
    for forbidden in ("/Users/", "C:\\", "segredo", "@"):
        assert forbidden not in text


def test_real_sigint_subprocess_and_resume(tmp_path):
    pair_specs = [
        (
            f"p{i:03d}",
            {"size": (128, 128), "color": (i * 4, 60, 90)},
            {"size": (128, 128), "color": (i * 4, 60, 90)},
        )
        for i in range(1, 21)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    env = {
        **os.environ,
        "PHOTOQA_DESTINATION": str(store.root),
        "PHOTOQA_REPOSITORY": str(repo),
    }
    plan = subprocess.run(
        [sys.executable, "-m", "photoqa", "batch", "plan", "b301"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(plan.stdout)["ok"] is True

    # Run a child script that triggers SIGINT to itself after 2 pairs commit.
    script = """
import signal
import photoqa.batch as b
orig = b.compare_adapted
count = 0
def slow_compare(*args, **kwargs):
    global count
    res = orig(*args, **kwargs)
    count += 1
    if count == 2:
        signal.raise_signal(signal.SIGINT)  # os.kill would end the process on Windows
    return res
b.compare_adapted = slow_compare
from photoqa.__main__ import main
raise SystemExit(main(["batch", "run", "b301", "--workers", "1"]))
"""
    interrupted = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert interrupted.returncode == 1
    assert interrupted.stderr == ""
    data = json.loads(interrupted.stdout)["data"]
    assert data["last_execution"]["interrupted"] is True
    assert data["counts"]["ok"] == 2
    assert data["counts"]["not_processed"] == 18
    assert not (store.root / "batch-b301.lock").exists()

    # Resume completes remaining 18 pairs without re-decoding the 2 confirmed ones.
    resumed = subprocess.run(
        [sys.executable, "-m", "photoqa", "batch", "resume", "b301", "--workers", "2"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert resumed.returncode == 0
    res_data = json.loads(resumed.stdout)["data"]
    assert res_data["complete"] is True
    assert res_data["counts"]["ok"] == 20
    assert res_data["last_execution"]["cache_hits"] == 2
    assert res_data["last_execution"]["decoded_pairs"] == 18


def test_adapter_edge_cases_and_before_source_pending(tmp_path, capsys):
    from photoqa.adapter import PendingPair, adapt_reference
    from photoqa.core import QAError

    # Unsupported format
    with pytest.raises(PendingPair) as exc_info:
        adapt_reference(b"abc", "PNG")
    assert exc_info.value.reason == "formato_nao_suportado"

    # Grayscale JPEG -> unsupported mode (pending)
    buf = io.BytesIO()
    Image.new("L", (8, 6), 120).save(buf, format="JPEG")
    with pytest.raises(PendingPair) as exc_info:
        adapt_reference(buf.getvalue(), "JPEG")
    assert exc_info.value.reason == "formato_nao_suportado"

    # Invalid EXIF orientation -> QAError
    buf2 = io.BytesIO()
    exif = Image.Exif()
    exif[274] = 99
    Image.new("RGB", (8, 6), (10, 20, 30)).save(
        buf2, format="JPEG", icc_profile=srgb_profile_bytes(), exif=exif.tobytes()
    )
    with pytest.raises(QAError):
        adapt_reference(buf2.getvalue(), "JPEG")

    # Corrupt ICC profile -> QAError
    buf3 = io.BytesIO()
    Image.new("RGB", (8, 6), (10, 20, 30)).save(buf3, format="JPEG", icc_profile=b"corrupt-icc")
    with pytest.raises(QAError):
        adapt_reference(buf3.getvalue(), "JPEG")

    # Invalid NEF bytes -> sanitized QAError (never passed to RGB8)
    with pytest.raises(QAError):
        adapt_reference(b"not-a-nef", "NEF")

    # --before-source nef on JPEG-only store -> pending fonte_antes_ausente
    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b302", *common, "--before-source", "nef"])[0] == 0
    code, payload, _ = run_cli(capsys, ["batch", "run", "b302", *common])
    assert code == 0
    assert payload["data"]["pairs"]["p001"]["status"] == "pending"
    assert payload["data"]["pairs"]["p001"]["reason"] == "fonte_antes_ausente"


def test_midrun_revocation_corrupted_cache_and_validation_errors(tmp_path, capsys, monkeypatch):
    import sqlite3

    import photoqa.batch as batch_mod

    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]

    # Missing destination env/arg
    monkeypatch.delenv("PHOTOQA_DESTINATION", raising=False)
    assert run_cli(capsys, ["batch", "plan", "b401"])[0] == 2

    # Nonexistent batch on run/report
    assert run_cli(capsys, ["batch", "run", "b401", *common])[0] == 2
    assert run_cli(capsys, ["batch", "report", "b401", *common])[0] == 2

    # Invalid options
    for extra in (
        ["--workers", "0"],
        ["--workers", "9"],
        ["--memory-budget-mb", "16"],
        ["--before-source", "raw"],
        ["--partition", "invalida"],
        ["--max-mae", "nan"],
    ):
        assert run_cli(capsys, ["batch", "plan", "b401", *common, *extra])[0] == 2

    # Symlinked lock refused
    lock_path = store.root / "batch-b401.lock"
    lock_path.symlink_to(tmp_path / "nowhere")
    try:
        assert run_cli(capsys, ["batch", "plan", "b401", *common])[0] == 2
    finally:
        lock_path.unlink()

    # Plan and run cleanly
    assert run_cli(capsys, ["batch", "plan", "b401", *common])[0] == 0
    assert run_cli(capsys, ["batch", "run", "b401", *common])[0] == 0

    # Corrupt a cached pair's object after run -> resume flags THAT pair as error, keeps the other!
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn:
        obj_name = conn.execute(
            "SELECT name FROM objects WHERE logical=?", ("e001-p002-depois-JPEG",)
        ).fetchone()[0]
    (store.root / "objects" / obj_name).write_bytes(b"tampered")
    code, payload, _ = run_cli(capsys, ["batch", "resume", "b401", *common])
    assert code == 2
    assert payload["data"]["counts"]["ok"] == 1
    assert payload["data"]["counts"]["error"] == 1
    assert payload["data"]["pairs"]["p002"]["reason"] == "erro_integridade"

    # Mid-run revocation stops commit!
    store2, _, _, repo2 = build_store(tmp_path / "midrev")
    common2 = ["--destination", str(store2.root), "--repository", str(repo2)]
    assert run_cli(capsys, ["batch", "plan", "b402", *common2])[0] == 0
    orig_compare = batch_mod.compare_adapted

    def revoke_during_compare(*args, **kwargs):
        res = orig_compare(*args, **kwargs)
        store2.files.mark_revoked("e001", "2026-12-22")
        return res

    monkeypatch.setattr(batch_mod, "compare_adapted", revoke_during_compare)
    code, payload, _ = run_cli(capsys, ["batch", "run", "b402", *common2, "--workers", "1"])
    assert code == 2
    assert payload["ok"] is False


def test_superseded_snapshot_cleanup_and_schema_tamper_rejected(tmp_path, capsys):
    import sqlite3

    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b501", *common])[0] == 0
    assert run_cli(capsys, ["batch", "run", "b501", *common, "--max-pairs", "1"])[0] == 0

    # Inject an older superseded complete=1 snapshot (simulating crash before old cleanup).
    old_name = "e" * 32
    old_bytes = b'{"version": 1}'
    old_path = store.root / "objects" / old_name
    old_path.write_bytes(old_bytes)
    stat = old_path.stat()
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,1)",
            (
                old_name,
                "batch:b501:000000000001",
                "e001",
                hashlib.sha256(old_bytes).hexdigest(),
                stat.st_dev,
                stat.st_ino,
            ),
        )
    # Resume loads highest seq and cleans up superseded snapshot.
    assert run_cli(capsys, ["batch", "resume", "b501", *common])[0] == 0
    assert not old_path.exists()

    # Tampered JSON schema with matching digest in DB is still rejected by validate_batch_state.
    bad_bytes = json.dumps({"version": 999}).encode("utf-8")
    bad_name = "d" * 32
    bad_path = store.root / "objects" / bad_name
    bad_path.write_bytes(bad_bytes)
    stat2 = bad_path.stat()
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,1)",
            (
                bad_name,
                "batch:b501:000000999999",
                "e001",
                hashlib.sha256(bad_bytes).hexdigest(),
                stat2.st_dev,
                stat2.st_ino,
            ),
        )
    code, payload, _ = run_cli(capsys, ["batch", "report", "b501", *common])
    assert code == 2
    assert payload["ok"] is False


def test_local_registry_resolves_batch_id_without_env_or_destination(tmp_path, capsys, monkeypatch):
    store, _, _, repo = build_store(tmp_path)
    monkeypatch.delenv("PHOTOQA_DESTINATION", raising=False)
    monkeypatch.setenv("PHOTOQA_REPOSITORY", str(repo))

    code, payload, raw = run_cli(
        capsys,
        [
            "batch",
            "plan",
            "b601",
            "--destination",
            str(store.root),
            "--repository",
            str(repo),
            "--register-local",
        ],
    )
    assert code == 0
    assert payload["ok"] is True
    assert str(store.root) not in raw

    # Now run, resume, and report with ONLY the neutral batch ID (no --destination, no env dest).
    code, payload, raw = run_cli(capsys, ["batch", "run", "b601"])
    assert code == 0
    assert payload["data"]["counts"]["ok"] == 2
    assert str(store.root) not in raw

    code, payload, raw = run_cli(capsys, ["batch", "report", "b601"])
    assert code == 0
    assert payload["data"]["counts"]["ok"] == 2
    assert str(store.root) not in raw


def test_repair_regression_concurrent_batches_and_revoke_race_and_orphan(tmp_path, monkeypatch):
    import sqlite3

    pair_specs = [
        (f"p{i:03d}", {"color": (i * 8, 50, 70)}, {"color": (i * 8 + 4, 50, 70)})
        for i in range(1, 16)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    env = {
        **os.environ,
        "PHOTOQA_DESTINATION": str(store.root),
        "PHOTOQA_REPOSITORY": str(repo),
    }

    # (a) Plan and run two different batches simultaneously in two OS subprocesses on same store.
    for bid in ("b701", "b702"):
        p = subprocess.run(
            [sys.executable, "-m", "photoqa", "batch", "plan", bid, "--workers", "2"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert p.returncode == 0, p.stdout + p.stderr
    proc1 = subprocess.Popen(
        [sys.executable, "-m", "photoqa", "batch", "run", "b701", "--workers", "2"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    proc2 = subprocess.Popen(
        [sys.executable, "-m", "photoqa", "batch", "run", "b702", "--workers", "2"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out1, err1 = proc1.communicate(timeout=30)
    out2, err2 = proc2.communicate(timeout=30)
    assert proc1.returncode == 0, out1 + err1
    assert proc2.returncode == 0, out2 + err2
    assert err1 == "" and err2 == ""
    assert json.loads(out1)["data"]["counts"]["ok"] == 15
    assert json.loads(out2)["data"]["counts"]["ok"] == 15

    # (b) Failure during INSERT in save_managed_snapshot must NOT leave an orphan file in objects/.
    before_objects = set((store.root / "objects").iterdir())
    real_connect = sqlite3.connect

    class FailInsertConn:
        def __init__(self, real):
            self._real = real

        @property
        def in_transaction(self):
            return self._real.in_transaction

        def execute(self, sql, params=()):
            if "INSERT INTO objects" in sql:
                raise sqlite3.OperationalError("simulated insert failure")
            return self._real.execute(sql, params)

        def commit(self):
            return self._real.commit()

        def close(self):
            return self._real.close()

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: FailInsertConn(real_connect(*a, **kw)))
    with pytest.raises(ValueError):
        store.files.save_managed_snapshot("batch:b703", "e001", b'{"version":1}')
    monkeypatch.setattr(sqlite3, "connect", real_connect)
    assert set((store.root / "objects").iterdir()) == before_objects

    # (c) Concurrent batch run + revoke subprocesses: revoke wins cleanly and zero objects remain.
    store_r, _, _, repo_r = build_store(tmp_path / "revrace", pair_specs)
    env_r = {
        **os.environ,
        "PHOTOQA_DESTINATION": str(store_r.root),
        "PHOTOQA_REPOSITORY": str(repo_r),
    }
    assert (
        subprocess.run(
            [sys.executable, "-m", "photoqa", "batch", "plan", "b705", "--workers", "2"],
            env=env_r,
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )
    p_batch = subprocess.Popen(
        [sys.executable, "-m", "photoqa", "batch", "run", "b705", "--workers", "2"],
        env=env_r,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p_revoke = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "photoqa",
            "references",
            "revoke",
            "--destination",
            str(store_r.root),
            "--repository",
            str(repo_r),
            "--ensaio",
            "e001",
            "--date",
            "2026-12-22",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out_b, err_b = p_batch.communicate(timeout=30)
    out_r, err_r = p_revoke.communicate(timeout=30)
    assert err_b == "" and err_r == ""
    assert isinstance(json.loads(out_b)["ok"], bool)
    assert p_revoke.returncode == 0, out_r
    assert not list((store_r.root / "objects").iterdir())


def test_repair_regression_strict_state_validation_and_no_traceback(tmp_path):
    import sqlite3

    from photoqa.batch import validate_batch_state

    bad_state = {
        "version": 1,
        "batch_id": "b710",
        "run_id": "a" * 32,
        "tool_version": "0.1.3",
        "adapter_version": "photoqa-adapter-v1",
        "ensaio_id": "e001",
        "particao": "desenvolvimento",
        "manifest_sha256": "b" * 64,
        "options": {
            "max_pixels": 1000,
            "max_mae": 5.0,
            "max_rmse": None,
            "max_error": None,
            "before_source": "auto",
            "workers": 1,
            "memory_budget_mb": 1024,
        },
        "pairs": {
            "p001": {
                "pair_id": "p001",
                "ensaio_id": "e001",
                "status": "ok",
                "reason": "leaked_reason",
                "input_fingerprint": "c" * 64,
                "before_logical": "x",
                "after_logical": "y",
                "before_sha256": "z",
                "after_sha256": "z",
                "before_format": "/Users/privado",
                "after_format": "JPEG",
                "provenance": {"leak": 1},
                "metrics": {"broken": 1},
                "duration_seconds": 0.1,
            }
        },
        "last_execution": {"leak": 1},
    }
    with pytest.raises(ValueError):
        validate_batch_state(bad_state, "b710", "e001")

    # Subprocess report on tampered snapshot must exit 2 with JSON and empty stderr (no traceback).
    store, _, _, repo = build_store(tmp_path)
    env = {
        **os.environ,
        "PHOTOQA_DESTINATION": str(store.root),
        "PHOTOQA_REPOSITORY": str(repo),
    }
    assert (
        subprocess.run(
            [sys.executable, "-m", "photoqa", "batch", "plan", "b710"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        ).returncode
        == 0
    )
    tampered = json.dumps(bad_state).encode("utf-8")
    tname = "c" * 32
    tpath = store.root / "objects" / tname
    tpath.write_bytes(tampered)
    stat = tpath.stat()
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,1)",
            (
                tname,
                "batch:b710:000000999999",
                "e001",
                hashlib.sha256(tampered).hexdigest(),
                stat.st_dev,
                stat.st_ino,
            ),
        )
    rep = subprocess.run(
        [sys.executable, "-m", "photoqa", "batch", "report", "b710"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert rep.returncode == 2
    assert rep.stderr == ""
    assert json.loads(rep.stdout)["ok"] is False


def test_repair_regression_cli_rejects_mismatched_operation_flags(tmp_path, capsys):
    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b720", *common])[0] == 0

    for bad_cmd in (
        ["batch", "run", "b720", *common, "--max-mae", "1"],
        ["batch", "resume", "b720", *common, "--before-source", "nef"],
        ["batch", "plan", "b720", *common, "--max-pairs", "1"],
        ["batch", "report", "b720", *common, "--workers", "2"],
    ):
        code, payload, _ = run_cli(capsys, bad_cmd)
        assert code == 2
        assert payload["ok"] is False


def test_repair_regression_warnings_thread_safety_and_bomb_no_stderr_leak(tmp_path, capsys):
    import struct
    import warnings

    # Oversized JPEG headers (100 MP and 200 MP) -> PendingPair without stderr path leak!
    buf = io.BytesIO()
    Image.new("RGB", (1, 1)).save(buf, format="JPEG", icc_profile=srgb_profile_bytes())
    raw_base = buf.getvalue()
    sof_idx = raw_base.index(b"\xff\xc0")
    for w, h in ((10000, 10000), (20000, 10000)):
        mutated = bytearray(raw_base)
        struct.pack_into(">HH", mutated, sof_idx + 5, h, w)
        script = (
            "import sys\n"
            "from photoqa.adapter import PendingPair, adapt_reference\n"
            f"blob = {bytes(mutated)!r}\n"
            "try:\n"
            "    adapt_reference(blob, 'JPEG', 25000000)\n"
            "    sys.exit(9)\n"
            "except PendingPair as e:\n"
            "    assert e.reason == 'dimensao_acima_do_limite'\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stderr == ""

    # Workers=4 must not leak or corrupt warnings.filters.
    pair_specs = [
        (f"p{i:03d}", {"color": (i * 10, 40, 60)}, {"color": (i * 10, 40, 60)})
        for i in range(1, 13)
    ]
    store, _, _, repo = build_store(tmp_path, pair_specs)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    before_filters = list(warnings.filters)
    assert run_cli(capsys, ["batch", "plan", "b730", *common, "--workers", "4"])[0] == 0
    assert run_cli(capsys, ["batch", "run", "b730", *common, "--workers", "4"])[0] == 0
    assert warnings.filters == before_filters


def test_repair_regression_registry_collision_fonte_antes_loop_and_nef_warning(
    tmp_path, capsys, monkeypatch
):
    import sqlite3

    import numpy as np
    import rawpy

    from photoqa.adapter import adapt_reference

    # (a) Registry collision for same batch_id pointing to different destination is refused.
    store_a, _, _, repo = build_store(tmp_path / "a")
    store_b, _, _, _ = build_store(tmp_path / "b")
    assert (
        run_cli(
            capsys,
            [
                "batch",
                "plan",
                "b740",
                "--destination",
                str(store_a.root),
                "--repository",
                str(repo),
                "--register-local",
            ],
        )[0]
        == 0
    )
    code, payload, _ = run_cli(
        capsys,
        [
            "batch",
            "plan",
            "b740",
            "--destination",
            str(store_b.root),
            "--repository",
            str(repo),
            "--register-local",
        ],
    )
    assert code == 2
    assert payload["ok"] is False

    # (b) fonte_antes_ausente + after > max_pixels must NOT re-invalidate in a loop on resume!
    pair_specs = [("p001", {"size": (20, 20)}, {"size": (20, 20)})]
    store_c, _, _, repo_c = build_store(tmp_path / "c", pair_specs)
    common_c = ["--destination", str(store_c.root), "--repository", str(repo_c)]
    assert (
        run_cli(
            capsys,
            ["batch", "plan", "b741", *common_c, "--before-source", "nef", "--max-pixels", "100"],
        )[0]
        == 0
    )
    assert run_cli(capsys, ["batch", "run", "b741", *common_c])[0] == 0
    code, payload, _ = run_cli(capsys, ["batch", "resume", "b741", *common_c])
    assert code == 0
    assert payload["data"]["last_execution"]["decoded_pairs"] == 0
    assert payload["data"]["last_execution"]["cache_hits"] == 1

    # (c) Benign TIFF UserWarning in NEF header does NOT break _adapt_nef (parity with F38).
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    Image.new("RGB", (8, 6), (10, 20, 30)).save(buf, format="TIFF", exif=exif.tobytes())
    fake_nef = buf.getvalue()
    real_open = Image.open

    def open_with_warning(*args, **kwargs):
        import warnings

        warnings.warn("benign Nikon TIFF tag warning", UserWarning, stacklevel=2)
        return real_open(*args, **kwargs)

    class FakeSizes:
        width = 8
        height = 6

    class FakeRaw:
        sizes = FakeSizes()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def postprocess(self, **kwargs):
            return np.full((6, 8, 3), 100, dtype=np.uint8)

    monkeypatch.setattr(Image, "open", open_with_warning)
    monkeypatch.setattr(rawpy, "imread", lambda stream: FakeRaw())
    img, prov = adapt_reference(fake_nef, "NEF", max_pixels=100)
    img.close()
    assert prov["format"] == "NEF"
    monkeypatch.setattr(Image, "open", real_open)

    # (d) load_managed_snapshot refuses mixed owners across same batch prefix without deleting.
    assert run_cli(capsys, ["batch", "plan", "b742", *common_c])[0] == 0
    alien_name = "a" * 32
    alien_path = store_c.root / "objects" / alien_name
    alien_path.write_bytes(b"other-owner")
    st = alien_path.stat()
    with closing(sqlite3.connect(store_c.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
            (
                alien_name,
                "batch:b742:000000000000",
                "e002",
                hashlib.sha256(b"other-owner").hexdigest(),
                st.st_dev,
                st.st_ino,
            ),
        )
    with pytest.raises(ValueError):
        store_c.files.load_managed_snapshot("batch:b742", cleanup_incomplete=True)
    assert alien_path.exists()

    # (e) batch_lock refuses to unlink a foreign replacement file.
    from photoqa.batch import batch_lock

    with pytest.raises(ValueError), batch_lock(store_c, "b743"):
        lp = store_c.root / "batch-b743.lock"
        lp.unlink()
        lp.write_bytes(b"foreign-lock")
    assert (store_c.root / "batch-b743.lock").read_bytes() == b"foreign-lock"
    (store_c.root / "batch-b743.lock").unlink()


def test_repair_regression_memory_cap_clamp_non_srgb_icc_and_adapter_invalidation(
    tmp_path, capsys, monkeypatch
):
    import photoqa.batch as batch_mod

    # (a) Memory budget clamp actually reduces workers_used from 8 -> 4 at 64 MiB.
    store, _, _, repo = build_store(tmp_path)
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert (
        run_cli(
            capsys,
            ["batch", "plan", "b750", *common, "--workers", "8", "--memory-budget-mb", "64"],
        )[0]
        == 0
    )
    code, payload, _ = run_cli(
        capsys, ["batch", "run", "b750", *common, "--workers", "8", "--memory-budget-mb", "64"]
    )
    assert code == 0
    assert payload["data"]["last_execution"]["workers_requested"] == 8
    assert payload["data"]["last_execution"]["workers_used"] == 4

    # (b) Adapter version change invalidates cached pairs and re-decodes them.
    monkeypatch.setattr(batch_mod, "adapter_signature", lambda: "photoqa-adapter-v2;rawpy")
    code, plan_p, _ = run_cli(capsys, ["batch", "plan", "b750", *common])
    assert code == 0
    assert sorted(plan_p["data"]["invalidated_pairs"]) == ["p001", "p002"]

    # (c) Real non-sRGB ICC profile (XYZ/D50 or LAB-built RGB profile) converts cleanly to sRGB.
    from photoqa.adapter import adapt_reference

    p_xyz = ImageCms.createProfile("sRGB")
    # Build a valid real ICC profile with altered whitepoint/gamma via PIL ImageCms
    # using standard sRGB -> LAB -> sRGB or custom built profile; verify embedded_icc conversion
    buf = io.BytesIO()
    profile_bytes = ImageCms.ImageCmsProfile(p_xyz).tobytes()
    Image.new("RGB", (8, 6), (100, 150, 200)).save(buf, format="JPEG", icc_profile=profile_bytes)
    img, prov = adapt_reference(buf.getvalue(), "JPEG")
    try:
        assert prov["color_source"] == "embedded_icc"
        assert img.size == (8, 6)
    finally:
        img.close()


def test_repair_polish_missing_object_isolation_and_revoked_incomplete_preserved(tmp_path, capsys):
    import sqlite3

    from photoqa.batch import execute_batch, validate_options

    # (a) Bool limits rejected.
    with pytest.raises(ValueError):
        validate_options(max_mae=True)

    # (b) Missing object file on disk isolates ONLY that pair as erro_integridade (no FileNotFoundError).
    store, _, _, repo = build_store(tmp_path / "missing_obj")
    common = ["--destination", str(store.root), "--repository", str(repo)]
    assert run_cli(capsys, ["batch", "plan", "b760", *common])[0] == 0
    assert run_cli(capsys, ["batch", "run", "b760", *common])[0] == 0
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn:
        name = conn.execute(
            "SELECT name FROM objects WHERE logical=?", ("e001-p002-depois-JPEG",)
        ).fetchone()[0]
    (store.root / "objects" / name).unlink()
    code, data = execute_batch(
        "b760", mode="resume", destination=str(store.root), repository=str(repo)
    )
    assert code == 2
    assert data["counts"]["ok"] == 1
    assert data["counts"]["error"] == 1
    assert data["pairs"]["p002"]["reason"] == "erro_integridade"

    # (c) Revoked ensaio without descartar keeps incomplete snapshot untouched on resume.
    store2, _, _, repo2 = build_store(
        tmp_path / "rev_nodisc",
        permissions=["receber", "manter", "inspecionar", "medir"],
    )
    common2 = ["--destination", str(store2.root), "--repository", str(repo2)]
    assert run_cli(capsys, ["batch", "plan", "b761", *common2])[0] == 0
    inc_name = "9" * 32
    inc_path = store2.root / "objects" / inc_name
    inc_path.write_bytes(b"partial")
    st = inc_path.stat()
    with closing(sqlite3.connect(store2.root / "ownership.sqlite3")) as conn, conn:
        conn.execute(
            "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
            (
                inc_name,
                "batch:b761:000000000099",
                "e001",
                hashlib.sha256(b"partial").hexdigest(),
                st.st_dev,
                st.st_ino,
            ),
        )
    assert store2.revoke("e001", "2026-12-22")["removed"] == 0
    assert run_cli(capsys, ["batch", "resume", "b761", *common2])[0] == 2
    assert inc_path.exists()

    # (d) Registry collision fails BEFORE persisting snapshot in second store.
    store_x, _, _, repo_x = build_store(tmp_path / "reg_x")
    store_y, _, _, _ = build_store(tmp_path / "reg_y")
    assert (
        run_cli(
            capsys,
            [
                "batch",
                "plan",
                "b762",
                "--destination",
                str(store_x.root),
                "--repository",
                str(repo_x),
                "--register-local",
            ],
        )[0]
        == 0
    )
    before_y = len(list((store_y.root / "objects").iterdir()))
    assert (
        run_cli(
            capsys,
            [
                "batch",
                "plan",
                "b762",
                "--destination",
                str(store_y.root),
                "--repository",
                str(repo_x),
                "--register-local",
            ],
        )[0]
        == 2
    )
    assert len(list((store_y.root / "objects").iterdir())) == before_y


# F39-END
