"""F40 synthetic tests: read-only engine adapter and pair measurement."""

import ast
import io
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageFilter

from photoqa import engine, pairing
from photoqa.adapter import PendingPair
from photoqa.core import QAError

ROOT = Path(__file__).resolve().parents[1]
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
NEUTRAL = engine.neutral_controls()


def scene(seed=1, size=(900, 600), kind="normal"):
    """Linear RGB with texture at several scales, shapes and colours."""
    rng = np.random.default_rng(seed)
    w, h = size

    def octave(cells):
        small = rng.random((max(2, cells * h // w), cells)).astype(np.float32)
        return np.asarray(Image.fromarray(small, "F").resize((w, h), Image.BICUBIC))

    base = 0.5 * octave(6) + 0.3 * octave(24) + 0.2 * octave(90)
    lum = np.clip(0.02 + 0.45 * base**2, 0.004, 1)
    img = np.stack([lum, lum * 0.9, lum * 0.8], axis=-1)
    yy, xx = np.mgrid[0:h, 0:w]
    for _ in range(45):
        cx, cy = rng.integers(0, w), rng.integers(0, h)
        rx, ry = rng.integers(w // 60, w // 9), rng.integers(h // 60, h // 9)
        mask = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1
        if rng.random() < 0.5:
            mask = (abs(xx - cx) <= rx) & (abs(yy - cy) <= ry)
        img[mask] = img[mask] * 0.3 + rng.random(3).astype(np.float32) * rng.random() * 0.4
    if kind == "contraluz":
        img[: h // 2] = np.clip(img[: h // 2] * 4 + 0.4, 0, 1)
        img[h // 2 :] *= 0.25
    elif kind == "palco":
        dark = ((xx - w / 2) / (w / 4)) ** 2 + ((yy - h / 2) / (h / 3)) ** 2 > 1
        img[dark] *= 0.01
    return np.clip(img, 0, 1).astype(np.float32)


def encode8(linear):
    x = np.clip(linear, 0, 1)
    out = np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
    return Image.fromarray(np.rint(out * 255).astype(np.uint8), "RGB")


def jpeg(image, *, quality=96, icc=True, orientation=None, iso=200, model=None, when=None):
    if isinstance(image, np.ndarray):
        image = encode8(image)
    exif = Image.Exif()
    if orientation:
        exif[274] = orientation
    if model:
        exif[271], exif[272] = "NIKON CORPORATION", model
    sub = exif.get_ifd(34665)
    if iso:
        sub[34855] = iso
    if when:
        sub[36867] = when
    kwargs = {"quality": quality, "subsampling": 0, "exif": exif.tobytes()}
    if icc:
        kwargs["icc_profile"] = ICC
    out = io.BytesIO()
    image.save(out, "JPEG", **kwargs)
    return out.getvalue()


@pytest.fixture(scope="module")
def base_linear():
    return scene(1)


@pytest.fixture(scope="module")
def before(base_linear):
    return jpeg(base_linear)


def measure(before_blob, after_blob, fmt="JPEG"):
    return pairing.measure_pair(before_blob, fmt, after_blob)


def values(record, comparison="final_vs_base"):
    return {k: v["valor"] for k, v in record["comparacoes"][comparison].items()}


def edit(linear, **controls):
    return engine.apply(linear, {**NEUTRAL, **controls})


# engine -------------------------------------------------------------------------------------


def test_import_creates_no_folder_and_opens_no_database(tmp_path):
    code = (
        "import sqlite3\n"
        "def boom(*a, **k): raise AssertionError('db')\n"
        "sqlite3.connect = boom\n"
        "import photoqa.engine, photoqa.pairing\n"
    )
    home = tmp_path / "home"
    env = {**os.environ, "FOTOLOTE_HOME": str(home), "LOCALAPPDATA": str(tmp_path / "lad")}
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True)
    assert not home.exists()
    assert not (tmp_path / "lad").exists()


def test_signature_is_stable_safe_and_tracks_sources(monkeypatch):
    first = engine.signature()
    assert first == engine.signature()
    assert set(first) == {"motor", "fontes_sha256", "bibliotecas", "assinatura"}
    assert len(first["assinatura"]) == 64
    assert set(first["fontes_sha256"]) == {
        "tone",
        "features",
        "autoadjust",
        "presets",
        "color",
        "develop",
        "geometry",
        "detail",
    }
    assert {"rawpy", "libraw", "numpy", "Pillow"} <= set(first["bibliotecas"])
    text = json.dumps(first)
    assert "\\\\" not in text and "/" not in text
    first["fontes_sha256"]["tone"] = "x"
    assert engine.signature()["fontes_sha256"]["tone"] != "x"
    assert engine.source_hash(b"a\r\nb\n") == engine.source_hash(b"a\nb\n")
    assert engine.source_hash(b"a\nb\n") != engine.source_hash(b"a\nc\n")


# Imported by develop only for its own batch command, which photoqa never calls.
NOT_ENGINE = {"groups", "gallery", "inventory"}


def test_every_module_the_engine_reaches_is_in_the_signature():
    """A new engine module left out of SOURCES would change results without changing the motor."""
    signed = {Path(module.__file__).stem for module in engine.SOURCES}
    reached = set()
    for module in engine.SOURCES:
        for node in ast.walk(ast.parse(Path(module.__file__).read_text("utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.level or node.module == "fotolote"):
                named = (
                    [node.module] if node.level and node.module else [a.name for a in node.names]
                )
                reached |= {name.split(".")[0] for name in named}
    assert reached - NOT_ENGINE <= signed


@pytest.mark.parametrize("kind", ["normal", "contraluz", "palco"])
def test_automatic_matches_the_product_for_one_photo(tmp_path, kind):
    from fotolote import features, session, tone

    class NoDetector:
        available = False

    blob = jpeg(scene(3, kind=kind), iso=3200)
    path = tmp_path / "a.jpg"
    path.write_bytes(blob)
    thumb = features.linear_thumbnail(path, "jpeg")
    measured = features.measure(path, "jpeg", thumb=thumb)
    product = session._automatic_proposals({1: (thumb, measured)}, (), NoDetector())[1]
    result = engine.automatic(blob, "JPEG")
    assert result["controles"] == tone.normalize_controls(product["controls"])
    assert result["revisao"] == product["review"]
    assert result["medidas"] == measured


def test_render_is_deterministic_srgb_without_exif(before):
    controls = engine.automatic(before, "JPEG")["controles"]
    one = engine.render(before, "JPEG", controls)
    assert one == engine.render(before, "JPEG", controls)
    with Image.open(io.BytesIO(one)) as image:
        assert image.size == (900, 600)
        assert image.info["icc_profile"]
        assert not image.getexif()
    with Image.open(io.BytesIO(engine.render(before, "JPEG", controls, max_side=300))) as small:
        assert max(small.size) <= 300


def test_render_uses_a_fixed_profile_date(before):
    with Image.open(io.BytesIO(engine.render(before, "JPEG", NEUTRAL))) as image:
        assert image.info["icc_profile"][24:36] == b"\x07\xd0\0\x01\0\x01\0\0\0\0\0\0"


def recipe(**controls):
    return {
        "esquema": "fotolote-modelo",
        "versao": 1,
        "modelo": {"nome": "r", "controles": controls},
    }


def test_recipe_validation_and_resolution():
    model = engine.validate_recipe(recipe(exposure_ev={"op": "somar", "valor": 0.5}))
    out = engine.resolve_recipe(NEUTRAL, model, 1.0, 100)
    assert out["exposure_ev"] == 0.5
    for bad in (
        recipe(exposure_ev={"op": "definir", "valor": 9}),
        recipe(magia={"op": "definir", "valor": 0}),
        {**recipe(), "versao": 4},
        None,
    ):
        with pytest.raises(QAError):
            engine.validate_recipe(bad)
    with pytest.raises(QAError):
        engine.resolve_recipe(NEUTRAL, model, 2.0, 100)


def test_a_version_2_recipe_brings_manual_detail_and_thumbnails_leave_it_out():
    """F30: manual detail is only real at full size, so thumbnail comparisons drop it."""
    spec = {"detail_luma": {"op": "definir", "valor": {"amount": 1.0}}}
    model = engine.validate_recipe({**recipe(**spec), "versao": 2})
    out = engine.resolve_recipe(NEUTRAL, model, 1.0, 100)
    assert out["detail"]["luma"]["amount"] == 1.0
    reduced = engine.thumbnail_controls({**out, "denoise": 0.4, "sharpen": 0.4})
    assert "detail" not in reduced
    assert reduced["denoise"] == reduced["sharpen"] == 0.0
    assert reduced["exposure_ev"] == out["exposure_ev"]
    assert "detail" in out  # the recipe itself is not touched


@pytest.mark.parametrize(
    "blob, fmt",
    [(b"not an image", "JPEG"), (b"", "JPEG"), (b"xx", "NEF")],
)
def test_broken_input_is_a_qa_error_without_path(blob, fmt):
    for call in (engine.automatic, engine.base_thumbnail):
        with pytest.raises(QAError) as info:
            call(blob, fmt)
        assert os.sep not in str(info.value)
    with pytest.raises(QAError):
        engine.render(blob, fmt, NEUTRAL)


def test_unknown_profile_and_format_are_pending(base_linear):
    for call in (engine.base_thumbnail, engine.automatic):
        with pytest.raises(PendingPair) as info:
            call(jpeg(base_linear, icc=False), "JPEG")
        assert info.value.reason == "perfil_indeterminado"
    with pytest.raises(PendingPair) as info:
        engine.base_thumbnail(b"x", "PNG")
    assert info.value.reason == "formato_nao_suportado"
    with pytest.raises(QAError):
        engine.render(jpeg(base_linear), "JPEG", NEUTRAL, max_side=0)


def test_nef_goes_through_the_engine_with_mocked_rawpy(monkeypatch, base_linear):
    import rawpy

    pixels = (base_linear[::2, ::2] * 65535).astype(np.uint16)
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    Image.new("RGB", (8, 6)).save(buf, format="TIFF", exif=exif.tobytes())
    fake = buf.getvalue()

    class Sizes:
        width, height = 450, 300
        raw_width, raw_height = 450, 300

    class FakeRaw:
        sizes = Sizes()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def postprocess(self, **kwargs):
            if kwargs["output_bps"] == 16:
                assert kwargs["gamma"] == (1, 1)
                return pixels
            return np.asarray(encode8(pixels.astype(np.float32) / 65535))

    monkeypatch.setattr(rawpy, "imread", lambda stream: FakeRaw())
    assert engine.base_thumbnail(fake, "NEF", 512).shape == (300, 450, 3)
    assert engine.automatic(fake, "NEF")["controles"]["exposure_ev"] is not None
    with Image.open(io.BytesIO(engine.render(fake, "NEF", NEUTRAL))) as image:
        assert image.size == (450, 300)
    final = jpeg(edit(pixels.astype(np.float32) / 65535, exposure_ev=0.5))
    record = measure(fake, final, "NEF")
    assert record["base"] == "nef_neutro"
    assert record["entrada"]["familia_camera"] == "D750"
    assert record["geometria"]["estado"] == "identica"
    assert abs(values(record)["exposicao"] - 0.5) <= 0.1


# pairing ------------------------------------------------------------------------------------


def test_identity_record_shape_and_privacy(base_linear):
    blob = jpeg(base_linear, model="NIKON D7000", iso=800, when="2026:05:04 10:11:12")
    record = measure(blob, jpeg(base_linear))
    assert record["metodo"] == pairing.METHOD_VERSION
    assert record["base"] == "jpeg_camera"
    assert record["pb"] is False
    assert record["geometria"]["estado"] == "identica"
    assert record["geometria"]["caixa"] == [0.0, 0.0, 1.0, 1.0]
    assert record["entrada"]["familia_camera"] == "D7000"
    assert record["entrada"]["faixa_iso"] == "401_1600"
    assert set(record["comparacoes"]) == {"final_vs_base", "auto_vs_base", "final_vs_auto"}
    for comparison in record["comparacoes"].values():
        assert tuple(comparison) == pairing.AXES
    for axis in ("exposicao", "sombras", "realces", "contraste", "calor", "matiz"):
        assert abs(values(record)[axis]) <= 0.1, axis
    assert abs(values(record)["ruido"]) <= 0.2
    assert abs(values(record)["borda"]) <= 0.2
    assert values(record)["recorte"] == 1.0
    assert record["comparacoes"]["auto_vs_base"]["ruido"] == {
        "valor": None,
        "motivo": "nao_medido",
    }
    assert len(record["privado"]["dhash"]) == 64
    assert record["privado"]["captura"] > 0
    public = json.dumps({k: v for k, v in record.items() if k != "privado"}, allow_nan=False)
    assert "NIKON" not in public and "2026" not in public
    assert record["privado"]["dhash"] not in public
    assert record == measure(blob, jpeg(base_linear))


def test_sources_are_not_modified_and_family_labels(base_linear):
    blob = bytearray(jpeg(base_linear, model="SEGREDO X100", iso=None))
    copy = bytes(blob)
    record = measure(bytes(blob), bytes(blob))
    assert bytes(blob) == copy
    assert record["entrada"]["familia_camera"] == "outra"
    assert record["entrada"]["iso"] is None
    assert record["entrada"]["faixa_iso"] == "desconhecida"
    assert record["privado"]["captura"] is None
    assert "SEGREDO" not in json.dumps(record)


@pytest.mark.parametrize("ev", [1.0, -1.0])
def test_exposure_is_recovered(before, base_linear, ev):
    record = measure(before, jpeg(edit(base_linear, exposure_ev=ev)))
    assert record["geometria"]["estado"] == "identica"
    got = values(record)
    assert abs(got["exposicao"] - ev) <= 0.1
    assert abs(got["calor"]) < 6
    assert abs(got["ruido"]) <= 0.2
    assert abs(got["borda"]) <= 0.2
    assert record["fracao_local"] <= 0.05


def test_tone_and_colour_axes_have_the_right_sign(before, base_linear):
    lifted = values(measure(before, jpeg(edit(base_linear, shadows=0.6))))
    assert lifted["sombras"] > 0.05
    assert abs(lifted["calor"]) < 3 and abs(lifted["matiz"]) < 3
    assert lifted["contraste"] < -0.1
    warm = values(measure(before, jpeg(edit(base_linear, temperature=0.8))))
    assert warm["calor"] > 4
    assert abs(warm["exposicao"]) <= 0.15 and abs(warm["contraste"]) <= 0.15
    lum = base_linear @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    rich = np.clip(lum[..., None] + (base_linear - lum[..., None]) * 1.6, 0, 1)
    saturated = values(measure(before, jpeg(rich)))
    assert saturated["saturacao"] > 0.3
    assert abs(saturated["exposicao"]) <= 0.1
    harder = 0.18 * (np.maximum(lum, 1e-5) / 0.18) ** 1.25
    contrasted = values(
        measure(before, jpeg(base_linear * (harder / np.maximum(lum, 1e-5))[..., None]))
    )
    assert contrasted["contraste"] > 0.2


def test_known_crop_with_bright_background(base_linear):
    lin = base_linear.copy()
    lin[:, :180] = np.clip(lin[:, :180] * 3 + 0.8, 0, 1)
    blob = jpeg(lin)
    cropped = edit(lin[90:540, 240:840], exposure_ev=0.6)
    record = measure(blob, jpeg(cropped))
    assert record["geometria"]["estado"] == "recorte"
    box = record["geometria"]["caixa"]
    expected = [240 / 900, 90 / 600, 840 / 900, 540 / 600]
    assert max(abs(a - b) for a, b in zip(box, expected, strict=True)) <= 0.015
    assert abs(values(record)["exposicao"] - 0.6) <= 0.1
    assert values(record)["recorte"] == pytest.approx(0.5, abs=0.02)
    assert record["comparacoes"]["final_vs_base"]["ruido"]["motivo"] == "escala"


def test_crop_to_another_shape(before, base_linear):
    record = measure(before, jpeg(base_linear[30:570, 200:560]))
    assert record["geometria"]["estado"] == "recorte"
    box = record["geometria"]["caixa"]
    expected = [200 / 900, 30 / 600, 560 / 900, 570 / 600]
    assert max(abs(a - b) for a, b in zip(box, expected, strict=True)) <= 0.015


def test_resized_final_keeps_exposure_and_refuses_detail(before, base_linear):
    small = encode8(edit(base_linear, exposure_ev=0.5)).resize((600, 400), Image.LANCZOS)
    record = measure(before, jpeg(small))
    assert record["geometria"]["estado"] == "identica"
    assert abs(values(record)["exposicao"] - 0.5) <= 0.1
    for axis in ("ruido", "borda"):
        assert record["comparacoes"]["final_vs_base"][axis] == {"valor": None, "motivo": "escala"}


def assert_incomparable(record, reason=None):
    assert record["geometria"]["estado"] == "incomparavel"
    motive = record["geometria"]["motivo"]
    if reason:
        assert motive == reason
    for comparison in record["comparacoes"].values():
        for axis in comparison.values():
            assert axis == {"valor": None, "motivo": motive}
    assert record["equivalente"] is None
    assert record["canais"] is None and record["percentis"] is None
    assert record["distancia_lab"] is None


def test_rotation_mirror_and_other_photo_are_incomparable(before, base_linear):
    image = encode8(base_linear)
    rotated = image.rotate(5, Image.BICUBIC).crop((60, 45, 840, 555))
    assert_incomparable(measure(before, jpeg(rotated)))
    assert_incomparable(measure(before, jpeg(image.rotate(5, Image.BICUBIC))))
    assert_incomparable(measure(before, jpeg(base_linear[:, ::-1].copy())))
    assert_incomparable(measure(before, jpeg(scene(99))), "geometria_nao_validada")


def test_flat_and_repetitive_pictures_never_give_a_false_crop():
    flat = np.full((400, 600, 3), 0.2, np.float32)
    assert_incomparable(measure(jpeg(flat), jpeg(flat)), "textura_insuficiente")
    yy, xx = np.mgrid[0:600, 0:900]
    for pattern in ((xx // 30) % 2, ((xx // 40) + (yy // 40)) % 2):
        lin = np.repeat((0.05 + 0.4 * pattern)[..., None], 3, axis=-1).astype(np.float32)
        assert_incomparable(measure(jpeg(lin), jpeg(lin[120:480, 240:780])))


def test_black_and_white(before, base_linear):
    record = measure(before, jpeg(edit(base_linear, bw=True, exposure_ev=0.5)))
    assert record["pb"] is True
    for name in ("final_vs_base", "final_vs_auto"):
        for axis in ("calor", "matiz", "saturacao"):
            assert record["comparacoes"][name][axis] == {"valor": None, "motivo": "pb"}
    assert record["comparacoes"]["auto_vs_base"]["calor"]["valor"] is not None
    assert abs(values(record)["exposicao"] - 0.5) <= 0.1
    assert "temperature" not in record["equivalente"]["controles"]
    other = measure(before, jpeg(edit(scene(99), bw=True)))
    assert other["pb"] is True and other["geometria"]["estado"] == "incomparavel"


def test_local_block_does_not_move_exposure(before, base_linear):
    lin = edit(base_linear, exposure_ev=0.3)
    lin[60:360, 90:450] = np.clip(lin[60:360, 90:450] * 2.5, 0, 1)
    record = measure(before, jpeg(lin))
    assert abs(values(record)["exposicao"] - 0.3) <= 0.1
    assert record["fracao_local"] == pytest.approx(0.2, abs=0.08)


def test_extensive_local_edit_is_incomparable(before, base_linear):
    lin = base_linear.copy()
    lin[:, :300] = np.clip(lin[:, :300] * 4, 0, 1)
    lin[:, 600:] = lin[:, 600:] * 0.25
    assert_incomparable(measure(before, jpeg(lin)), "edicao_local_extensa")


def test_no_valid_area_is_incomparable(before, base_linear):
    blown = np.clip(base_linear * 60, 0, 1)
    record = measure(before, jpeg(blown))
    assert record["geometria"]["estado"] == "incomparavel"
    lin = base_linear.copy()
    lin[..., 0] = 1.0
    assert_incomparable(measure(jpeg(lin), jpeg(lin)), "area_valida_insuficiente")


def noisy(linear, sigma, seed=5):
    pixels = np.asarray(encode8(linear), np.float32)
    pixels += np.random.default_rng(seed).normal(0, sigma, pixels.shape[:2])[..., None]
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "RGB")


def test_noise_and_blur_are_measured(base_linear):
    source = jpeg(noisy(base_linear, 2.0, seed=4))
    original = Image.open(io.BytesIO(source)).convert("RGB")
    more = Image.fromarray(
        np.clip(
            np.asarray(original, np.float32)
            + np.random.default_rng(8).normal(0, 4, (600, 900))[..., None],
            0,
            255,
        ).astype(np.uint8),
        "RGB",
    )
    assert values(measure(source, jpeg(more)))["ruido"] > 0.4
    soft = values(measure(source, jpeg(original.filter(ImageFilter.GaussianBlur(1.2)))))
    assert soft["borda"] < -0.3
    assert soft["ruido"] < -0.3


def test_strong_compression_refuses_detail(before, base_linear):
    record = measure(before, jpeg(base_linear, quality=60))
    for axis in ("ruido", "borda"):
        assert record["comparacoes"]["final_vs_base"][axis]["motivo"] == "compressao"
    assert record["geometria"]["estado"] == "identica"


def test_clipping_reports_the_worst_channel(before, base_linear):
    lin = base_linear.copy()
    lin[100:250, 100:400, 0] = 1.0
    record = measure(before, jpeg(lin))
    channels = record["canais"]["estouro"]["final_vs_base"]
    assert channels[0] == pytest.approx(150 * 300 / (900 * 600), abs=0.02)
    assert values(record)["estouro"] == max(channels)


def test_orientation_of_the_before_is_applied(base_linear):
    turned = encode8(base_linear).transpose(Image.ROTATE_90)
    blob = jpeg(turned, orientation=6)
    record = measure(blob, jpeg(edit(base_linear, exposure_ev=0.4)))
    assert record["geometria"]["estado"] == "identica"
    assert abs(values(record)["exposicao"] - 0.4) <= 0.1


def test_equivalent_recovers_applied_controls(before, base_linear):
    record = measure(before, jpeg(edit(base_linear, exposure_ev=0.7, temperature=0.4)))
    found = record["equivalente"]["controles"]
    assert set(found) == {
        "exposure_ev",
        "shadows",
        "highlights",
        "whites",
        "blacks",
        "temperature",
    }
    assert found["exposure_ev"]["valor"] == pytest.approx(0.7, abs=0.2)
    assert found["temperature"]["valor"] == pytest.approx(0.4, abs=0.15)
    for item in found.values():
        low, high = item["faixa"]
        assert low <= item["valor"] <= high
    assert record["equivalente"]["residuo_ev"] <= 0.1
    assert math.isfinite(record["distancia_lab"]["base"])


def test_pending_and_errors_follow_the_adapter(before, base_linear):
    with pytest.raises(PendingPair) as info:
        measure(before, jpeg(base_linear, icc=False))
    assert info.value.reason == "perfil_indeterminado"
    with pytest.raises(PendingPair):
        pairing.measure_pair(before, "JPEG", before, max_pixels=1000)
    with pytest.raises(QAError):
        measure(b"garbage", before)


@pytest.mark.parametrize("ev", [0.5, -0.5])
def test_exposure_alone_does_not_change_detail_of_a_noisy_original(base_linear, ev):
    source = jpeg(noisy(base_linear, 2.0, seed=4))
    decoded = engine.linearize8(np.asarray(Image.open(io.BytesIO(source)).convert("RGB")))
    got = values(measure(source, jpeg(edit(decoded, exposure_ev=ev))))
    assert abs(got["ruido"]) <= 0.25
    assert abs(got["borda"]) <= 0.2


# F40-REPAIR-BEGIN
@pytest.fixture
def tone_only(monkeypatch):
    """Skip the control search, a fifth of the run, where only the tone axes matter."""
    monkeypatch.setattr(pairing, "_equivalent", lambda *args: None)


@pytest.mark.parametrize("ev", [-2.0, -1.0, -0.5, 0.5, 1.0, 2.0])
def test_exposure_alone_does_not_change_colour_axes(tone_only, before, base_linear, ev):
    got = values(measure(before, jpeg(edit(base_linear, exposure_ev=ev))))
    assert abs(got["saturacao"]) <= 0.05, got
    assert abs(got["calor"]) <= 0.5 and abs(got["matiz"]) <= 0.5, got


@pytest.mark.parametrize("seed", [1, 3, 7])
@pytest.mark.parametrize("share", [0.15, 0.25, 0.33])
def test_large_local_edit_withholds_tone_shape_but_keeps_exposure(tone_only, seed, share):
    linear = scene(seed)
    edited = linear.copy()
    edited[:, : round(900 * share)] = np.clip(edited[:, : round(900 * share)] * 2, 0, 1)
    record = measure(jpeg(linear), jpeg(edited))
    assert record["geometria"]["estado"] == "identica"
    for name in ("final_vs_base", "final_vs_auto"):
        cells = record["comparacoes"][name]
        if record["fracao_local"] > pairing.LOCAL_SHAPE_LIMIT:
            for axis in ("contraste", "sombras", "realces"):
                assert cells[axis] == {"valor": None, "motivo": "edicao_local"}, axis
    got = values(record)
    assert got["exposicao"] is None or abs(got["exposicao"]) <= 0.1, got
    assert got["contraste"] is None or abs(got["contraste"]) <= 0.15, got


def test_lab_distances_share_one_mask(monkeypatch, base_linear):
    """The automatic edit clips the bright side; both distances must skip it."""
    linear = base_linear * 0.2
    linear[:, 360:] = np.clip(base_linear[:, 360:] + 0.3, 0, 0.8)
    final = linear.copy()
    final[:, 360:] *= 0.75
    real = engine.automatic

    def brighter(blob, fmt):
        return {**real(blob, fmt), "controles": {**NEUTRAL, "exposure_ev": 2.0}}

    monkeypatch.setattr(engine, "automatic", brighter)
    record = measure(jpeg(linear), jpeg(final))
    assert record["geometria"]["estado"] == "identica"
    assert record["distancia_lab"]["base"] < 1.0, record["distancia_lab"]


def test_equivalent_flags_a_control_at_its_limit(before, base_linear):
    record = measure(before, jpeg(edit(base_linear, temperature=1.0, exposure_ev=0.5)))
    found = record["equivalente"]["controles"]
    assert found["temperature"]["no_limite"] is True
    assert found["exposure_ev"]["no_limite"] is False
    assert record["metodo"] == "photoqa-pairing-v2"


# F40-REPAIR-END
