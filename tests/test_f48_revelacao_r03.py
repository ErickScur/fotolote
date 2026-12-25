"""F48: a camera JPEG in Adobe RGB with no profile is read when the EXIF declares it (R03)."""

import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from fotolote import color, develop, features, inventory, preview
from photoqa import engine

SYSTEM_ADOBE = Path("/System/Library/ColorSync/Profiles/AdobeRGB1998.icc")
PATCHES = [(200, 40, 40), (40, 180, 60), (50, 60, 190), (128, 128, 128), (230, 200, 90)]


def write(path, *, space=65535, interop="R03", icc=None):
    """A camera-like JPEG of flat colour patches, with the colour declaration asked for."""
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    sub = {36867: "2026:06:15 18:00:00", 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0}
    if space is not None:
        sub[40961] = space
    if interop is not None:
        sub[40965] = {1: interop, 2: b"0100"}
    exif[34665] = sub
    pixels = np.repeat(np.array([PATCHES], np.uint8), 64, axis=1)
    pixels = np.repeat(pixels, 64, axis=0)
    options = {"icc_profile": icc} if icc else {}
    Image.fromarray(pixels, "RGB").save(
        path, "JPEG", exif=exif, quality=96, subsampling=0, **options
    )
    return path


def srgb_of(path):
    with Image.open(path) as image:
        return np.asarray(color.convert(image, True)[0]).astype(int)


READERS = {
    "convert": srgb_of,
    "develop": lambda path: develop.load_linear(path, "jpeg", 320),
    "features": lambda path: features.linear_thumbnail(path, "jpeg", 320),
    "preview": lambda path: preview._load_proxy_linear(path, "jpeg", 2400, native=True),
    "qa": lambda path: engine.base_thumbnail(path.read_bytes(), "JPEG", 320),
}


@pytest.mark.parametrize("space", [65535, None])
@pytest.mark.parametrize("reader", READERS)
def test_r03_gives_the_pixels_of_the_same_file_with_the_profile(tmp_path, reader, space):
    bare = write(tmp_path / "_DSC0001.JPG", space=space)
    with_profile = write(tmp_path / "com_perfil.jpg", space=space, icc=color.ADOBE_RGB.tobytes())
    assert np.array_equal(READERS[reader](bare), READERS[reader](with_profile))


def test_the_conversion_follows_the_adobe_rgb_definition(tmp_path):
    """Independent arithmetic: gamma 563/256, then the D65 matrices of both spaces."""
    path = write(tmp_path / "_DSC0001.JPG")
    with Image.open(path) as image:
        coded = np.asarray(image.convert("RGB"), dtype=np.float64)[32, 32::64] / 255
    adobe = [[0.57667, 0.18556, 0.18823], [0.29734, 0.62736, 0.07529], [0.02703, 0.07069, 0.99134]]
    to_srgb = [[3.24045, -1.53714, -0.49853], [-0.96927, 1.87601, 0.04156],
               [0.05564, -0.20403, 1.05723]]  # fmt: skip
    linear = np.clip(coded ** (563 / 256) @ np.array(adobe).T @ np.array(to_srgb).T, 0, 1)
    srgb = np.where(linear <= 0.0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - 0.055)
    assert np.abs(srgb_of(path)[32, 32::64] - srgb * 255).max() <= 2
    assert np.abs(srgb_of(path)[32, 32::64] - coded * 255).max() > 15  # not read as sRGB


@pytest.mark.skipif(not SYSTEM_ADOBE.is_file(), reason="perfil Adobe RGB do sistema ausente")
def test_the_built_profile_matches_the_system_one(tmp_path):
    bare = write(tmp_path / "a.jpg")
    system = write(tmp_path / "b.jpg", icc=SYSTEM_ADOBE.read_bytes())
    assert np.abs(srgb_of(bare) - srgb_of(system)).max() <= 1


@pytest.mark.parametrize(
    "declaration",
    [
        {"space": 65535, "interop": None},
        {"space": None, "interop": None},
        {"space": 65535, "interop": "R98"},
        {"space": 2, "interop": "THM"},
    ],
)
def test_the_name_alone_is_not_enough(tmp_path, declaration):
    path = write(tmp_path / "_DSC0001.JPG", **declaration)
    with Image.open(path) as image, pytest.raises(ValueError):
        color.convert(image, True)


def test_r03_still_needs_a_camera(tmp_path):
    path = write(tmp_path / "_DSC0001.JPG")
    with Image.open(path) as image, pytest.raises(ValueError):
        color.convert(image, False)


def test_declared_srgb_wins_and_is_not_converted(tmp_path):
    path = write(tmp_path / "a.jpg", space=1, interop="R03")
    with Image.open(path) as image:
        assert np.array_equal(srgb_of(path), np.asarray(image.convert("RGB")))


def test_the_built_profile_is_the_same_every_time():
    profile = ImageCms.ImageCmsProfile(io.BytesIO(color.ADOBE_RGB.tobytes()))
    assert ImageCms.getProfileDescription(profile).strip() == "Adobe RGB (1998) compativel"


def test_an_r03_folder_opens_without_read_failures(tmp_path):
    write(tmp_path / "_DSC0001.JPG")
    data = inventory.inventory(tmp_path, "s")
    assert data["errors"] == {} and data["summary"]["selected"] == 1
