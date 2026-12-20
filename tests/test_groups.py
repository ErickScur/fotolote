import copy
import hashlib
import json
import math
import os

import numpy as np
import pytest
from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from fotolote import groups
from fotolote.groups import (
    CHROMA_SCALE,
    EV_SCALE,
    GAP_SECONDS,
    LUMA_SCALE,
    build,
    distance,
    edit,
    order,
    propose,
    representatives,
    save,
    score,
)
from fotolote.inventory import write_exclusive


def feat(ev=None, q50=0.2, chroma=(0.0, 0.0), flash=None, subsec=None):
    return {"scene_ev": ev, "q50": q50, "chroma": list(chroma), "flash": flash, "subsec": subsec}


def item(path, capture="2026:01:01 12:00:00", camera="Z 6"):
    return {"path": path, "camera": camera, "capture": capture, "kind": "jpeg"}


def at(seconds, base=12 * 3600):
    s = base + seconds
    return f"2026:01:01 {s // 3600:02}:{s % 3600 // 60:02}:{s % 60:02}"


def run(rows, **extra):
    """rows: [(path, seconds, feature)]; returns (streams, boundaries, exceptions)."""
    items = [item(p, at(s)) for p, s, _ in rows]
    features = {p: f for p, _, f in rows}
    streams = order(items, features)
    by_path = {i["path"]: i for i in items}
    boundaries, exceptions = [], {}
    for stream in streams:
        b, e = propose(stream, by_path, features)
        boundaries += b
        exceptions |= e
    return streams, boundaries, exceptions


def test_constants():
    assert (GAP_SECONDS, EV_SCALE, CHROMA_SCALE, LUMA_SCALE) == (1800, 1.5, 0.25, 2.0)


def test_distance_scales():
    assert distance(feat(ev=5), feat(ev=6.5)) == pytest.approx(1.0)
    assert distance(feat(ev=5), feat(ev=5, chroma=(0.25, 0))) == pytest.approx(1.0)
    assert distance(feat(ev=5), feat(ev=5, chroma=(0.15, 0.2))) == pytest.approx(1.0)
    assert distance(feat(ev=None, q50=0.1), feat(ev=None, q50=0.4)) == pytest.approx(1.0)
    # scene_ev only when BOTH frames have it; otherwise log2(q50) on both with LUMA_SCALE
    assert distance(feat(ev=5, q50=0.1), feat(ev=None, q50=0.4)) == pytest.approx(1.0)
    assert distance(feat(ev=5), feat(ev=5)) == 0


def test_order_by_time_then_subsec_not_name():
    items = [
        item("a.jpg", at(30)),
        item("b.jpg", at(0)),
        item("c.jpg", at(0)),
        item("d.jpg", at(10)),
    ]
    features = {
        "a.jpg": feat(),
        "b.jpg": feat(subsec="90"),
        "c.jpg": feat(subsec="05"),
        "d.jpg": feat(),
    }
    (stream,) = order(items, features)
    assert stream["order"] == ["c.jpg", "b.jpg", "d.jpg", "a.jpg"]
    assert stream["confidence"] == "normal"
    assert stream["camera"] == "Z 6"


def test_order_ties_use_nfc_casefold_path():
    items = [item("B.jpg"), item("a.jpg"), item("Ã.jpg")]
    features = {i["path"]: feat() for i in items}
    (stream,) = order(items, features)
    assert stream["order"] == ["a.jpg", "B.jpg", "Ã.jpg"]


def test_two_clocks_never_mix():
    items = [item("z1.jpg", at(0), "Z 9"), item("a1.jpg", at(5000), "Z 6"), item("z2.jpg", at(60), "Z 9"),
             item("a2.jpg", at(5030), "Z 6"), item("n.jpg", at(10), "")]  # fmt: skip
    streams = order(items, {i["path"]: feat() for i in items})
    assert [s["camera"] for s in streams] == ["Z 6", "Z 9", "desconhecida"]
    assert streams[0]["order"] == ["a1.jpg", "a2.jpg"]
    assert streams[1]["order"] == ["z1.jpg", "z2.jpg"]
    assert streams[2]["order"] == ["n.jpg"]


def test_missing_capture_goes_last_with_low_confidence():
    items = [item("b.jpg", None), item("x.jpg", at(5)), item("a.jpg", None), item("y.jpg", at(0))]
    streams = order(items, {i["path"]: feat() for i in items})
    assert streams[0]["order"] == ["y.jpg", "x.jpg", "a.jpg", "b.jpg"]
    assert streams[0]["confidence"] == "baixa"
    boundaries, _ = propose(
        streams[0], {i["path"]: i for i in items}, {i["path"]: feat() for i in items}
    )
    assert boundaries == ["y.jpg"]


def test_flash_isolated_is_exception_without_boundary():
    evs = [5, 5, 8, 5, 5]
    rows = [(f"p{n}.jpg", n * 10, feat(ev=ev, flash=(n == 2) or None)) for n, ev in enumerate(evs)]
    _, boundaries, exceptions = run(rows)
    assert boundaries == ["p0.jpg"]
    assert exceptions == {"p2.jpg": "flash isolado"}
    rows[2] = ("p2.jpg", 20, feat(ev=8, flash=False))
    assert run(rows)[2] == {"p2.jpg": "quadro isolado"}
    rows[2] = ("p2.jpg", 20, feat(ev=8))
    assert run(rows)[2] == {"p2.jpg": "quadro isolado"}


@pytest.mark.parametrize(
    "later",
    [feat(ev=8), feat(ev=5, chroma=(0.5, 0.0)), feat(ev=None, q50=0.02)],
    ids=["brightness", "color-only", "no-ev"],
)
def test_permanent_light_change_is_boundary(later):
    first = feat(ev=None, q50=0.2) if later["scene_ev"] is None else feat(ev=5)
    rows = [(f"p{n}.jpg", n * 10, first if n < 3 else later) for n in range(6)]
    _, boundaries, exceptions = run(rows)
    assert boundaries == ["p0.jpg", "p3.jpg"]
    assert exceptions == {}


def test_last_frame_different_is_boundary_not_exception():
    rows = [("a.jpg", 0, feat(ev=5)), ("b.jpg", 10, feat(ev=5)), ("c.jpg", 20, feat(ev=9))]
    _, boundaries, exceptions = run(rows)
    assert boundaries == ["a.jpg", "c.jpg"]
    assert exceptions == {}


def test_long_gap_is_boundary_only_above_thirty_minutes():
    same = feat(ev=5)
    rows = [("a.jpg", 0, same), ("b.jpg", 600, same), ("c.jpg", 600 + 1800, same)]
    assert run(rows)[1] == ["a.jpg"]
    rows[2] = ("c.jpg", 600 + 1801, same)
    assert run(rows)[1] == ["a.jpg", "c.jpg"]


def test_misleading_names_do_not_group():
    same = feat(ev=5)
    rows = [("IMG_0001.jpg", 0, same), ("DSC_0002.jpg", 10, same), ("X_9999.jpg", 20, same)]
    streams, boundaries, _ = run(rows)
    assert boundaries == ["IMG_0001.jpg"]
    assert streams[0]["order"] == ["IMG_0001.jpg", "DSC_0002.jpg", "X_9999.jpg"]
    rows = [
        ("IMG_0001.jpg", 0, same),
        ("IMG_0002.jpg", 10, feat(ev=9)),
        ("IMG_0003.jpg", 20, feat(ev=9)),
    ]
    assert run(rows)[1] == ["IMG_0001.jpg", "IMG_0002.jpg"]


def test_representatives_typical_and_extremes():
    evs = [4, 5, 6, 6, 6, 7, 8]
    members = [f"p{n}.jpg" for n in range(7)]
    features = {p: feat(ev=ev) for p, ev in zip(members, evs, strict=True)}
    rep = representatives(members, {}, features)
    assert rep["typical"] == "p2.jpg"
    assert rep["extremes"] == {"dark": "p0.jpg", "bright": "p6.jpg"}
    assert rep["spread"] == {"q10": pytest.approx(4.6), "q50": 6, "q90": pytest.approx(7.4)}
    assert all(v == round(v, 4) for v in rep["spread"].values())


def test_extremes_are_min_and_max_brightness_of_non_exceptional_members():
    members = ["p0.jpg", "p1.jpg"]
    features = {p: feat(ev=ev) for p, ev in zip(members, [5, 6], strict=True)}
    assert representatives(members, {}, features)["extremes"] == {}
    members = ["p0.jpg", "p1.jpg", "p2.jpg"]
    features = {p: feat(ev=ev) for p, ev in zip(members, [5, 6, 7], strict=True)}
    assert representatives(members, {}, features)["extremes"] == {
        "dark": "p0.jpg",
        "bright": "p2.jpg",
    }
    members = ["p0.jpg", "p1.jpg", "p2.jpg", "p3.jpg"]
    features = {p: feat(ev=ev) for p, ev in zip(members, [5, 9, 10, 0], strict=True)}
    rep = representatives(members, {"p3.jpg": "quadro isolado"}, features)
    assert rep["typical"] == "p1.jpg"
    assert rep["extremes"] == {"dark": "p0.jpg", "bright": "p2.jpg"}


def test_representatives_without_ev_uses_luminance():
    members = ["p0.jpg", "p1.jpg", "p2.jpg"]
    features = {p: feat(q50=q) for p, q in zip(members, [0.1, 0.2, 0.4], strict=True)}
    assert representatives(members, {}, features)["typical"] == "p1.jpg"


# --- documents built from synthetic JPEGs ---------------------------------------------------


def srgb8(linear):
    return round(
        255 * (12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055)
    )


def jpeg(path, gray, capture, time=0.01, *, srgb=True, make="Z 6"):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", make
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 100, 33434: time, 33437: 4.0, 37385: 0})
    if srgb:
        sub[40961] = 1
    Image.fromarray(np.full((48, 64, 3), gray, dtype=np.uint8)).save(
        path, "JPEG", exif=exif, quality=95, subsampling=0
    )


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_for(source, rows):
    """rows: [(name, capture)] already written under source."""
    items = [
        {"path": n, "sha256": sha(source / n), "kind": "jpeg", "camera": "Z 6", "capture": c,
         "reference": False}
        for n, c in rows
    ]  # fmt: skip
    return {"schema": 1, "session": "s", "items": items, "selected": sorted(n for n, _ in rows)}


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "entrada"
    source.mkdir()
    dark = [("IMG_0009.jpg", "2026:01:01 12:00:00"), ("IMG_0002.jpg", "2026:01:01 12:00:30"),
            ("IMG_0005.jpg", "2026:01:01 12:01:00")]  # fmt: skip
    bright = [("DSC_0001.jpg", "2026:01:01 12:02:00"), ("DSC_0007.jpg", "2026:01:01 12:02:30"),
              ("DSC_0004.jpg", "2026:01:01 12:03:00")]  # fmt: skip
    for name, capture in dark:
        jpeg(source / name, 60, capture)
    for name, capture in bright:
        jpeg(source / name, 200, capture)
    return source, manifest_for(source, dark + bright), [n for n, _ in dark + bright]


def test_build_document_v1(session):
    source, manifest, names = session
    before = {n: sha(source / n) for n in names}
    doc = build(manifest, source)
    assert {n: sha(source / n) for n in names} == before
    assert doc["schema"] == 1
    assert doc["session"] == "s"
    assert (
        doc["manifest_sha256"]
        == hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    )
    assert doc["revision"] == 0
    assert doc["edits"] == []
    assert doc["errors"] == {}
    assert doc["policy"] == {
        "shared": ["wb", "textura", "vibração", "nitidez", "ruído"],
        "individual": ["exposição", "pretos"],
    }
    (stream,) = doc["streams"]
    assert stream["order"] == [names[0], names[1], names[2], names[3], names[4], names[5]]
    assert doc["boundaries"] == doc["auto"]["boundaries"] == [names[0], names[3]]
    assert doc["auto"]["exceptions"] == {}
    assert set(doc["features"]) == set(names)
    g0, g1 = doc["groups"]
    assert g0["members"] == names[:3]
    assert g1["members"] == names[3:]
    assert g0["id"] == "g" + hashlib.sha256(json.dumps(["s", names[0]]).encode()).hexdigest()[:8]
    assert g0["stream"] == 0
    assert g0["typical"] in g0["members"]
    assert g0["extremes"] == {}
    assert g0["exceptions"] == {}
    assert g0["confidence"] == "normal"
    json.dumps(doc)


def test_same_light_with_different_camera_exposures_is_one_group(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "entrada"
    source.mkdir()
    rows = []
    for n, (time, linear) in enumerate([(1 / 200, 0.05), (1 / 100, 0.1), (1 / 50, 0.2)]):
        name = f"IMG_550{7 + n}.jpg"
        capture = f"2026:01:01 12:00:{n * 10:02}"
        jpeg(source / name, srgb8(linear), capture, time)
        rows.append((name, capture))
    doc = build(manifest_for(source, rows), source)
    (group,) = doc["groups"]
    assert len(group["members"]) == 3
    assert "exposição" in doc["policy"]["individual"]
    evs = [doc["features"][n]["scene_ev"] for n, _ in rows]
    assert max(evs) - min(evs) < 0.5
    assert not any("ev" in k.lower() or "exposure" in k.lower() for k in group)


def test_build_errors_for_altered_source_and_unknown_color(session):
    source, manifest, names = session
    jpeg(source / names[1], 120, "2026:01:01 12:00:30")  # changed after the manifest
    jpeg(source / names[4], 200, "2026:01:01 12:02:30", srgb=False)
    manifest = {**manifest, "items": [dict(i) for i in manifest["items"]]}
    manifest["items"][4]["sha256"] = sha(source / names[4])
    before = {n: sha(source / n) for n in names}
    doc = build(manifest, source)
    assert {n: sha(source / n) for n in names} == before
    assert doc["errors"] == {names[1]: "fonte alterada", names[4]: "falha de leitura"}
    members = [m for g in doc["groups"] for m in g["members"]]
    assert sorted(members) == sorted(set(names) - {names[1], names[4]})
    assert not set(doc["errors"]) & {p for s in doc["streams"] for p in s["order"]}


def test_build_symlink_is_ignored(session):
    source, manifest, names = session
    target = source / names[2]
    hidden = source.parent / "real.jpg"
    target.rename(hidden)
    try:
        target.symlink_to(hidden)
    except OSError:
        pytest.skip("symlink indisponível")
    doc = build(manifest, source)
    assert doc["errors"] == {names[2]: "link ignorado"}
    assert names[2] not in [p for s in doc["streams"] for p in s["order"]]


def test_build_rejects_wrong_schema(session):
    source, manifest, _ = session
    with pytest.raises(ValueError):
        build({**manifest, "schema": 2}, source)


def test_edit_split_merge_round_trip_without_mutation(session):
    source, manifest, names = session
    doc = build(manifest, source)
    original = copy.deepcopy(doc)
    split = edit(doc, "split", names[1])
    assert doc == original
    assert sorted(split["boundaries"]) == sorted([names[0], names[1], names[3]])
    assert [g["members"] for g in split["groups"]] == [[names[0]], names[1:3], names[3:]]
    assert split["revision"] == 1
    assert split["edits"] == [{"op": "split", "at": names[1], "author": "humana"}]
    assert split["auto"] == doc["auto"]
    merged = edit(split, "merge", names[1])
    assert sorted(merged["boundaries"]) == sorted(doc["boundaries"])
    assert [g["members"] for g in merged["groups"]] == [g["members"] for g in doc["groups"]]
    assert merged["revision"] == 2
    assert [e["op"] for e in merged["edits"]] == ["split", "merge"]
    assert merged["auto"] == doc["auto"]
    joined = edit(doc, "merge", names[3])
    assert [g["members"] for g in joined["groups"]] == [names]
    assert split["revision"] == 1


def test_edit_invalid_raises(session):
    source, manifest, names = session
    doc = build(manifest, source)
    invalid = [
        ("split", names[0]),  # first member of a group
        ("split", names[3]),
        ("split", "ausente.jpg"),
        ("merge", names[1]),  # not a group start
        ("merge", names[0]),  # first of its sequence
        ("merge", "ausente.jpg"),
        ("rename", names[1]),
    ]
    for op, target in invalid:
        with pytest.raises(ValueError):
            edit(doc, op, target)


def test_score_counts_and_minutes(session):
    source, manifest, names = session
    doc = build(manifest, source)
    assert score(doc, {"boundaries": [names[3]], "minutes": 12}) == {
        "matched": 1, "missed": 0, "extra": 0, "minutes": 12,
    }  # fmt: skip
    assert score(doc, {"boundaries": [names[3], names[1]]}) == {
        "matched": 1, "missed": 1, "extra": 0, "minutes": None,
    }  # fmt: skip
    assert score(doc, {"boundaries": []}) == {
        "matched": 0, "missed": 0, "extra": 1, "minutes": None,
    }  # fmt: skip
    first = score(doc, {"boundaries": [names[0], names[3]]})
    assert (first["matched"], first["missed"], first["extra"]) == (1, 0, 0)
    with pytest.raises(ValueError):
        score(doc, {"boundaries": ["desconhecida.jpg"]})


def test_save_exclusive_private_json(session, tmp_path):
    source, manifest, _ = session
    doc = build(manifest, source)
    target = tmp_path / "local" / "grupos.json"
    save(doc, source, target)
    assert json.loads(target.read_text(encoding="utf8")) == doc
    kept = target.read_bytes()
    with pytest.raises(ValueError):
        save({**doc, "revision": 9}, source, target)
    assert target.read_bytes() == kept
    assert not [p for p in target.parent.iterdir() if p != target]
    for bad in (tmp_path / "fora.json", tmp_path / "local" / "g.txt", source / "g.json"):
        with pytest.raises(ValueError):
            save(doc, source, bad)
        assert not bad.exists()
    assert os.path.exists(target)


def test_module_exposes_pure_api():
    assert callable(groups.brightness)
    assert groups.brightness(feat(ev=3.0)) == 3.0
    assert groups.brightness(feat(q50=0.25)) == pytest.approx(-2.0)
    assert groups.brightness(feat(q50=0.0)) == pytest.approx(np.log2(1e-4))


def test_write_exclusive_never_overwrites_nor_leaves_temporaries(tmp_path):
    target = tmp_path / "novo" / "a.json"
    write_exclusive(target, "um")
    assert target.read_text(encoding="utf8") == "um"
    with pytest.raises(FileExistsError):
        write_exclusive(target, "dois")
    assert target.read_text(encoding="utf8") == "um"
    assert list(target.parent.iterdir()) == [target]


def test_mixed_ev_frames_of_same_light_stay_in_one_group():
    rows = [
        ("a.jpg", 0, feat(ev=5.0, q50=0.2)),
        ("b.jpg", 10, feat(ev=None, q50=0.2)),
        ("c.jpg", 20, feat(ev=5.0, q50=0.2)),
    ]
    _, boundaries, exceptions = run(rows)
    assert boundaries == ["a.jpg"]
    assert exceptions == {}


def test_representatives_use_luminance_for_everyone_when_any_ev_is_missing():
    members = ["p0.jpg", "p1.jpg", "p2.jpg"]
    rows = [feat(ev=9.0, q50=0.1), feat(ev=None, q50=0.2), feat(ev=-9.0, q50=0.4)]
    features = dict(zip(members, rows, strict=True))
    rep = representatives(members, {}, features)
    assert rep["typical"] == "p1.jpg"
    assert rep["spread"]["q50"] == pytest.approx(math.log2(0.2), abs=1e-3)
    assert rep["extremes"] == {"dark": "p0.jpg", "bright": "p2.jpg"}


def test_extremes_identical_brightness_different_chroma_has_no_duplicate():
    members = ["p0.jpg", "p1.jpg", "p2.jpg"]
    rows = [feat(ev=5), feat(ev=5, chroma=(0.5, 0)), feat(ev=5)]
    rep = representatives(members, {}, dict(zip(members, rows, strict=True)))
    assert rep["typical"] == "p0.jpg"
    assert rep["extremes"] == {"dark": "p1.jpg"}


def test_gradual_ramp_does_not_split_because_the_anchor_follows_the_ramp():
    """Documents anchor drift: the anchor is the last accepted frame, so slow change is followed."""
    rows = [(f"p{n}.jpg", n * 10, feat(ev=0.9 * n)) for n in range(6)]
    _, boundaries, exceptions = run(rows)
    assert boundaries == ["p0.jpg"]
    assert exceptions == {}


@pytest.mark.parametrize("minutes", ["12", True, float("nan"), float("inf"), [1]])
def test_score_rejects_invalid_minutes(session, minutes):
    source, manifest, _ = session
    doc = build(manifest, source)
    with pytest.raises(ValueError):
        score(doc, {"boundaries": [], "minutes": minutes})
    assert score(doc, {"boundaries": [], "minutes": 1.5})["minutes"] == 1.5


def test_zero_over_zero_exposure_keeps_document_json_strict(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "entrada"
    source.mkdir()
    jpeg(source / "a.jpg", 100, "2026:01:01 12:00:00", IFDRational(0, 0))
    doc = build(manifest_for(source, [("a.jpg", "2026:01:01 12:00:00")]), source)
    assert doc["features"]["a.jpg"]["scene_ev"] is None
    assert doc["features"]["a.jpg"]["time"] is None
    json.dumps(doc, allow_nan=False)


def test_build_rejects_duplicate_selected_and_duplicate_items(session):
    source, manifest, names = session
    with pytest.raises(ValueError):
        build({**manifest, "selected": [*manifest["selected"], names[0]]}, source)
    with pytest.raises(ValueError):
        build({**manifest, "items": [*manifest["items"], manifest["items"][0]]}, source)
