import copy
import hashlib
import json
import math
import os

import light_sequences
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


# F31-BEGIN ------------------------------------------------------------------------------------


PROPOSE_DIGEST = "cab4c3a5c9b1ab2e1b1f8e28628a3ce97c1ec8750f2d8025ca7be82f9b9740d1"


def tables(seeds):
    return light_sequences.compare(seeds)


@pytest.fixture(scope="module")
def proof_table():
    return tables(light_sequences.PROOF_SEEDS)


def test_current_proposal_is_locked():
    """F31 keeps `propose` as it was: digest of its result on the development sequences."""
    result = []
    for condition in light_sequences.CONDITIONS:
        items, features, _, _ = light_sequences.sequence(condition, 3)
        by_path = {i["path"]: i for i in items}
        for stream in order(items, features):
            result.append(propose(stream, by_path, features))
    assert hashlib.sha256(json.dumps(result).encode()).hexdigest() == PROPOSE_DIGEST


def test_build_still_uses_the_current_proposal(session, monkeypatch):
    source, manifest, _ = session
    expected = build(manifest, source)

    def boom(*args):
        raise AssertionError("a regra nova não é o padrão")

    monkeypatch.setattr(groups, "propose_persistent", boom)
    monkeypatch.setattr(groups, "propose_broad", boom)
    monkeypatch.setattr(groups, "join_similar", boom)
    assert build(manifest, source) == expected


def test_sequences_are_deterministic_and_complete():
    for condition in light_sequences.CONDITIONS:
        first = light_sequences.sequence(condition, 5)
        assert first == light_sequences.sequence(condition, 5)
        items, features, truth, light = first
        assert set(features) == {i["path"] for i in items} == set(light)
        assert truth <= set(features)
    assert not set(light_sequences.DEV_SEEDS) & set(light_sequences.PROOF_SEEDS)


NEW_RULES = ["propose_persistent", "propose_broad"]


def apply_rule(name, rows):
    items = [item(p, at(s) if s is not None else None) for p, s, _ in rows]
    features = {p: f for p, _, f in rows}
    by_path = {i["path"]: i for i in items}
    boundaries, exceptions = [], {}
    for stream in order(items, features):
        b, e = getattr(groups, name)(stream, by_path, features)
        boundaries += b
        exceptions |= e
    return boundaries, exceptions


@pytest.mark.parametrize("name", NEW_RULES)
def test_new_rules_basic_cases(name):
    rule = getattr(groups, name)
    assert rule({"order": []}, {}, {}) == ([], {})
    assert apply_rule(name, [("a.jpg", 0, feat(ev=5))]) == (["a.jpg"], {})
    same = feat(ev=5)
    jump = [(f"p{n}.jpg", n * 10, same if n < 6 else feat(ev=9)) for n in range(12)]
    assert apply_rule(name, jump) == (["p0.jpg", "p6.jpg"], {})
    colour = [(f"p{n}.jpg", n * 10, same if n < 6 else feat(ev=5, chroma=(0.6, 0)))
              for n in range(12)]  # fmt: skip
    assert apply_rule(name, colour)[0] == ["p0.jpg", "p6.jpg"]
    pause = [("a.jpg", 0, same), ("b.jpg", 600, same), ("c.jpg", 600 + 1801, same)]
    assert apply_rule(name, pause)[0] == ["a.jpg", "c.jpg"]
    last = [("a.jpg", 0, same), ("b.jpg", 10, same), ("c.jpg", 20, feat(ev=9))]
    assert apply_rule(name, last)[0] == ["a.jpg", "c.jpg"]


@pytest.mark.parametrize("name", NEW_RULES)
@pytest.mark.parametrize("length", [1, 2])
def test_new_rules_absorb_short_excursions_and_flash(name, length):
    rows = []
    for n in range(14):
        odd = 6 <= n < 6 + length
        rows.append((f"p{n:02}.jpg", n * 10, feat(ev=8 if odd else 5, flash=odd or None)))
    boundaries, exceptions = apply_rule(name, rows)
    assert boundaries == ["p00.jpg"]
    assert exceptions == {f"p{6 + n:02}.jpg": "flash isolado" for n in range(length)}


@pytest.mark.parametrize("name", NEW_RULES)
def test_new_rules_without_time_bridge_no_more_than_the_current_one(name):
    rows = [(f"p{n:02}.jpg", None, feat(ev=8 if n in (6, 7) else 5)) for n in range(14)]
    assert apply_rule(name, rows)[0] == ["p00.jpg", "p06.jpg", "p08.jpg"]
    rows = [(f"p{n:02}.jpg", None, feat(ev=8 if n == 6 else 5)) for n in range(14)]
    assert apply_rule(name, rows) == (["p00.jpg"], {"p06.jpg": "quadro isolado"})


@pytest.mark.parametrize("name", NEW_RULES)
@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_new_rules_tolerate_non_finite_measures(name, bad):
    rows = [(f"p{n}.jpg", n * 10, feat(ev=5)) for n in range(8)]
    rows[0] = ("p0.jpg", 0, feat(ev=bad))
    rows[4] = ("p4.jpg", 40, feat(ev=5, chroma=(bad, 0)))
    boundaries, exceptions = apply_rule(name, rows)
    assert boundaries == ["p0.jpg"]
    assert set(exceptions) == {"p4.jpg"}  # a group start is never an exception


def grp(name, members, camera="Z 6", fixed=False):
    return {"id": name, "members": list(members), "camera": camera, "fixed_start": fixed}


def scene(*blocks, cameras=None, times=None):
    """blocks: lists of features; returns (groups, items_by_path, features)."""
    current, by_path, features, second = [], {}, {}, 0
    for g, block in enumerate(blocks):
        camera = cameras[g] if cameras else "Z 6"
        second = times[g] if times else second
        members = []
        for f in block:
            path = f"m{len(features):03}.jpg"
            by_path[path] = item(path, at(second), camera)
            features[path] = f
            members.append(path)
            second += 10
        current.append(grp(f"G{g}", members, camera))
    return current, by_path, features


def joined(current, by_path, features, **kw):
    return [u["ids"] for u in groups.join_similar(current, by_path, features, **kw)]


A, B = feat(ev=5), feat(ev=8)


def test_join_neighbours_of_the_same_light():
    data = scene([A] * 4, [feat(ev=5.3)] * 3, [B] * 4)
    (union,) = groups.join_similar(*data)
    assert union["ids"] == ["G0", "G1"]
    assert union["members"] == data[0][0]["members"] + data[0][1]["members"]
    assert union["reason"] == "Mesma luz em grupos vizinhos"
    assert union["typical"] in union["members"]
    assert set(union["spread"]) == {"q10", "q50", "q90"}
    assert isinstance(union["extremes"], dict)


def test_join_never_divides_and_answers_empty_for_little_input():
    assert groups.join_similar([], {}, {}) == []
    assert groups.join_similar(*scene([A])) == []
    assert groups.join_similar(*scene([A, B, A])) == []


@pytest.mark.parametrize(
    "middle", [[feat(ev=8, flash=True)], [feat(ev=8, flash=True)] * 3, [B]], ids=["1", "3", "um"]
)
def test_join_bridges_flash_or_single_frame_between_the_same_light(middle):
    (union,) = groups.join_similar(*scene([A] * 5, middle, [A] * 5))
    assert union["ids"] == ["G0", "G1", "G2"]
    assert union["reason"] == "Flash ou foto solta no meio da mesma luz"
    assert union["typical"] not in [] + union["members"][5 : 5 + len(middle)]


def test_join_keeps_a_sustained_change():
    assert joined(*scene([A] * 5, [B] * 2, [A] * 5)) == []
    assert joined(*scene([A] * 5, [B] * 9, [A] * 5)) == []


def test_join_respects_manual_splits_long_pause_camera_and_missing_time():
    current, by_path, features = scene([A] * 3, [A] * 3)
    current[1]["fixed_start"] = True
    assert joined(current, by_path, features) == []
    current, by_path, features = scene([A] * 3, [feat(ev=8, flash=True)], [A] * 3)
    current[2]["fixed_start"] = True
    assert joined(current, by_path, features) == []
    assert joined(*scene([A] * 3, [A] * 3, times=[0, 30 + 1801])) == []
    assert joined(*scene([A] * 3, [A] * 3, cameras=["Z 6", "Z 9"], times=[0, 100])) == []
    current, by_path, features = scene([A] * 3, [A] * 3)
    by_path[current[1]["members"][0]]["capture"] = None
    assert joined(current, by_path, features) == []


@pytest.mark.parametrize("broken", [None, feat(ev=float("nan"))], ids=["sem-medida", "nan"])
def test_join_unmeasured_member_is_a_barrier(broken):
    current, by_path, features = scene([A] * 3, [A] * 3, [A] * 3, [A] * 3)
    path = current[1]["members"][1]
    if broken is None:
        del features[path]
    else:
        features[path] = broken
    assert joined(current, by_path, features) == [["G2", "G3"]]


def test_join_requires_a_compatible_subject_and_backlight():
    def with_subject(subject, backlight=0.0):
        return {**feat(ev=5), "subject": subject, "backlight": backlight}

    near = scene([with_subject(0.2)] * 4, [with_subject(0.25)] * 4)
    assert joined(*near) == [["G0", "G1"]]
    assert joined(*scene([with_subject(0.2)] * 4, [with_subject(0.05)] * 4)) == []
    assert joined(*scene([with_subject(0.2)] * 4, [with_subject(0.2, 0.5)] * 4)) == []


def test_join_does_not_chain_the_dusk():
    blocks = [[feat(ev=9 - 0.6 * n)] * 5 for n in range(8)]
    current, by_path, features = scene(*blocks)
    for union in groups.join_similar(current, by_path, features):
        levels = [features[m]["scene_ev"] for m in union["members"]]
        assert max(levels) - min(levels) <= 1.5


def test_join_two_cameras_only_on_request_with_overlap_and_same_light():
    other = feat(ev=5.2, chroma=(0.15, -0.1))
    data = scene([A] * 4, [other] * 4, cameras=["Z 6", "Z 9"], times=[0, 5])
    assert joined(*data) == []
    (union,) = groups.join_similar(*data, cameras=True)
    assert union["ids"] == ["G0", "G1"]
    assert union["reason"] == "Mesma luz nas duas câmeras"
    assert union["members"] == [f"m{n:03}.jpg" for n in (0, 4, 1, 5, 2, 6, 3, 7)]
    after = light_sequences.apply_unions(data[0], [union])
    assert after[0]["camera"] is None
    assert joined(after, data[1], data[2], cameras=True) == []
    assert joined(after, data[1], data[2]) == []
    apart = scene([A] * 4, [other] * 4, cameras=["Z 6", "Z 9"], times=[0, 500])
    assert joined(*apart, cameras=True) == []
    unlike = scene([A] * 4, [B] * 4, cameras=["Z 6", "Z 9"], times=[0, 5])
    assert joined(*unlike, cameras=True) == []


def test_join_cameras_never_bridges_two_groups_of_one_camera():
    current, by_path, features = scene(
        [A] * 4, [A] * 4, [A] * 12, cameras=["Z 6", "Z 6", "Z 9"], times=[0, 40, 1]
    )
    current[1]["fixed_start"] = True
    for union in groups.join_similar(current, by_path, features, cameras=True):
        assert not {"G0", "G1"} <= set(union["ids"])


def test_join_rejects_repeated_photos_or_ids():
    current, by_path, features = scene([A] * 2, [A] * 2)
    for bad in (
        [current[0], {**current[1], "id": "G0"}],
        [current[0], {**current[1], "members": current[0]["members"]}],
    ):
        with pytest.raises(ValueError):
            groups.join_similar(bad, by_path, features)


@pytest.mark.parametrize("cameras", [False, True])
def test_join_is_deterministic_idempotent_and_loses_nothing(cameras):
    for condition in light_sequences.CONDITIONS:
        items, features, _, _ = light_sequences.sequence(condition, 2)
        by_path = {i["path"]: i for i in items}
        streams = order(items, features)
        boundaries = [p for s in streams for p in propose(s, by_path, features)[0]]
        current = light_sequences.as_groups(streams, boundaries)
        unions = groups.join_similar(current, by_path, features, cameras=cameras)
        backwards = dict(reversed(by_path.items()))
        shuffled = dict(reversed(features.items()))
        assert groups.join_similar(current, backwards, shuffled, cameras=cameras) == unions
        assert all(len(u["ids"]) >= 2 for u in unions)
        after = light_sequences.apply_unions(current, unions)
        assert sorted(m for g in after for m in g["members"]) == sorted(features)
        assert groups.join_similar(after, by_path, features, cameras=cameras) == []


@pytest.mark.parametrize("name", NEW_RULES)
def test_new_rules_are_deterministic_and_keep_every_photo(name):
    for condition in light_sequences.CONDITIONS:
        items, features, _, _ = light_sequences.sequence(condition, 1)
        by_path = {i["path"]: i for i in items}
        for stream in order(items, features):
            boundaries, exceptions = getattr(groups, name)(stream, by_path, features)
            again = getattr(groups, name)(stream, by_path, dict(reversed(features.items())))
            assert (boundaries, exceptions) == again
            assert boundaries[0] == stream["order"][0]
            assert set(boundaries) <= set(stream["order"])
            assert set(exceptions) <= set(stream["order"]) - set(boundaries)


def test_join_gathers_the_small_groups_of_one_flickering_light():
    lamps = [feat(ev=5, chroma=c) for c in ((0.22, 0.0), (-0.11, 0.19), (-0.11, -0.19))]
    blocks = [[lamps[n % 3]] * 3 for n in range(9)]
    (union,) = groups.join_similar(*scene(*blocks))
    assert union["ids"] == [f"G{n}" for n in range(9)]


def test_join_small_groups_never_swallow_two_frames_of_another_brightness():
    assert joined(*scene([A] * 3, [B] * 2, [A] * 3, [A] * 3)) == [["G2", "G3"]]


def test_join_small_groups_never_swallow_a_backlit_group_or_a_trailing_frame():
    lit = {**feat(ev=5), "backlight": 0.46}
    plain = {**feat(ev=5), "backlight": 0.04}
    assert joined(*scene([plain] * 6, [lit] * 6, [plain] * 8, [plain] * 2)) == [["G2", "G3"]]
    assert ["G0", "G1", "G2"] not in joined(*scene([A], [A], [B]))
    assert joined(*scene([A], [A], [B])) == [["G0", "G1"]]


def test_join_looks_at_the_frames_beside_the_boundary():
    def lit(share):
        return {**feat(ev=5), "backlight": share}

    data = scene([lit(0.02)] * 30, [lit(0.45)] * 10 + [lit(0.02)] * 30)
    assert joined(*data) == []


def test_persistent_sees_a_sustained_backlight():
    def lit(share):
        return {**feat(ev=5), "backlight": share}

    rows = [(f"p{n:02}.jpg", n * 10, lit(0.45 if 10 <= n < 20 else 0.02)) for n in range(30)]
    assert apply_rule("propose_persistent", rows)[0] == ["p00.jpg", "p10.jpg", "p20.jpg"]


@pytest.mark.parametrize("variant", ["ampla", "unir"])
def test_proof_fewer_extra_splits_in_stable_light(proof_table, variant):
    before = sum(proof_table[c]["atual"]["extra"] for c in light_sequences.STABLE)
    after = sum(proof_table[c][variant]["extra"] for c in light_sequences.STABLE)
    assert after <= 0.7 * before
    for condition in light_sequences.STABLE:
        row = proof_table[condition]
        assert row[variant]["extra"] <= 0.7 * row["atual"]["extra"], condition


@pytest.mark.parametrize("condition", light_sequences.CONDITIONS)
def test_proof_union_offered_never_misses_more_than_the_current_rule(proof_table, condition):
    row = proof_table[condition]
    assert row["unir"]["missed"] <= row["atual"]["missed"]


def test_proof_persistence_alone_reduces_extra_splits_only_in_the_total(proof_table):
    """The persistent rule is a comparison, not offered: a flickering gym may not improve."""
    before = sum(proof_table[c]["atual"]["extra"] for c in light_sequences.STABLE)
    after = sum(proof_table[c]["persistente"]["extra"] for c in light_sequences.STABLE)
    assert after <= 0.7 * before


@pytest.mark.parametrize("seed", [50000, 50003, 50009])
def test_join_never_hides_a_room_inside_a_group_already_mixed(seed):
    """A → B → A where the current rule had already put B and the second A together."""
    table = light_sequences.compare([seed], ("atual", "unir"), ("sala_aba",))["sala_aba"]
    assert table["unir"]["missed"] <= table["atual"]["missed"]


def test_sequences_keep_their_noise_instead_of_reaching_white():
    for condition in light_sequences.CONDITIONS:
        for seed in range(1000, 1004):
            _, features, _, _ = light_sequences.sequence(condition, seed)
            white = sum(f["q50"] >= 1.0 for f in features.values())
            assert white <= 0.05 * len(features) or len(features) < 5, (condition, seed)


@pytest.mark.parametrize(
    "other",
    [
        feat(ev=5, chroma=(0.3, 0.0)),
        feat(ev=5, chroma=(0.48, 0.0)),
        feat(ev=6.2),
        feat(ev=6.4),
        {**feat(ev=5), "subject": 0.05},
    ],
    ids=["cor", "cor-forte", "1,2 EV", "1,4 EV", "assunto"],
)
@pytest.mark.parametrize("size", [6, 8, 12])
def test_join_two_places_visited_in_turns_never_become_one(other, size):
    """A, B, A, B: what a pair refuses, the rule of the small groups must refuse too."""
    here = {**feat(ev=5), "subject": 0.4}
    other = {"subject": 0.4, **other}
    assert joined(*scene([here] * size, [other] * size)) == []
    assert joined(*scene(*[[here] * size, [other] * size] * 2)) == []


def test_join_small_groups_never_cross_a_long_pause():
    lamps = [feat(ev=5, chroma=c) for c in ((0.22, 0.0), (-0.11, 0.19), (-0.11, -0.19))]
    blocks = [[lamps[n % 3]] * 3 for n in range(8)]
    times = [n * 40 + (4000 if n >= 4 else 0) for n in range(8)]
    got = joined(*scene(*blocks, times=times))
    assert got == [["G0", "G1", "G2", "G3"], ["G4", "G5", "G6", "G7"]]


def test_join_bridge_never_crosses_a_long_pause():
    assert joined(*scene([A] * 5, [B], [A] * 5, times=[0, 50, 4000])) == []


def test_join_goes_only_forward_in_time():
    """Groups joined by hand may overlap: one that ends after the next begins is a limit."""
    current, by_path, features = scene([A] * 4, [A] * 4)
    by_path[current[0]["members"][-1]]["capture"] = at(500)
    assert joined(current, by_path, features) == []


def test_join_of_two_cameras_respects_a_split_made_by_hand_in_either():
    data = scene([A] * 4, [A] * 4, [A] * 12, cameras=["Z 6", "Z 6", "Z 9"], times=[0, 40, 5])
    data[0][1]["fixed_start"] = True
    assert joined(*data, cameras=True) == []


def test_join_limits_the_brightness_range_of_a_union():
    """The medians agree, but the light of the union would range over two stops."""
    wide = [feat(ev=4)] * 10 + [A] * 12 + [feat(ev=6)] * 10
    assert joined(*scene(wide, [A] * 12)) == []


def flicker(centre, count, radius):
    turns = [(1.0, 0.0), (-0.5, 0.87), (-0.5, -0.87)]
    return [
        [feat(ev=5, chroma=(centre + radius * x, radius * y))] * 3
        for x, y in (turns[n % 3] for n in range(count))
    ]


@pytest.mark.parametrize("first", [4, 6, 8])
@pytest.mark.parametrize("change", [0.36, 0.45, 0.6, 0.8])
def test_join_small_groups_stop_near_where_the_flicker_itself_changes_colour(change, first):
    """The change is seen in stretches of CHUNK photos: up to half of one may go to the wrong
    side, never the whole of the other light."""
    current, by_path, features = scene(*flicker(change, first, 0.11), *flicker(0.0, 8, 0.11))
    for union in joined(current, by_path, features):
        before = sum(int(name[1:]) < first for name in union)
        assert 3 * min(before, len(union) - before) <= groups.CHUNK // 2, union


def test_join_small_groups_of_colours_too_far_apart_stay():
    assert joined(*scene(*flicker(0.0, 9, 0.45))) == []


def test_join_blocks_of_four_in_two_places_stay_and_a_flicker_says_what_it_is():
    places = [feat(ev=5), feat(ev=5, chroma=(0.35, 0.0))]
    assert joined(*scene(*[[places[n % 2]] * 4 for n in range(8)])) == []
    (union,) = groups.join_similar(*scene(*flicker(0.0, 9, 0.11 * 2)))
    assert union["reason"] == "Grupinhos seguidos de uma luz que muda a cada poucas fotos"


def test_join_never_hides_a_sustained_change_beside_the_boundary():
    """The medians agree, but the last photos of the first group already have another light."""
    other = feat(ev=6.4)
    assert joined(*scene([A] * 30 + [other] * 8, [A] * 30)) == []


def test_join_accepts_a_seam_as_varied_as_the_groups_themselves():
    low, high = feat(ev=4.35), feat(ev=5.65)
    first, second = [low, A, high] * 10 + [low] * 8, [high] * 8 + [low, A, high] * 10
    apart = groups.gap(first[-groups.SEAM :], second[: groups.SEAM])
    assert apart >= groups.SEAM_GAP
    assert joined(*scene(first, second)) == [["G0", "G1"]]


def lit(chroma, share):
    return feat(ev=5, chroma=chroma) | {"backlight": share}


@pytest.mark.parametrize(
    "shares", [[0.0] * 6 + [0.5] * 6, [0.0] * 6 + [0.3] * 6, [0.0] * 5 + [0.5] * 2 + [0.0] * 5]
)
def test_join_small_groups_never_mix_two_kinds_of_background(shares):
    blocks = [
        [f | {"backlight": share} for f in block]
        for block, share in zip(flicker(0.0, 12, 0.22), shares, strict=True)
    ]
    for union in joined(*scene(*blocks)):
        assert len({shares[int(name[1:])] for name in union}) == 1, union


def test_join_can_be_interrupted():
    class Stop(Exception):
        pass

    def check():
        raise Stop

    with pytest.raises(Stop):
        groups.join_similar(*scene([A] * 4, [A] * 4), check=check)


# F31-END
