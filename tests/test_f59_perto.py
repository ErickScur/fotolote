"""F59 "ver de perto": the same detail is found in the other photo, or the program says no.

Only synthetic pictures; nothing here reads a real photo.
"""

import io
import json
import threading
import urllib.error
import urllib.request

import numpy as np
import pytest
from PIL import Image

from fotolote import closeup, geometry, preview, web

SIZE = (512, 768)  # height, width of a reduced picture


def texture(seed, shape=SIZE):
    """Linear RGB with detail at several scales, like a real scene."""
    rng = np.random.default_rng(seed)
    height, width = shape
    plane = np.zeros(shape, np.float32)
    for cell, weight in ((64, 0.4), (16, 0.3), (6, 0.2), (3, 0.1)):
        small = rng.random((height // cell + 2, width // cell + 2)).astype(np.float32)
        big = Image.fromarray(small, "F").resize((width, height), Image.Resampling.BICUBIC)
        plane += weight * np.asarray(big, np.float32)
    plane = np.clip((plane - 0.5) * 1.6 + 0.5, 0.02, 0.98) ** 2.2
    return np.repeat(plane[..., None], 3, axis=2)


def moved(image, dx, dy, seed, gain=1.0, noise=0.004):
    """The same scene shifted, with another exposure and grain; new content at the edges."""
    out = texture(seed + 5000, image.shape[:2])
    height, width = image.shape[:2]
    out[max(dy, 0) : height + min(dy, 0), max(dx, 0) : width + min(dx, 0)] = image[
        max(-dy, 0) : height + min(-dy, 0), max(-dx, 0) : width + min(-dx, 0)
    ]
    grain = np.random.default_rng(seed + 9000).normal(0, noise, image.shape[:2])
    return np.clip(out * gain + grain[..., None], 0, 1).astype(np.float32)


def error(found, expected, shape):
    height, width = shape
    return np.hypot((found[0] - expected[0]) * width, (found[1] - expected[1]) * height) / max(
        shape
    )


def at(image, point):
    height, width = image.shape[:2]
    return int(point[1] * height), int(point[0] * width)


def one_case(kind, index):
    """(reference, target, point, expected point or None when it must not be found)."""
    rng = np.random.default_rng([59, index])
    point = (float(rng.uniform(0.2, 0.8)), float(rng.uniform(0.2, 0.8)))
    reference = texture(index)
    height, width = SIZE
    dx, dy = int(rng.integers(-110, 111)), int(rng.integers(-90, 91))
    gain = float(2 ** rng.uniform(-1.5, 0.5))
    expected = (point[0] + dx / width, point[1] + dy / height)
    inside = 0.05 < expected[0] < 0.95 and 0.05 < expected[1] < 0.95
    if kind == "moved":
        target = moved(reference, dx, dy, index, gain)
        return reference, target, point, expected if inside else None
    if kind == "other scene":
        return reference, texture(index + 1000), point, None
    if kind == "flat":
        level = float(rng.uniform(0.02, 0.6))
        flat = np.full((height, width, 3), level, np.float32)
        return noisy(flat, index), noisy(flat, index + 1), point, None
    if kind == "repeated":
        step = int(rng.integers(24, 80))
        tile = texture(index, (step, step))
        wall = np.tile(tile, (height // step + 1, width // step + 1, 1))[:height, :width]
        return noisy(wall, index), noisy(wall, index + 1), point, None
    if kind == "noise":
        a, b = (np.random.default_rng([index, n]).random((height, width, 3)) for n in (0, 1))
        return a.astype(np.float32), b.astype(np.float32), point, None
    # covered: the scene moved, but something else now hides the face
    target = moved(reference, dx, dy, index, gain)
    row, column = at(target, (min(max(expected[0], 0), 1), min(max(expected[1], 0), 1)))
    cover = texture(index + 3000, (160, 160))
    top, left = max(row - 80, 0), max(column - 80, 0)
    part = target[top : top + 160, left : left + 160]
    part[:] = cover[: part.shape[0], : part.shape[1]]
    return reference, target, point, None


def noisy(image, seed, noise=0.004):
    grain = np.random.default_rng([seed, 7]).normal(0, noise, image.shape[:2])
    return np.clip(image + grain[..., None], 0, 1).astype(np.float32)


def test_shifted_target_with_another_exposure_is_found():
    reference = texture(1)
    target = moved(reference, 90, -40, 1, gain=0.4)
    found, ok = closeup.find(reference, target, (0.4, 0.5))
    assert ok
    assert error(found, (0.4 + 90 / 768, 0.5 - 40 / 512), SIZE) < 0.01


@pytest.mark.parametrize("kind", ["other scene", "flat", "repeated", "noise", "covered"])
def test_it_says_no_instead_of_pointing_at_something_else(kind):
    reference, target, point, _ = one_case(kind, 3)
    assert closeup.find(reference, target, point) == (point, False)


def test_a_lonely_but_weak_likeness_is_not_enough():
    reference = texture(8)
    mixed = (0.5 * reference + 0.5 * texture(9)).astype(np.float32)
    assert closeup.find(reference, mixed, (0.5, 0.5)) == ((0.5, 0.5), False)


def test_detail_too_faint_to_trust_is_refused_even_when_identical():
    faint = (0.25 + 0.01 * (texture(8) - 0.25)).astype(np.float32)
    assert closeup.find(faint, faint.copy(), (0.5, 0.5)) == ((0.5, 0.5), False)


def test_hits_and_false_findings_over_many_cases(record_property):
    kinds = {"moved": 200, "other scene": 60, "flat": 40, "repeated": 60, "noise": 30}
    kinds["covered"] = 60
    hits, false, possible = 0, {}, 0
    for kind, count in kinds.items():
        for index in range(count):
            reference, target, point, expected = one_case(kind, index)
            found, ok = closeup.find(reference, target, point)
            possible += expected is not None
            if ok and expected is not None and error(found, expected, SIZE) < 0.01:
                hits += 1
            elif ok:
                false[kind] = false.get(kind, 0) + 1
    print(f"achados certos {hits}/{possible}; falsos achados {false}; casos {sum(kinds.values())}")
    assert hits >= 0.95 * possible
    assert sum(false.values()) <= 0.01 * sum(kinds.values())


@pytest.mark.parametrize("edge", [(0.01, 0.01), (0.99, 0.99), (0.5, 0.0), (1.0, 0.5)])
def test_a_point_at_the_edge_is_still_answered(edge):
    reference = texture(2)
    found, ok = closeup.find(reference, noisy(reference, 2), edge)
    assert ok
    assert error(found, edge, SIZE) < 0.01


def test_a_standing_and_a_lying_photo_of_the_same_burst():
    scene = texture(11, (1000, 1000))
    lying, standing = scene[250:762, 100:868], scene[60:828, 260:772]
    point = (300 / 768, 200 / 512)  # scene pixel (400, 450)
    found, ok = closeup.find(lying, standing, point)
    assert ok
    assert error(found, ((400 - 260) / 512, (450 - 60) / 768), (768, 512)) < 0.01
    back, ok = closeup.find(standing, lying, found)
    assert ok
    assert error(back, point, SIZE) < 0.01


@pytest.mark.parametrize(
    "geo",
    [
        None,
        {"rotate_deg": 0.0, "crop": [0.1, 0.2, 0.7, 0.9], "origem": "manual"},
        {"rotate_deg": 12.0, "crop": None, "origem": "manual"},
        {"rotate_deg": -30.0, "crop": [0.2, 0.2, 0.8, 0.8], "origem": "manual"},
    ],
)
def test_points_go_to_the_original_and_back_through_crop_and_turn(geo):
    image = np.zeros((*SIZE, 3), np.float32)
    row, column = 230, 420
    image[row - 3 : row + 4, column - 3 : column + 4] = 1.0
    original = ((column + 0.5) / 768, (row + 0.5) / 512)
    shown = closeup.to_shown(original, 768, 512, geo)
    out = geometry.apply(image, geo)
    rows, columns = np.nonzero(out[..., 0] > 0.5)
    where = ((columns.mean() + 0.5) / out.shape[1], (rows.mean() + 0.5) / out.shape[0])
    assert error(shown, where, out.shape[:2]) < 0.005
    assert error(closeup.to_original(shown, 768, 512, geo), original, SIZE) < 0.001


def test_a_detail_the_other_crop_leaves_out_is_refused():
    image = texture(4)
    crop = {"rotate_deg": 0.0, "crop": [0.5, 0.0, 1.0, 1.0], "origem": "manual"}
    with pytest.raises(closeup.OutsideCrop):
        closeup.relocate(image, noisy(image, 4), (0.2, 0.5), None, crop)


def test_without_a_finding_the_screen_point_is_kept():
    crop = {"rotate_deg": 0.0, "crop": [0.5, 0.0, 1.0, 1.0], "origem": "manual"}
    answer = closeup.relocate(texture(5), texture(6), (0.2, 0.5), crop, None)
    assert answer == (0.2, 0.5, False)


# ---------------------------------------------------------------- route


def write_jpeg(path, linear, second):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    ifd = exif.get_ifd(34665)
    ifd[40961] = 1
    ifd[34855] = 400
    ifd[36867] = f"2026:05:01 10:00:{second:02d}"
    pixels = np.rint(np.clip(linear, 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)
    Image.fromarray(pixels, "RGB").save(path, quality=95, exif=exif)


@pytest.fixture
def server(tmp_path):
    made = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "cache", port=0)
    thread = threading.Thread(target=made.serve_forever, daemon=True)
    thread.start()
    try:
        yield made, tmp_path
    finally:
        made.shutdown()
        made.server_close()
        thread.join(timeout=5)


def post(server_, path, payload):
    request = urllib.request.Request(
        server_.base_url + path,
        data=json.dumps(payload).encode(),
        headers={"X-Fotolote-Token": server_.token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as refused:
        return refused.code, refused.headers, refused.read()


def open_session(server_, folder):
    code, _, body = post(server_, "/api/sessions", {"source_dir": str(folder), "esperar": True})
    assert code == 201, body
    state = json.loads(body)
    return state["session_id"], [p["id"] for p in state["photos"]]


SHIFT = (130, -60)  # pixels of the 1536x1024 photo


@pytest.fixture
def burst(server):
    made, tmp_path = server
    folder = tmp_path / "ensaio"
    folder.mkdir()
    first = texture(21, (1024, 1536))
    write_jpeg(folder / "a.jpg", first, 0)
    write_jpeg(folder / "b.jpg", moved(first, *SHIFT, 21, gain=0.7), 1)
    (folder / "c.jpg").write_bytes((folder / "a.jpg").read_bytes()[:400])
    sid, photos = open_session(made, folder)
    return made, sid, photos


def ask(made, sid, photo, reference, x=0.4, y=0.5, **extra):
    body = {"referencia": reference, "x": x, "y": y, "largura": 128, "altura": 128, **extra}
    code, headers, data = post(made, f"/api/sessions/{sid}/photos/{photo}/de-perto", body)
    if code != 200:
        return code, json.loads(data), data
    box = json.loads(headers["X-Fotolote-Recorte"])
    return code, box, np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), np.float32)


def likeness(one, other):
    a, b = one[..., 1] - one[..., 1].mean(), other[..., 1] - other[..., 1].mean()
    return float((a * b).sum() / np.sqrt((a * a).sum() * (b * b).sum()))


def save_geometry(made, sid, photo, geo):
    made.get_session(sid).apply_individual_controls(photo, {"geometry": geo})


def test_route_shows_the_same_detail_of_the_other_photo(burst):
    made, sid, (a, b, *_) = burst
    code, own, first = ask(made, sid, a, a)
    assert code == 200 and own["achou"] and (own["x"], own["y"]) == (0.4, 0.5)
    code, other, second = ask(made, sid, b, a)
    assert code == 200 and other["achou"]
    assert (
        set(other)
        == set(own)
        == {"x0", "y0", "largura", "altura", "foto_largura", "foto_altura", "x", "y", "achou"}
        | {"rostos", "rosto", "ref_x", "ref_y"}
    )
    expected = (0.4 + SHIFT[0] / 1536, 0.5 + SHIFT[1] / 1024)
    assert error((other["x"], other["y"]), expected, (1024, 1536)) < 0.01
    assert likeness(first, second) > 0.6


def test_route_with_different_crops_and_turns_centres_the_same_detail(burst):
    made, sid, (a, b, *_) = burst
    crop_a = {"rotate_deg": 0.0, "crop": [0.1, 0.1, 0.8, 0.9], "origem": "manual"}
    crop_b = {"rotate_deg": 8.0, "crop": [0.2, 0.15, 0.85, 0.85], "origem": "manual"}
    save_geometry(made, sid, a, crop_a)
    save_geometry(made, sid, b, crop_b)
    code, box, _ = ask(made, sid, b, a)
    assert code == 200 and box["achou"], box
    saved = {
        p: made.get_session(sid).get_source_for_preview(p)["controls"]["geometry"] for p in (a, b)
    }
    original = closeup.to_original((0.4, 0.5), 1536, 1024, saved[a])
    there = (original[0] + SHIFT[0] / 1536, original[1] + SHIFT[1] / 1024)
    expected = closeup.to_shown(there, 1536, 1024, saved[b])
    assert error((box["x"], box["y"]), expected, (box["foto_altura"], box["foto_largura"])) < 0.01


def test_route_refuses_a_point_outside_the_other_crop(burst):
    made, sid, (a, b, *_) = burst
    save_geometry(
        made, sid, b, {"rotate_deg": 0.0, "crop": [0.6, 0.0, 1.0, 1.0], "origem": "manual"}
    )
    code, body, _ = ask(made, sid, b, a, x=0.3)
    assert code == 400
    assert body == {"erro": closeup.OUTSIDE_TEXT}


@pytest.mark.parametrize(
    "extra",
    [
        {"x": 1.5},
        {"y": None},
        {"x": True},
        {"largura": 10},
        {"altura": 2000},
        {"referencia": None},
        {"referencia": 3},
        {"referencia": "../a"},
    ],
)
def test_route_refuses_a_bad_request_without_reading(burst, monkeypatch, extra):
    made, sid, (a, b, *_) = burst
    monkeypatch.setattr(made.cache, "native_crop", None)
    body = {"referencia": a, "x": 0.5, "y": 0.5, "largura": 128, "altura": 128, **extra}
    code, _, data = post(made, f"/api/sessions/{sid}/photos/{b}/de-perto", body)
    assert code == 400
    assert json.loads(data) == {"erro": web.CROP_REFUSED_TEXT}


def test_route_refusals_never_show_a_path(burst):
    made, sid, (a, _b, broken) = burst
    tmp = str(made.get_session(sid).get_source_for_preview(a)["source_dir"])
    other_folder = made.cache.cache_dir.parent / "outro"
    other_folder.mkdir()
    write_jpeg(other_folder / "z.jpg", texture(31), 5)
    other_sid, (stranger, *_) = open_session(made, other_folder)
    assert other_sid != sid
    cases = [(broken, a), (a, broken), (stranger, a), (a, stranger), ("nada", a)]
    for photo, reference in cases:
        code, body, _ = ask(made, sid, photo, reference)
        assert code == 400 and set(body) == {"erro"}
        assert tmp not in body["erro"] and ".jpg" not in body["erro"]
    code, body, _ = ask(made, "nenhum", a, a)
    assert code in (400, 404) and set(body) == {"erro"} and tmp not in body["erro"]


def test_route_reads_outside_the_session_lock_and_decides_nothing(burst, monkeypatch):
    made, sid, (a, b, *_) = burst
    rev = made.get_session(sid)
    before = rev.get_state()
    free = []

    def watched(real):
        def call(*args, **kwargs):
            def take():
                got = rev._lock.acquire(timeout=2)
                free.append(got)
                if got:
                    rev._lock.release()

            thread = threading.Thread(target=take)
            thread.start()
            thread.join()
            return real(*args, **kwargs)

        return call

    monkeypatch.setattr(made.cache, "native_crop", watched(made.cache.native_crop))
    monkeypatch.setattr(made.cache, "_linear_base", watched(made.cache._linear_base))
    assert ask(made, sid, b, a)[0] == 200
    assert free and all(free)
    assert rev.get_state() == before


# ---------------------------------------------------------------- repair

FACE = (130, 100)


def with_face(image, face, column, row):
    out = image.copy()
    height, width = face.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width]
    oval = ((xx - width / 2) / (width / 2)) ** 2 + ((yy - height / 2) / (height / 2)) ** 2 <= 1
    out[row - height // 2 : row + height // 2, column - width // 2 : column + width // 2][oval] = (
        face[oval]
    )
    return out


@pytest.mark.parametrize("own", [0.0, 0.2, 0.35, 0.5])
@pytest.mark.parametrize("gone", ["covered", "out of frame"])
def test_a_look_alike_is_not_taken_for_the_person_who_is_gone(own, gone):
    """Two faces 160 px apart sharing all but `own` of themselves; the clicked one is gone."""
    false = 0
    for index in range(8):
        common = texture(100 + index, FACE)
        clicked, other = (
            ((1 - own) * common + own * texture(seed + index, FACE)).astype(np.float32)
            for seed in (200, 300)
        )
        if gone == "covered":
            back = texture(index, (683, 1024))
            reference = with_face(with_face(back, clicked, 420, 340), other, 580, 340)
            target = with_face(
                with_face(back, texture(400 + index, FACE), 420, 340), other, 580, 340
            )
            point = (420 / 1024, 340 / 683)
        else:  # the camera moved 160 px: the other one lands where the clicked one was
            wide = texture(index, (683, 1500))
            wide = with_face(with_face(wide, clicked, 130, 340), other, 290, 340)
            reference, target = wide[:, :1024], wide[:, 160:1184]
            point = (130 / 1024, 340 / 683)
        found, ok = closeup.find(noisy(reference, index), noisy(target, index + 1), point)
        assert ok or found == point
        false += ok
    assert false == 0


def test_standing_and_lying_search_the_whole_frame():
    scene = texture(12, (1000, 1300))
    lying, standing = scene[250:762, 100:868], scene[0:768, 750:1262]
    found, ok = closeup.find(lying, standing, (700 / 768, 256 / 512))  # far from the same place
    assert ok
    assert error(found, (50 / 512, 506 / 768), (768, 512)) < 0.01


def test_detail_just_below_the_minimum_is_refused():
    faint = (0.25 + 0.095 * (texture(8) - 0.25)).astype(np.float32)
    detail = closeup._detail(faint)[233:280, 361:408]
    assert 0.6 * closeup.MIN_TEXTURE < detail.std() < 0.95 * closeup.MIN_TEXTURE
    assert closeup.find(faint, faint.copy(), (0.5, 0.5)) == ((0.5, 0.5), False)


@pytest.mark.parametrize("change", ["replaced", "deleted"])
def test_route_refuses_a_reference_changed_after_it_was_read(burst, change):
    made, sid, (a, b, *_) = burst
    assert ask(made, sid, b, a)[0] == 200  # the reduced reference is now in memory
    folder = made.get_session(sid).get_source_for_preview(a)["source_dir"]
    if change == "replaced":
        write_jpeg(folder / "a.jpg", texture(77, (1024, 1536)), 0)
    else:
        (folder / "a.jpg").unlink()
    code, body, _ = ask(made, sid, b, a)
    assert code == 400
    assert body == {"erro": preview.CHANGED_TEXT if change == "replaced" else preview.GONE_TEXT}
