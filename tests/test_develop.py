import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import rawpy
from PIL import Image, ImageCms
from PIL.JpegImagePlugin import JpegImageFile

from fotolote import develop, features, groups
from fotolote.color import SRGB
from fotolote.develop import encode, load_linear, run, stats, write_preview

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DARK = [("IMG_0009.jpg", "2026:01:01 12:00:00"), ("IMG_0002.jpg", "2026:01:01 12:00:30")]
BRIGHT = [("DSC_0001.jpg", "2026:01:01 12:02:00"), ("DSC_0007.jpg", "2026:01:01 12:02:30")]
FINALS = {DARK[0][0]: "PRONTAS-1.jpg", BRIGHT[0][0]: "PRONTAS-2.jpg"}
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
VARIANTS = ("neutral", "fixed", "adaptive")


def jpeg(path, gray, capture, icc=False, orientation=None):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "Z 6"
    if orientation:
        exif[274] = orientation
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1})
    extra = {"icc_profile": ICC} if icc else {}
    pixels = np.full((48, 64, 3), gray, dtype=np.uint8)
    pixels[:, 32:] = min(gray + 20, 255)
    Image.fromarray(pixels).save(path, "JPEG", exif=exif, quality=95, subsampling=0, **extra)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def workspace(tmp_path, finals=True, name="entrada", final_gray=120):
    source = tmp_path / name
    source.mkdir()
    (tmp_path / "local").mkdir(exist_ok=True)
    items = []
    for gray, rows in ((60, DARK), (200, BRIGHT)):
        for filename, capture in rows:
            jpeg(source / filename, gray, capture)
            items.append({
                "path": filename, "sha256": sha(source / filename), "kind": "jpeg",
                "camera": "Z 6", "capture": capture, "reference": False,
            })  # fmt: skip
    manifest = {
        "schema": 1, "session": "dev", "items": items,
        "selected": [i["path"] for i in items], "candidates": [],
    }  # fmt: skip
    if finals:
        for photo, final in FINALS.items():
            jpeg(source / final, final_gray, "2026:01:01 13:00:00", icc=True)
            manifest["items"].append({
                "path": final, "sha256": sha(source / final), "kind": "jpeg",
                "camera": "Z 6", "capture": None, "reference": True,
            })  # fmt: skip
            manifest["candidates"].append([photo, final])
    return source, manifest


def save(tmp_path, source, manifest, label="a"):
    mpath = tmp_path / "local" / f"manifesto-{label}.json"
    mpath.write_text(json.dumps(manifest), encoding="utf8")
    gpath = tmp_path / "local" / f"grupos-{label}.json"
    gpath.write_text(json.dumps(groups.build(manifest, source)), encoding="utf8")
    return mpath, gpath


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    mpath, gpath = save(tmp_path, source, manifest)
    return tmp_path, source, manifest, mpath, gpath


def read(folder, name="report.json"):
    return json.loads((folder / name).read_text(encoding="utf8"))


def test_encode_roundtrips_srgb_and_stats():
    linear = np.full((10, 12, 3), 0.18, dtype=np.float32)
    image = encode(linear)
    assert image.mode == "RGB"
    assert image.size == (12, 10)
    assert abs(int(np.asarray(image)[0, 0, 0]) - 118) <= 1
    back = features.decode(np.asarray(image, dtype=np.float32) / 255)
    assert back.mean() == pytest.approx(0.18, abs=0.005)
    mixed = np.zeros((10, 10, 3), dtype=np.float32)
    mixed[:, 5:] = 1.0
    result = stats(encode(mixed))
    assert set(result) == {"l10", "l50", "l90", "clip"}
    assert result["l10"] == 0
    assert result["l90"] == 255
    assert result["clip"] == pytest.approx(50.0, abs=0.01)


def test_write_preview_is_exclusive_srgb_without_exif(tmp_path):
    linear = np.full((20, 30, 3), 0.2, dtype=np.float32)
    target = tmp_path / "0001-x.jpg"
    write_preview(linear, target)
    with Image.open(target) as reopened:
        assert reopened.format == "JPEG"
        assert reopened.size == (30, 20)
        assert reopened.info["icc_profile"] == SRGB.tobytes()
        assert len(reopened.getexif()) == 0
    with pytest.raises(FileExistsError):
        write_preview(linear, target)


def test_load_linear_jpeg_orientation_once_and_linear_values(tmp_path):
    path = tmp_path / "a.jpg"
    jpeg(path, 119, "2026:01:01 12:00:00", orientation=6)
    linear = load_linear(path, "jpeg", 2048)
    assert linear.dtype == np.float32
    assert linear.shape == (64, 48, 3)
    assert linear.mean() == pytest.approx(0.22, abs=0.02)
    small = load_linear(path, "jpeg", 32)
    assert max(small.shape[:2]) <= 32
    assert small.shape[0] > small.shape[1]


def test_load_linear_nef_uses_camera_white_balance_full_size(tmp_path, monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes.raw_height, raw.sizes.raw_width = 300, 200
    raw.postprocess.return_value = np.full((300, 200, 3), 32768, dtype=np.uint16)
    imread = MagicMock(return_value=raw)
    monkeypatch.setattr("fotolote.develop.rawpy.imread", imread)
    path = tmp_path / "a.nef"
    path.write_bytes(b"synthetic")
    linear = load_linear(path, "nef", 64)
    assert str(imread.call_args.args[0]) == str(path)
    kwargs = raw.postprocess.call_args.kwargs
    assert kwargs["use_camera_wb"] is True
    assert kwargs["use_auto_wb"] is False
    assert kwargs["no_auto_bright"] is True
    assert kwargs["output_bps"] == 16
    assert kwargs["gamma"] == (1, 1)
    assert kwargs["output_color"] == rawpy.ColorSpace.sRGB
    assert kwargs["half_size"] is False
    assert linear.dtype == np.float32
    assert max(linear.shape[:2]) <= 64
    assert linear.shape[0] > linear.shape[1]
    assert linear.mean() == pytest.approx(32768 / 65535, abs=0.01)


def test_full_run_writes_previews_report_recipes_and_gallery(lab):
    tmp_path, source, _, mpath, gpath = lab
    out = tmp_path / "local" / "L02"
    summary = run(source, mpath, gpath, out)
    names = sorted(p.name for p in out.iterdir())
    previews = [f"{n:04d}-{v}.jpg" for n in range(1, 5) for v in VARIANTS]
    refs = ["0001-ref.jpg", "0003-ref.jpg"]
    expected = sorted([*previews, *refs, "index.html", "recipes.json", "report.json"])
    assert names == expected
    for name in names:
        assert not any(stem in name for stem in ("IMG_", "DSC_", "PRONTAS"))
        if name.endswith(".jpg"):
            with Image.open(out / name) as image:
                assert image.info["icc_profile"] == SRGB.tobytes()
                assert len(image.getexif()) == 0
                assert image.size == (64, 48)
    report = read(out)
    recipes = read(out, "recipes.json")
    assert report["schema"] == 1
    assert report["session"] == "dev"
    assert report["groups_revision"] == 0
    assert {"rawpy", "pillow"} <= report["engine"].keys()
    assert len(report["constants"]) >= 12
    assert 0.36 in report["constants"].values()  # tone.SUBJECT_TARGET (F22)
    assert [p["index"] for p in report["photos"]] == [1, 2, 3, 4]
    assert [p["path"] for p in report["photos"]] == [
        DARK[0][0],
        DARK[1][0],
        *[b[0] for b in BRIGHT],
    ]
    assert [r["path"] for r in recipes] == [p["path"] for p in report["photos"]]
    for photo, rec in zip(report["photos"], recipes, strict=True):
        assert photo["recipe"] == rec
        assert rec["schema"] == 1
        assert rec["author"] == "automática"
        assert rec["groups_revision"] == 0
        assert {"name", "version"} <= rec["engine"].keys()
        assert photo["group"] == rec["group"]
        assert set(photo["features"]) == {"lit50", "q99", "clip", "dark", "iso"}
        assert set(photo["stats"]) == set(VARIANTS)
    by_path = {r["path"]: r for r in recipes}
    dark, bright = by_path[DARK[0][0]], by_path[BRIGHT[0][0]]
    assert dark["controls"]["exposure_ev"] > 0 > bright["controls"]["exposure_ev"]
    assert dark["source"] == sha(source / DARK[0][0])
    assert dark["group"] != bright["group"]
    assert by_path[DARK[0][0]]["group"] == by_path[DARK[1][0]]["group"]
    with_ref = [p for p in report["photos"] if p["reference"]]
    assert [p["path"] for p in with_ref] == [DARK[0][0], BRIGHT[0][0]]
    for photo in with_ref:
        ref, dist = photo["reference"]["stats"], photo["reference"]["distance"]
        for variant in VARIANTS:
            assert dist[variant] == pytest.approx(
                abs(photo["stats"][variant]["l50"] - ref["l50"]), abs=1e-6
            )
    assert all(p["reference"] is None for p in report["photos"] if p not in with_ref)
    assert [(g["members"]) for g in report["groups"]] == [2, 2]
    for g in report["groups"]:
        for key in ("exposure_ev", "shadows", "highlights"):
            assert set(g[key]) == {"min", "median", "max"}
    assert report["errors"] == {}
    dist = [p["reference"]["distance"] for p in with_ref]

    def closest(name):
        others = [v for v in VARIANTS if v != name]
        return sum(all(d[name] < d[o] for o in others) for d in dist)

    assert summary == report["summary"]
    assert summary["photos"] == 4
    assert summary["errors"] == 0
    assert summary["with_reference"] == 2
    assert summary["review"] == len(report["review"])
    assert all(set(r) == {"path", "reasons"} and r["reasons"] for r in report["review"])
    assert summary["adaptive_closest"] == closest("adaptive")
    assert summary["neutral_closest"] == closest("neutral")
    assert summary["fixed_closest"] == closest("fixed")
    assert set(summary["median_distance"]) == set(VARIANTS)
    for variant in VARIANTS:
        assert summary["median_distance"][variant] == pytest.approx(
            float(np.median([d[variant] for d in dist])), abs=1e-6
        )
    html = (out / "index.html").read_text(encoding="utf8")
    for label in ("Neutra", "Ganho fixo", "Adaptativa", "Referência pronta"):
        assert label in html
    assert "0001-adaptive.jpg" in html
    assert "IMG_" not in html and "PRONTAS" not in html
    json.dumps(summary, allow_nan=False)


def test_recipes_ignore_candidates_and_finals(lab):
    root, source, _, mpath, gpath = lab
    run(source, mpath, gpath, root / "local" / "com")
    plain_source, plain = workspace(root, finals=False, name="sem")
    pm, pg = save(root, plain_source, plain, "plain")
    run(plain_source, pm, pg, root / "local" / "sem")
    with_finals, without = (
        read(root / "local" / "com", "recipes.json"),
        read(root / "local" / "sem", "recipes.json"),
    )
    assert with_finals == without
    report = read(root / "local" / "sem")
    assert all(p["reference"] is None for p in report["photos"])
    assert report["summary"]["with_reference"] == 0
    assert not list((root / "local" / "sem").glob("*-ref.jpg"))
    assert "PRONTAS" not in json.dumps(with_finals)


def test_changed_source_is_an_error_and_the_rest_continue(lab):
    root, source, _, mpath, gpath = lab
    jpeg(source / BRIGHT[1][0], 90, BRIGHT[1][1])
    out = root / "local" / "alt"
    summary = run(source, mpath, gpath, out)
    report = read(out)
    assert report["errors"] == {BRIGHT[1][0]: "fonte alterada"}
    assert summary["errors"] == 1
    assert summary["photos"] == 3
    assert BRIGHT[1][0] not in [p["path"] for p in report["photos"]]
    assert not (out / "0004-neutral.jpg").exists()
    assert len(list(out.glob("*-adaptive.jpg"))) == 3


def test_groups_from_another_manifest_are_rejected(lab):
    root, source, manifest, _, gpath = lab
    other = {**manifest, "session": "outro"}
    opath = root / "local" / "outro.json"
    opath.write_text(json.dumps(other), encoding="utf8")
    with pytest.raises(ValueError):
        run(source, opath, gpath, root / "local" / "x")
    assert not (root / "local" / "x").exists()


def test_existing_destination_fails_before_measuring(lab, monkeypatch):
    root, source, _, mpath, gpath = lab
    target = root / "local" / "ja"
    target.mkdir()

    def boom(*args, **kwargs):
        raise AssertionError("não deve medir")

    monkeypatch.setattr(features, "measure", boom)
    monkeypatch.setattr(develop, "measure", boom, raising=False)
    monkeypatch.setattr(develop, "load_linear", boom)
    with pytest.raises(ValueError):
        run(source, mpath, gpath, target)
    with pytest.raises(ValueError):
        run(source, mpath, gpath, root / "fora")
    assert list(target.iterdir()) == []


def test_sources_are_never_written(lab):
    root, source, _, mpath, gpath = lab
    before = {p.name: sha(p) for p in source.iterdir()}
    mtimes = {p.name: p.stat().st_mtime_ns for p in source.iterdir()}
    run(source, mpath, gpath, root / "local" / "ro")
    assert {p.name: sha(p) for p in source.iterdir()} == before
    assert {p.name: p.stat().st_mtime_ns for p in source.iterdir()} == mtimes
    assert sorted(p.name for p in source.iterdir()) == sorted(before)


def cli(cwd, *args):
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "fotolote.develop", *map(str, args)],
        cwd=cwd, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip


def test_cli_end_to_end_and_generic_error(lab):
    root, source, _, mpath, gpath = lab
    out = root / "local" / "cli"
    result = cli(root, source, mpath, gpath, out, "--size", "64")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert len(result.stdout.strip().splitlines()) == 1
    summary = json.loads(result.stdout)
    assert summary["photos"] == 4
    assert summary["with_reference"] == 2
    text = result.stdout + result.stderr
    assert str(root) not in text
    for name in (*[n for n, _ in DARK + BRIGHT], *FINALS.values()):
        assert name not in text
        assert Path(name).stem not in text
    with Image.open(out / "0001-neutral.jpg") as image:
        assert max(image.size) <= 64
    again = cli(root, source, mpath, gpath, out)
    assert again.returncode == 1
    assert again.stdout == ""
    assert again.stderr.strip() == "Erro: não foi possível concluir a operação."
    assert str(root) not in again.stderr


def test_changed_reference_is_refused_and_the_photo_has_none(lab):
    root, source, _, mpath, gpath = lab
    final = FINALS[DARK[0][0]]
    jpeg(source / final, 30, "2026:01:01 13:00:00", icc=True)
    out = root / "local" / "ref"
    summary = run(source, mpath, gpath, out)
    report = read(out)
    assert report["errors"] == {final: "referência alterada"}
    first = next(p for p in report["photos"] if p["path"] == DARK[0][0])
    assert first["reference"] is None
    assert not (out / "0001-ref.jpg").exists()
    assert (out / "0003-ref.jpg").exists()
    assert summary["with_reference"] == 1
    assert summary["errors"] == 1


def test_linked_reference_and_photo_are_refused(lab):
    root, source, _, mpath, gpath = lab
    final = source / FINALS[BRIGHT[0][0]]
    original = source.parent / "copia.jpg"
    final.rename(original)
    final.symlink_to(original)
    photo = source / BRIGHT[1][0]
    kept = source.parent / "foto.jpg"
    photo.rename(kept)
    photo.symlink_to(kept)
    run(source, mpath, gpath, root / "local" / "lk")
    report = read(root / "local" / "lk")
    assert report["errors"] == {
        BRIGHT[1][0]: "link ignorado",
        FINALS[BRIGHT[0][0]]: "referência alterada",
    }
    assert report["summary"]["photos"] == 3


def test_unsafe_paths_are_item_errors_and_never_read(lab):
    root, source, manifest, _, gpath = lab
    outside = root / "fora.jpg"
    jpeg(outside, 100, "2026:01:01 12:00:00")
    bad = ["../fora.jpg", str(outside), "sub/../../fora.jpg"]
    for name in bad:
        manifest["items"].append({
            "path": name, "sha256": sha(outside), "kind": "jpeg", "camera": "Z 6",
            "capture": None, "reference": False,
        })  # fmt: skip
    doc = json.loads(gpath.read_text(encoding="utf8"))
    manifest["selected"] += bad
    doc["groups"][0]["members"] += bad
    canonical = json.dumps(manifest, sort_keys=True).encode()
    doc["manifest_sha256"] = hashlib.sha256(canonical).hexdigest()
    mpath = root / "local" / "m2.json"
    mpath.write_text(json.dumps(manifest), encoding="utf8")
    gpath2 = root / "local" / "g2.json"
    gpath2.write_text(json.dumps(doc), encoding="utf8")
    run(source, mpath, gpath2, root / "local" / "un")
    report = read(root / "local" / "un")
    assert report["errors"] == dict.fromkeys(bad, "falha de leitura")
    assert report["summary"]["photos"] == 4


def test_pixel_limit_turns_into_read_error(lab, monkeypatch):
    root, source, _, mpath, gpath = lab
    monkeypatch.setattr(develop, "MAX_PIXELS", 100)
    run(source, mpath, gpath, root / "local" / "px")
    report = read(root / "local" / "px")
    assert report["summary"]["photos"] == 0
    assert set(report["errors"]) == {n for n, _ in DARK + BRIGHT}
    assert set(report["errors"].values()) == {"falha de leitura"}
    assert not list((root / "local" / "px").glob("*.jpg"))


def test_nef_pixel_limit(tmp_path, monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes.raw_height, raw.sizes.raw_width = 20, 20
    raw.postprocess.return_value = np.zeros((20, 20, 3), dtype=np.uint16)
    monkeypatch.setattr("fotolote.develop.rawpy.imread", MagicMock(return_value=raw))
    monkeypatch.setattr(develop, "MAX_PIXELS", 100)
    with pytest.raises(ValueError):
        load_linear(tmp_path / "a.nef", "nef", 64)
    raw.postprocess.assert_not_called()


def stage(path, capture, red=240):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "Z 6"
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1})
    pixels = np.full((48, 64, 3), 40, dtype=np.uint8)
    pixels[:10, :12] = [red, 40, 40]
    Image.fromarray(pixels).save(path, "JPEG", exif=exif, quality=95, subsampling=0)


def test_run_protects_saturated_stage_light(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "entrada"
    source.mkdir()
    (tmp_path / "local").mkdir()
    items = []
    for name, capture, red in (
        ("A.jpg", "2026:01:01 12:00:00", 240),
        ("B.jpg", "2026:01:01 12:00:20", 236),
    ):
        stage(source / name, capture, red)
        items.append({
            "path": name, "sha256": sha(source / name), "kind": "jpeg", "camera": "Z 6",
            "capture": capture, "reference": False,
        })  # fmt: skip
    manifest = {
        "schema": 1, "session": "luz", "items": items,
        "selected": [i["path"] for i in items], "candidates": [],
    }  # fmt: skip
    mpath, gpath = save(tmp_path, source, manifest)
    out = tmp_path / "local" / "luz"
    run(source, mpath, gpath, out)
    recipes = read(out, "recipes.json")
    report = read(out)
    assert len(recipes) == 2
    for made, photo in zip(recipes, report["photos"], strict=True):
        assert "ganho reduzido para proteger realces" in made["review"]
        assert made["controls"]["exposure_ev"] < 1.5
        assert photo["stats"]["adaptive"]["clip"] <= photo["stats"]["neutral"]["clip"] + 0.6


def groups_for(tmp_path, source, manifest, label):
    mpath, gpath = save(tmp_path, source, manifest, label)
    return mpath, gpath


def test_finals_in_groups_are_refused_before_anything_is_measured(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    manifest["selected"] += list(FINALS.values())
    mpath, gpath = save(tmp_path, source, manifest)
    doc = json.loads(gpath.read_text(encoding="utf8"))
    assert any(f in g["members"] for g in doc["groups"] for f in FINALS.values())

    def boom(*args, **kwargs):
        raise AssertionError("não deve medir")

    monkeypatch.setattr(features, "measure", boom)
    with pytest.raises(ValueError):
        run(source, mpath, gpath, tmp_path / "local" / "fin")
    assert not (tmp_path / "local" / "fin").exists()


def test_reference_flag_or_unselected_members_are_refused(lab):
    root, source, manifest, _, gpath = lab
    doc = json.loads(gpath.read_text(encoding="utf8"))
    for edit in ("flag", "unselected"):
        other = json.loads(json.dumps(manifest))
        if edit == "flag":
            other["items"][0]["reference"] = True
        else:
            other["selected"].remove(DARK[0][0])
        canonical = json.dumps(other, sort_keys=True).encode()
        mine = {**doc, "manifest_sha256": hashlib.sha256(canonical).hexdigest()}
        mp, gp = root / "local" / f"{edit}-m.json", root / "local" / f"{edit}-g.json"
        mp.write_text(json.dumps(other), encoding="utf8")
        gp.write_text(json.dumps(mine), encoding="utf8")
        with pytest.raises(ValueError):
            run(source, mp, gp, root / "local" / edit)
        assert not (root / "local" / edit).exists()


def test_recipes_do_not_depend_on_the_final_content(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = []
    for gray in (30, 250):
        source, manifest = workspace(tmp_path, name=f"e{gray}", final_gray=gray)
        mpath, gpath = save(tmp_path, source, manifest, str(gray))
        run(source, mpath, gpath, tmp_path / "local" / f"r{gray}")
        recipes = read(tmp_path / "local" / f"r{gray}", "recipes.json")
        seen.append([(r["path"], r["controls"], r["review"]) for r in recipes])
        refs = read(tmp_path / "local" / f"r{gray}")["summary"]["with_reference"]
        assert refs == 2
    assert seen[0] == seen[1]


@pytest.mark.parametrize("size", [0, -1, 1, 63, 8193, 10**9])
def test_size_is_validated_before_creating_the_destination(lab, size):
    root, source, _, mpath, gpath = lab
    with pytest.raises(ValueError):
        run(source, mpath, gpath, root / "local" / "sz", size)
    assert not (root / "local" / "sz").exists()


def test_cli_rejects_bad_size_in_process(lab):
    root, source, _, mpath, gpath = lab
    with pytest.raises(SystemExit) as stopped:
        develop.main(
            [str(source), str(mpath), str(gpath), str(root / "local" / "sz"), "--size", "8"]
        )
    assert stopped.value.code not in (0, None)
    assert not (root / "local" / "sz").exists()


def test_group_median_keeps_highlights_protected_by_fit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "entrada"
    source.mkdir()
    (tmp_path / "local").mkdir()
    items = []
    for name, capture, red in (
        ("A.jpg", "2026:01:01 12:00:00", 240),
        ("B.jpg", "2026:01:01 12:00:20", 40),
    ):
        stage(source / name, capture, red)
        items.append({
            "path": name, "sha256": sha(source / name), "kind": "jpeg", "camera": "Z 6",
            "capture": capture, "reference": False,
        })  # fmt: skip
    manifest = {
        "schema": 1, "session": "grp", "items": items,
        "selected": [i["path"] for i in items], "candidates": [],
    }  # fmt: skip
    doc = groups.build(manifest, source)
    if len(doc["groups"]) == 2:
        doc = groups.edit(doc, "merge", doc["groups"][1]["members"][0])
    assert len(doc["groups"]) == 1
    mpath = tmp_path / "local" / "m.json"
    gpath = tmp_path / "local" / "g.json"
    mpath.write_text(json.dumps(manifest), encoding="utf8")
    gpath.write_text(json.dumps(doc), encoding="utf8")
    run(source, mpath, gpath, tmp_path / "local" / "grp")
    by_path = {r["path"]: r for r in read(tmp_path / "local" / "grp", "recipes.json")}
    assert by_path["A.jpg"]["controls"]["highlights"] >= 0.3
    assert "ganho reduzido para proteger realces" in by_path["A.jpg"]["review"]


def test_source_is_rechecked_right_before_rendering(lab, monkeypatch):
    root, source, _, mpath, gpath = lab
    original = develop.plan

    def plan_then_change(*args, **kwargs):
        result = original(*args, **kwargs)
        jpeg(source / BRIGHT[1][0], 90, BRIGHT[1][1])
        return result

    monkeypatch.setattr(develop, "plan", plan_then_change)
    out = root / "local" / "rc"
    summary = run(source, mpath, gpath, out)
    report = read(out)
    assert report["errors"] == {BRIGHT[1][0]: "fonte alterada"}
    assert summary["photos"] == 3
    assert not list(out.glob("0004-*"))
    assert len(list(out.glob("*-adaptive.jpg"))) == 3
    assert BRIGHT[1][0] not in [r["path"] for r in read(out, "recipes.json")]


def test_summary_counts_ties(tmp_path):
    def ref(neutral, fixed, adaptive):
        return {
            "reference": {"distance": {"neutral": neutral, "fixed": fixed, "adaptive": adaptive}}
        }

    report = {
        "photos": [ref(1, 2, 0.5), ref(1, 1, 3), ref(2, 2, 2), ref(0.5, 2, 1), {"reference": None}],
        "review": [],
        "errors": {},
    }
    summary = develop.summarize(report)
    assert summary["with_reference"] == 4
    assert (summary["adaptive_closest"], summary["neutral_closest"]) == (1, 1)
    assert summary["fixed_closest"] == 0
    assert summary["tied"] == 2
    total = sum(
        summary[k] for k in ("adaptive_closest", "neutral_closest", "fixed_closest", "tied")
    )
    assert total == summary["with_reference"]


def test_reduce_pre_shrinks_large_decodes_in_integer_steps(tmp_path, monkeypatch):
    calls = []
    original = Image.Image.reduce

    def spy(self, factor, *args, **kwargs):
        if self.mode != "F":  # E1-IMAGEM: the linear (float) bands are reduced by Pillow too
            calls.append(factor)
        return original(self, factor, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "reduce", spy)
    monkeypatch.setattr(JpegImageFile, "draft", lambda *args, **kwargs: None)
    big = tmp_path / "big.jpg"
    exif = Image.Exif()
    exif.get_ifd(34665)[40961] = 1
    Image.fromarray(np.full((300, 400, 3), 119, dtype=np.uint8)).save(big, "JPEG", exif=exif)
    out = load_linear(big, "jpeg", 64)
    assert calls == [3]
    assert max(out.shape[:2]) <= 64
    assert out.mean() == pytest.approx(0.1845, abs=0.01)
    calls.clear()
    load_linear(big, "jpeg", 400)
    assert calls == []


# E1-IMAGEM-BEGIN
def _noisy_jpeg(path, width, height, orientation=None):
    rng = np.random.default_rng(9)
    base = np.linspace(30, 220, width)[None, :, None] + rng.normal(0, 20, (height, width, 3))
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "Z 6"
    if orientation:
        exif[274] = orientation
    exif.get_ifd(34665).update({34855: 400, 40961: 1})
    pixels = np.clip(base, 0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(path, "JPEG", exif=exif, quality=90)
    return pixels


def test_e1_load_linear_decodes_a_wide_photo_at_the_scale_it_needs(tmp_path, monkeypatch):
    sizes, real = [], JpegImageFile.draft

    def spy(self, mode, size, *args, **kwargs):
        result = real(self, mode, size, *args, **kwargs)
        sizes.append(self.size)
        return result

    monkeypatch.setattr(JpegImageFile, "draft", spy)
    path = tmp_path / "wide.jpg"
    pixels = _noisy_jpeg(path, 1200, 800)
    linear = load_linear(path, "jpeg", 150)
    assert sizes == [(300, 200)]  # the square box stopped at 600x400
    assert linear.shape == (100, 150, 3) and linear.dtype == np.float32
    reference = features.decode(pixels.astype(np.float32) / 255).mean(axis=(0, 1))
    assert np.abs(linear.mean(axis=(0, 1)) - reference).max() < 0.01


def test_e1_full_size_load_is_exactly_the_decoded_photo(tmp_path):
    path = tmp_path / "full.jpg"
    _noisy_jpeg(path, 96, 64, orientation=6)
    with Image.open(path) as image:
        upright = np.asarray(image.convert("RGB").transpose(Image.Transpose.ROTATE_270))
    expected = features.decode(upright.astype(np.float32) / 255).astype(np.float32)
    got = load_linear(path, "jpeg", 96)
    assert got.dtype == np.float32 and np.array_equal(got, expected)


def test_e1_big_pictures_are_encoded_in_bands_with_the_very_same_bytes(monkeypatch):
    linear = np.random.default_rng(4).random((301, 97, 3), dtype=np.float32) * 1.2 - 0.1
    x = np.clip(linear, 0, 1)
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
    expected = np.rint(srgb * 255).astype(np.uint8)
    assert np.array_equal(np.asarray(encode(linear)), expected)  # small: one band
    monkeypatch.setattr(develop, "ENCODE_MIN_PIXELS", 1)
    monkeypatch.setattr(develop, "ENCODE_ROWS", 16)
    bands = []
    real = develop._encode_band
    monkeypatch.setattr(develop, "_encode_band", lambda a, o: (bands.append(1), real(a, o)))
    assert np.array_equal(np.asarray(encode(linear)), expected)
    assert len(bands) == 19


# E1-IMAGEM-END
