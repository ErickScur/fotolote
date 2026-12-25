"""F56: Contraste, Matiz, Vibração e conta-gotas (motor e servidor)."""

# ruff: noqa: F811 - fixtures imported from other test files

import io
import json

import numpy as np
import pytest
from PIL import Image
from test_f52_somar import NoFaces, ids_of, make_review, put  # noqa: F401
from test_web import assert_plain_error, call, make_server  # noqa: F401

from fotolote import alerts, archive, export, presets, preview, session, tone

KEYS = ("contrast", "tint", "vibrance")
ALL_THREE = {"contrast": 0.4, "tint": -0.3, "vibrance": 0.5}
SUM_TEXT = (
    "Somar só vale para Exposição, Realces, Sombras, Brancos, Pretos, Temperatura, "
    "Contraste, Matiz e Vibração."
)


def recipe(**changes):
    return tone.normalize_controls({**tone.neutral(), **changes})


def scene(seed=5, size=(130, 170)):
    rng = np.random.default_rng(seed)
    return (rng.random((*size, 3), dtype=np.float32) ** 2).astype(np.float32)


def pixel(rgb, **changes):
    flat = np.full((6, 6, 3), rgb, np.float32)
    return tone.apply(flat, recipe(**changes))[3, 3]


# ------------------------------------------------------------------------------- the recipe


@pytest.mark.parametrize("key", KEYS)
def test_key_is_clamped_and_neutral_is_not_stored(key):
    assert recipe(**{key: 7})[key] == 1.0
    assert recipe(**{key: -7})[key] == -1.0
    for nothing in (0, 0.0, -0.0, 0.00001, None):
        assert key not in recipe(**{key: nothing})
    with pytest.raises(ValueError):
        recipe(**{key: "muito"})


@pytest.mark.parametrize("key", KEYS)
def test_key_at_zero_gives_the_very_same_pixels(key):
    base = recipe(exposure_ev=0.4, shadows=0.2, temperature=0.3)
    assert np.array_equal(tone.apply(scene(), {**base, key: 0.0}), tone.apply(scene(), base))


@pytest.mark.parametrize("value", [-1.0, 1.0])
@pytest.mark.parametrize("others", [{}, {"whites": 1.0, "shadows": 1.0}, {"blacks": -1.0}])
def test_contrast_keeps_a_grey_ramp_monotonic(value, others):
    ramp = np.linspace(0, 1, 4001, dtype=np.float32)[None, :, None].repeat(3, axis=2)
    out = tone.apply(ramp, recipe(contrast=value, **others))[0, :, 1]
    assert (np.diff(out) >= -1e-6).all()


def test_contrast_moves_dark_and_light_apart_and_keeps_the_ends():
    dark, light = 0.1, 0.6
    assert pixel((dark,) * 3, contrast=1.0)[1] < dark
    assert pixel((light,) * 3, contrast=1.0)[1] > light
    assert pixel((dark,) * 3, contrast=-1.0)[1] > dark
    assert pixel((0.0,) * 3, contrast=1.0)[1] == 0.0
    assert pixel((1.0,) * 3, contrast=1.0)[1] == pytest.approx(1.0, abs=1e-5)


def test_positive_tint_is_magenta_and_keeps_the_light_of_grey():
    for value in (-1.0, -0.4, 0.4, 1.0):
        out = pixel((0.2, 0.2, 0.2), tint=value)
        assert float(out @ tone.LUMA) == pytest.approx(0.2, abs=1e-4)
        assert out[0] == out[2]
        assert bool(out[0] > out[1]) is (value > 0)


def chroma(rgb, **changes):
    out = pixel(rgb, **changes)
    return float(out.max() - out.min())


def test_vibrance_moves_the_saturated_less():
    soft, strong = (0.30, 0.25, 0.20), (0.50, 0.20, 0.05)
    for value in (-1.0, 1.0):
        gain_soft = chroma(soft, vibrance=value) / chroma(soft)
        gain_strong = chroma(strong, vibrance=value) / chroma(strong)
        assert abs(gain_soft - 1) > abs(gain_strong - 1)
        assert (gain_soft > 1) is (value > 0)


def test_black_and_white_ignores_vibrance():
    plain = tone.apply(scene(), recipe(bw=True))
    assert np.array_equal(tone.apply(scene(), recipe(bw=True, vibrance=1.0)), plain)


def test_strips_give_the_same_pixels_as_the_whole_frame():
    controls = recipe(**ALL_THREE, denoise=0.4, sharpen=0.8, exposure_ev=0.5)
    picture = scene(size=(700, 90))
    assert np.array_equal(export._apply_strips(picture, controls), tone.apply(picture, controls))


# ------------------------------------------------------------------------- models and copies


def test_model_carries_the_three_and_only_then_uses_the_new_version():
    model = presets.from_controls("Cor", "", {"exposure_ev": 0.2, **ALL_THREE})
    for key in KEYS:
        assert model["controles"][key] == {"op": "definir", "valor": ALL_THREE[key]}
    doc = presets.export_document(model)
    assert doc["versao"] == 3
    again = presets.import_document(json.loads(json.dumps(doc)))
    assert again["controles"] == model["controles"]
    applied = presets.resolve(recipe(), again, 1.0, 400)
    assert {key: applied[key] for key in KEYS} == ALL_THREE
    half = presets.resolve(recipe(), again, 0.5, 400)
    assert half["contrast"] == 0.2
    lines = [line["controle"] for line in presets.describe(model, 1.0)]
    assert {"Contraste", "Matiz", "Vibração"} <= set(lines)
    with pytest.raises(presets.PresetError):
        presets.import_document({**doc, "versao": 2})


def test_model_without_them_is_as_before_and_leaves_the_photo_values():
    model = presets.from_controls("Luz", "", {"exposure_ev": 0.2, "tint": 0, "contrast": 0.0})
    assert not set(model["controles"]) & set(KEYS)
    assert presets.export_document(model)["versao"] == 1
    assert presets.resolve(recipe(tint=0.3), model, 1.0, 400)["tint"] == 0.3


def test_model_may_add_or_zero_one_of_them():
    model = presets.validate(
        {"nome": "s", "controles": {"tint": {"op": "somar", "valor": 0.2}}},
    )
    assert presets.resolve(recipe(), model, 1.0, 400)["tint"] == 0.2
    zero = presets.validate({"nome": "z", "controles": {"tint": {"op": "definir", "valor": 0}}})
    assert "tint" not in presets.resolve(recipe(tint=0.5), zero, 1.0, 400)


def test_copy_of_adjustments_round_trips_and_versions(make_review, tmp_path):
    rev = make_review(2)
    first, _ = ids_of(rev)
    old = archive._build(rev)[0]
    assert old["versao"] == 2
    put(rev, first, **ALL_THREE)
    document = json.loads(json.dumps(archive._build(rev)[0]))
    assert document["versao"] == 4
    photos = archive.validate_document(document)["fotos"]
    found = [p["controles"] for p in photos if "tint" in p["controles"]]
    assert [{k: c[k] for k in KEYS} for c in found] == [ALL_THREE]
    with pytest.raises(ValueError):
        archive.validate_document({**document, "versao": 3})
    document["fotos"][0]["controles"]["tint"] = 2
    with pytest.raises(ValueError):
        archive.validate_document(document)


# ---------------------------------------------------------------- somar, V and apply to all


def three_of(rev, source_id):
    controls = next(p for p in rev.get_state()["photos"] if p["id"] == source_id)["controls"]
    return {key: controls.get(key, 0.0) for key in KEYS}


def test_somar_moves_the_three_and_zero_leaves_no_key(make_review):
    rev = make_review(2)
    first, second = ids_of(rev)
    put(rev, first, tint=0.9, contrast=0.2)
    delta = {"tint": 0.3, "contrast": -0.2, "vibrance": 0.1}
    plan = rev.preview_selection_apply([first, second], delta, mode="somar")["plano"]
    rev.apply_selection_controls([first, second], delta, mode="somar", plan_token=plan)
    assert three_of(rev, first) == {"contrast": 0.0, "tint": 1.0, "vibrance": 0.1}
    assert three_of(rev, second) == {"contrast": -0.2, "tint": 0.3, "vibrance": 0.1}
    stored = next(p for p in rev.get_state()["photos"] if p["id"] == first)["controls"]
    assert "contrast" not in stored


def test_somar_refusal_names_the_three(make_review):
    rev = make_review(1)
    with pytest.raises(session.ReviewRefused) as refused:
        rev.preview_selection_apply(ids_of(rev), {"denoise": 0.1}, mode="somar")
    assert str(refused.value) == SUM_TEXT


@pytest.mark.parametrize("sent", [None, "explicit"])
def test_copy_to_the_selection_takes_the_three_of_the_reference(make_review, sent):
    rev = make_review(2)
    first, second = ids_of(rev)
    put(rev, first, **ALL_THREE)
    put(rev, second, tint=0.7)
    controls = None if sent is None else {**ALL_THREE}
    rev.apply_selection_controls([second], controls, mode="copiar", reference_source_id=first)
    assert three_of(rev, second) == ALL_THREE


def test_copy_of_a_neutral_reference_clears_the_three(make_review):
    rev = make_review(2)
    first, second = ids_of(rev)
    put(rev, first)
    put(rev, second, **ALL_THREE)
    rev.apply_selection_controls([second], None, mode="copiar", reference_source_id=first)
    assert three_of(rev, second) == dict.fromkeys(KEYS, 0.0)


def test_apply_to_all_takes_the_three(make_review):
    rev = make_review(3)
    first = ids_of(rev)[0]
    plan = rev.preview_all_apply(ALL_THREE, reference_source_id=first)["plano"]
    rev.apply_all_controls(plan)
    for source_id in ids_of(rev):
        assert three_of(rev, source_id) == ALL_THREE


def test_fix_that_copies_the_reference_works_with_and_without_the_keys():
    dim = np.full((60, 80, 3), 0.2, np.float32)
    for mine, theirs in (({}, {"tint": 0.3}), ({"tint": 0.3}, {})):
        got = alerts.suggest_fix(
            alerts.ALERT_OFF_REFERENCE,
            dim,
            recipe(**mine),
            reference_controls=recipe(exposure_ev=0.2, **theirs),
            detector=NoFaces(),
        )
        assert got["controls"].get("tint", 0.0) == theirs.get("tint", 0.0)
    lines = alerts.describe_changes(recipe(), recipe(**ALL_THREE))
    assert [(x["controle"], x["para"]) for x in lines] == [
        ("Contraste", "+40"),
        ("Matiz", "-30"),
        ("Vibração", "+50"),
    ]


# ------------------------------------------------------------------------------- conta-gotas

GREEN = (132, 146, 126)
MAGENTA = (146, 130, 146)


def cast_folder(tmp_path):
    """Left half greenish, right half magenta; a blown block and a black block at the left."""
    source = tmp_path / "quadra"
    source.mkdir()
    pixels = np.empty((400, 600, 3), np.uint8)
    pixels[:, :300] = GREEN
    pixels[:, 300:] = MAGENTA
    pixels[0:80, 0:80] = 255
    pixels[320:, 0:80] = 3
    pixels[198:202, 88:92] = (200, 40, 40)  # a speck: the point is a median around it
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({34855: 400, 40961: 1, 36867: "2026:08:01 10:00:00"})
    Image.fromarray(pixels, "RGB").save(
        source / "A.jpg", "JPEG", exif=exif.tobytes(), quality=97, subsampling=0
    )
    return source


@pytest.fixture
def court(make_server, tmp_path):
    server = make_server(detector=NoFaces())
    code, state = call(
        server,
        "/api/sessions",
        "POST",
        {"source_dir": str(cast_folder(tmp_path)), "esperar": True},
    )
    assert code == 201
    sid, pid = state["session_id"], state["photos"][0]["id"]
    return server, sid, pid


def ask(court, x, y):
    server, sid, pid = court
    path = f"/api/sessions/{sid}/photos/{pid}/white-point"
    return call(server, path, "POST", {"x": x, "y": y})


def shown(court, changes, x, y):
    """The colour of the point on the preview drawn with `changes` over the saved recipe."""
    server, sid, pid = court
    info = server.get_session(sid).get_source_for_preview(pid, draft_controls=changes)
    _, data = server.cache.read_preview(
        info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"]
    )
    image = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=int)
    return image[int(y * image.shape[0]), int(x * image.shape[1])]


def neutral_after(court, x, y):
    code, got = ask(court, x, y)
    assert code == 200, got
    assert set(got) == {"temperature", "tint", "limitado"}
    assert got["limitado"] is False
    changes = {"temperature": got["temperature"], "tint": got["tint"]}
    colour = shown(court, changes, x, y)
    assert colour.max() - colour.min() <= 2, colour
    return got


def test_white_point_removes_a_slight_cast_and_saves_nothing(court):
    server, sid, pid = court
    rev = server.get_session(sid)
    before = rev.get_revision_history(pid)
    assert neutral_after(court, 0.25, 0.5)["tint"] > 0  # green asks for magenta
    assert neutral_after(court, 0.75, 0.5)["tint"] < 0
    assert rev.get_revision_history(pid) == before


def test_white_point_follows_crop_and_turn(court):
    server, sid, pid = court
    geometry = {"rotate_deg": 3.0, "crop": [0.55, 0.1, 0.95, 0.9]}
    server.get_session(sid).autosave_controls(pid, {"geometry": geometry})
    assert neutral_after(court, 0.2, 0.5)["tint"] < 0  # left of the picture is now magenta


def test_white_point_counts_the_gains_of_the_saved_white_balance(court):
    server, sid, pid = court
    wb = {"mode": "manual", "gains": [1.1, 1.0, 0.9]}
    server.get_session(sid).autosave_controls(pid, {"wb": wb})
    neutral_after(court, 0.25, 0.5)


@pytest.mark.parametrize(
    ("x", "y", "text"),
    [(0.05, 0.05, tone.WHITE_POINT_BLOWN), (0.05, 0.95, tone.WHITE_POINT_DARK)],
)
def test_white_point_refuses_blown_and_dark(court, x, y, text):
    code, body = ask(court, x, y)
    assert_plain_error(code, body)
    assert body["erro"] == text


@pytest.mark.parametrize(
    ("x", "y"), [(-0.1, 0.5), (0.5, 1.2), ("0.5", 0.5), (None, 0.5), (True, 0.5)]
)
def test_white_point_refuses_a_bad_point(court, x, y):
    code, body = ask(court, x, y)
    assert_plain_error(code, body)
    assert body["erro"] == tone.WHITE_POINT_BAD


def test_white_point_of_an_unknown_photo_is_a_plain_refusal(court):
    server, sid, _ = court
    assert_plain_error(*ask((server, sid, "nao_existe"), 0.5, 0.5))


def test_white_point_says_when_the_range_is_not_enough():
    got = tone.white_point((0.6, 0.15, 0.2), [1.0, 1.0, 1.0])
    assert got == {"temperature": -1.0, "tint": -1.0, "limitado": True}


def test_preview_is_the_same_as_the_recording(court):
    server, sid, pid = court
    rev = server.get_session(sid)
    controls = recipe(**ALL_THREE, exposure_ev=0.3)
    info = rev.get_source_for_preview(pid, draft_controls=controls)
    args = (info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"])
    _, data = server.cache.read_preview(*args)
    small = np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), dtype=int)
    recorded, _ = server.cache.native_crop(*args, 0.5, 0.5, 600, 400)
    reduced = np.asarray(recorded.reduce(2), dtype=int)  # the screen level is half the size
    assert np.abs(small - reduced).mean() < 1.0
    _, plain = server.cache.read_preview(*args[:4], {**info["controls"], **dict.fromkeys(KEYS, 0)})
    assert np.abs(small - np.asarray(Image.open(io.BytesIO(plain)), dtype=int)).mean() > 3


@pytest.mark.parametrize("value", [-1.0, 1.0])
def test_contrast_never_crushes_the_ends_into_black_or_white(value):
    ramp = np.linspace(0.001, 0.995, 3000, dtype=np.float32)[None, :, None].repeat(3, axis=2)
    out = tone.apply(ramp, recipe(contrast=value))[0, :, 1]
    assert (np.diff(out) > 0).all()


@pytest.mark.parametrize("value", [-0.01, 0.01])
def test_a_first_touch_of_contrast_does_not_jump_on_light_colours(value):
    """With high Brancos the curve goes above 1: contrast must not cut it there."""
    levels = np.linspace(0.3, 1.0, 15, dtype=np.float32)
    red, green, blue = np.meshgrid(levels, levels, levels, indexing="ij")
    colours = np.stack([red, green, blue], axis=-1).reshape(15, 225, 3)
    colours[0, 0] = (1.0, 0.75, 0.55)
    base = recipe(whites=1.0, exposure_ev=0.5)
    before = np.asarray(preview.encode(tone.apply(colours, base)), dtype=int)
    touched = tone.apply(colours, {**base, "contrast": value})
    after = np.asarray(preview.encode(touched), dtype=int)
    assert np.abs(after - before).max() <= 1


def test_white_point_of_a_colour_without_one_channel_does_not_call_it_dark():
    for rgb in ((0.5, 0.3, 0.0), (0.0, 0.4, 0.4)):
        with pytest.raises(ValueError) as refused:
            tone.white_point(rgb, [1.0, 1.0, 1.0])
        assert str(refused.value) == (
            "Este ponto tem cor forte demais para servir de branco. Clique em algo branco ou cinza."
        )
    with pytest.raises(ValueError) as refused:
        tone.white_point((0.0, 0.0, 0.0), [1.0, 1.0, 1.0])
    assert str(refused.value) == tone.WHITE_POINT_DARK


def test_white_point_ignores_a_speck_under_the_click(court):
    speck, clean = ask(court, 0.1501, 0.5), ask(court, 0.2, 0.5)
    assert speck[0] == clean[0] == 200, (speck, clean)
    for key in ("temperature", "tint"):
        assert speck[1][key] == pytest.approx(clean[1][key], abs=0.02)
