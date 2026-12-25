"""F44: filtros em faixas e conferência leve, com os mesmos pixels e os mesmos bytes."""

import io

import numpy as np
import pytest
from PIL import Image, ImageCms

from fotolote import export, tone
from photoqa.core import inspect as qa_inspect

STRIP = 160
BOTH = ("srgb", "adobe_rgb")


def write_photo(path, width, height):
    """Detalhe fino em toda a foto, para que qualquer emenda de faixa apareça."""
    rng = np.random.default_rng(height)
    ys, xs = np.mgrid[0:height, 0:width]
    base = 60 + ((xs // 3 + ys // 2) % 2) * 110 + (ys % 7) * 5
    pixels = np.stack([base, base[::-1], base[:, ::-1]], axis=-1)
    pixels = np.clip(pixels + rng.integers(-30, 31, pixels.shape), 0, 255).astype(np.uint8)
    exif = Image.Exif()
    exif.get_ifd(34665).update({40961: 1})
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=95, subsampling=0)
    return path


def recipe(**changes):
    return {**tone.neutral(), "exposure_ev": 0.4, "denoise": 0.8, "sharpen": 1.2, **changes}


def whole(path, controls):
    linear = export.load_full_linear(path, "jpeg")
    return tone.apply(export.geometry.apply(linear, controls.get("geometry")), controls)


def spy_on_tone(monkeypatch):
    rows = []
    real = tone.apply

    def spy(linear, controls):
        rows.append(linear.shape[0])
        return real(linear, controls)

    monkeypatch.setattr(tone, "apply", spy)
    return rows


def test_render_never_filters_more_than_one_strip_and_its_margins(tmp_path, monkeypatch):
    path = write_photo(tmp_path / "a.jpg", 64, 901)
    rows = spy_on_tone(monkeypatch)
    export.render_linear(path, "jpeg", recipe())
    assert max(rows) <= STRIP + 2 * tone.DETAIL_MARGIN
    assert len(rows) == 6


@pytest.mark.parametrize("height", [20, 159, 160, 161, 191, 321, 901])
@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"denoise": 0.0},
        {"sharpen": 0.0},
        {"bw": True},
        {"denoise": 1.0, "sharpen": 2.0, "shadows": 0.4, "highlights": -0.5},
    ],
)
def test_strips_give_the_pixels_of_the_whole_photo(tmp_path, height, changes):
    path = write_photo(tmp_path / "a.jpg", 96, height)
    controls = recipe(**changes)
    result = export.render_linear(path, "jpeg", controls)
    expected = whole(path, controls)
    assert result.dtype == expected.dtype and result.shape == expected.shape
    assert np.array_equal(result, expected)


@pytest.mark.parametrize(
    "geo",
    [
        {"rotate_deg": 3.0, "crop": None},
        {"rotate_deg": 0.0, "crop": [0.1, 0.07, 0.83, 0.91]},
        {"rotate_deg": -2.0, "crop": [0.05, 0.1, 0.9, 0.95]},
    ],
)
def test_strips_give_the_same_pixels_after_turn_and_crop(tmp_path, geo):
    path = write_photo(tmp_path / "a.jpg", 200, 700)
    controls = recipe(geometry=geo, bw=True)
    assert np.array_equal(export.render_linear(path, "jpeg", controls), whole(path, controls))


@pytest.mark.parametrize("color_space", BOTH)
def test_the_jpeg_is_identical_byte_by_byte(tmp_path, color_space):
    path = write_photo(tmp_path / "a.jpg", 128, 613)
    controls = recipe()
    made = [
        export.encode_jpeg(linear, "pen_drive", color_space, None, "", "")[0]
        for linear in (export.render_linear(path, "jpeg", controls), whole(path, controls))
    ]
    assert made[0] == made[1]


def test_manual_detail_keeps_its_own_path(tmp_path, monkeypatch):
    path = write_photo(tmp_path / "a.jpg", 96, 613)
    manual = tone.normalize_detail_family("sharpen", {"amount": 0.5})
    controls = recipe(detail={"sharpen": manual})
    rows = spy_on_tone(monkeypatch)
    export.render_linear(path, "jpeg", controls)
    assert rows == [613]


# ------------------------------------------------------------------------------ conferência


def save_with(path, icc, size=(40, 30)):
    Image.new("RGB", size, (90, 120, 150)).save(path, "JPEG", icc_profile=icc)
    return path


@pytest.mark.parametrize("size", [(40, 30), (5200, 5000)])
def test_validation_refuses_a_profile_that_is_not_ours(tmp_path, size):
    other = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    path = save_with(tmp_path / "outro.jpg", other, size)
    with pytest.raises(export.ExportError):
        export.validate_output(path, size)


def test_validation_refuses_our_profile_with_one_byte_changed(tmp_path):
    icc = bytearray(export.srgb_profile())
    icc[-1] ^= 1
    path = save_with(tmp_path / "quase.jpg", bytes(icc))
    with pytest.raises(export.ExportError):
        export.validate_output(path, (40, 30))


@pytest.mark.parametrize("profile", [export.srgb_profile, export.adobe_rgb_profile])
def test_validation_accepts_our_profiles_without_converting_colours(tmp_path, monkeypatch, profile):
    path = save_with(tmp_path / "nosso.jpg", profile())

    def no_conversion(*args, **kwargs):
        raise AssertionError("a conferência não converte cor")

    monkeypatch.setattr(ImageCms, "profileToProfile", no_conversion)
    export.validate_output(path, (40, 30))


def test_validation_refuses_truncated_turned_grey_and_png(tmp_path):
    icc = export.srgb_profile()
    good = save_with(tmp_path / "boa.jpg", icc, (400, 300))
    cut = tmp_path / "cortada.jpg"
    cut.write_bytes(good.read_bytes()[:-200])
    turned = tmp_path / "girada.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (400, 300)).save(turned, "JPEG", icc_profile=icc, exif=exif)
    grey = tmp_path / "cinza.jpg"
    Image.new("L", (400, 300)).save(grey, "JPEG", icc_profile=icc)
    png = tmp_path / "png.jpg"
    Image.new("RGB", (400, 300)).save(png, "PNG", icc_profile=icc)
    export.validate_output(good, (400, 300))
    for path in (cut, turned, grey, png):
        with pytest.raises(export.ExportError):
            export.validate_output(path, (400, 300))


@pytest.mark.parametrize(
    "color_space,icc", [("srgb", export.srgb_profile), ("adobe_rgb", export.adobe_rgb_profile)]
)
def test_the_profile_written_is_ours_and_converts_to_srgb(tmp_path, color_space, icc):
    """A prova que saiu da conferência de cada foto."""
    linear = np.full((16, 16, 3), (0.20, 0.10, 0.05), np.float32)
    data, _size = export.encode_jpeg(linear, "pen_drive", color_space, None, "", "")
    path = tmp_path / "cor.jpg"
    path.write_bytes(data)
    assert qa_inspect(path)["icc_valid"]
    with Image.open(io.BytesIO(data)) as image:
        assert image.info["icc_profile"] == icc()
        shown = ImageCms.profileToProfile(
            image,
            ImageCms.ImageCmsProfile(io.BytesIO(icc())),
            ImageCms.createProfile("sRGB"),
            outputMode="RGB",
        )
    expected = np.asarray(export.develop.encode(linear), np.int16)
    assert np.abs(np.asarray(shown, np.int16) - expected).max() <= 3
