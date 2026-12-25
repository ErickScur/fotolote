"""F48: one NEF development for the whole program, header-only dimensions, truncated NEF.

The NEF here is synthetic (an uncompressed Bayer sensor laid out as Nikon does) and is read by
the real LibRaw; only a real NEF proves colour, camera tables and compressed data.
"""

import struct

import numpy as np
import pytest
import rawpy
import tifffile
from PIL import Image

from fotolote import color, develop, export, features, inventory, preview
from photoqa import engine

WIDTH, HEIGHT = 600, 400
# names given by the program before F48 (commit 5c83bb4), the same then for both kinds
KEYS_BEFORE = (
    "fotolote-63b5c6b6cf3f0373b78388a3559dc66e",
    "3f202e8563b9bcc865fe198f5a2b5c31",
    "fotolote-9b85fc13ee1d82752c1ac7fe2db1adb4",
)


def write_nef(path, level=58000, extra_dir=False):
    """A grey ramp ending just below white, where LibRaw's default would raise the light."""
    ramp = np.linspace(level // 8, level, WIDTH).astype(np.uint16)
    with tifffile.TiffWriter(path) as tif:
        tif.write(
            np.zeros((12, 16, 3), np.uint8),
            photometric="rgb",
            subifds=2 if extra_dir else 1,
            metadata=None,
            extratags=[
                (271, "s", 0, "NIKON CORPORATION", True),
                (272, "s", 0, "NIKON D750", True),
            ],
        )
        tif.write(
            np.tile(ramp, (HEIGHT, 1)),
            photometric=32803,
            rowsperstrip=HEIGHT if extra_dir else 50,  # one strip: a LONG byte count
            metadata=None,
            extratags=[(33421, "H", 2, (2, 2), True), (33422, "B", 4, (0, 1, 1, 2), True)],
        )
        if extra_dir:  # one more SubIFD, after the sensor, as the camera preview of a NEF
            tif.write(np.zeros((24, 32, 3), np.uint8), photometric="rgb", metadata=None)
    return path


def developed(path, **change):
    """What LibRaw itself gives with the laboratory's setting, as linear mean."""
    params = {
        "use_camera_wb": True,
        "no_auto_bright": True,
        "output_bps": 16,
        "gamma": (1, 1),
        "output_color": rawpy.ColorSpace.sRGB,
        "adjust_maximum_thr": 0.0,
    }
    with rawpy.imread(str(path)) as raw:
        return float(raw.postprocess(**{**params, **change}).mean()) / 65535


def engine_linear(path):
    return engine._full_linear(path.read_bytes(), "nef", engine.MAX_SIDE)


PATHS = {
    "develop": lambda path: develop.load_linear(path, "nef", 4096),
    "features": lambda path: features.linear_thumbnail(path, "nef", 4096),
    "preview": lambda path: preview._load_proxy_linear(path, "nef", 4096),
    "qa": engine_linear,
}


@pytest.mark.parametrize("name", PATHS)
def test_every_path_develops_the_nef_without_raising_the_white(tmp_path, name):
    path = write_nef(tmp_path / "a.nef")
    expected = developed(path)
    assert developed(path, adjust_maximum_thr=0.75) > expected + 0.02  # the file tells them apart
    assert float(PATHS[name](path).mean()) == pytest.approx(expected, abs=0.005)


def test_the_qa_develops_the_nef_exactly_as_the_program(tmp_path):
    path = write_nef(tmp_path / "a.nef")
    assert np.array_equal(engine_linear(path), develop.load_linear(path, "nef", engine.MAX_SIDE))


@pytest.mark.parametrize("half_size", [True, False])
def test_the_single_setting(half_size):
    assert color.nef_params(half_size) == {
        "half_size": half_size,
        "use_camera_wb": True,
        "use_auto_wb": False,
        "no_auto_bright": True,
        "output_bps": 16,
        "gamma": (1, 1),
        "output_color": rawpy.ColorSpace.sRGB,
        "adjust_maximum_thr": 0.0,
    }


def test_the_nef_has_its_own_engine_version_and_the_jpeg_one_stays():
    assert export.ENGINE_VERSION == "fotolote-export-2"
    assert color.NEF_VERSION == "fotolote-nef-2"


def test_only_the_nef_preview_keys_change(tmp_path):
    cache = preview.ProxyCache(tmp_path / "cache")

    def keys(kind):
        return (
            cache._cache_key("0" * 64, "after", {}, kind=kind),
            cache.thumbnail_tag("0" * 64, kind=kind),
            cache._cache_key("0" * 64, "after", {}, size=2400, kind=kind),
        )

    assert keys("jpeg") == KEYS_BEFORE
    assert all(new != old for new, old in zip(keys("nef"), KEYS_BEFORE, strict=True))


@pytest.mark.parametrize("keep", [0.9, 0.5, 0.05])
def test_a_truncated_nef_is_a_read_failure_already_by_its_header(tmp_path, keep):
    whole = write_nef(tmp_path / "inteira.nef").read_bytes()
    folder = tmp_path / "evento"
    folder.mkdir()
    cut = folder / "DSC_0001.NEF"
    cut.write_bytes(whole[: int(len(whole) * keep)])
    with rawpy.imread(str(cut)) as raw:  # the library takes it in silence
        assert raw.sizes.width == WIDTH
    with pytest.raises(inventory.READ_ERRORS):
        inventory.check_nef(cut)
    data = inventory.inventory(folder, "s")
    assert data["errors"] == {"DSC_0001.NEF": "falha de leitura"}


def test_a_whole_nef_is_accepted(tmp_path):
    path = write_nef(tmp_path / "DSC_0001.NEF")
    assert inventory.check_nef(path)[0] == "NIKON D750"
    assert inventory.inventory(tmp_path, "s")["errors"] == {}


def test_dimensions_come_from_the_header_of_either_kind(tmp_path):
    nef = write_nef(tmp_path / "a.NEF")
    jpg = tmp_path / "a.jpg"
    Image.new("RGB", (64, 48)).save(jpg)
    assert inventory.dimensions(nef) == (WIDTH, HEIGHT)
    assert inventory.dimensions(jpg) == (64, 48)


def test_dimensions_do_not_need_the_sensor_data(tmp_path):
    whole = write_nef(tmp_path / "inteira.nef").read_bytes()
    head = tmp_path / "cortada.nef"
    head.write_bytes(whole[:4096])
    assert inventory.dimensions(head) == (WIDTH, HEIGHT)


def test_broken_dimensions_are_a_read_error(tmp_path):
    path = tmp_path / "a.nef"
    path.write_bytes(b"isto nao e uma foto")
    with pytest.raises(inventory.READ_ERRORS):
        inventory.dimensions(path)


def entry(blob, directory, tag):
    """Position of the 12-byte entry of `tag` in the little-endian directory at `directory`."""
    (count,) = struct.unpack_from("<H", blob, directory)
    for position in range(directory + 2, directory + 2 + 12 * count, 12):
        if struct.unpack_from("<H", blob, position)[0] == tag:
            return position
    raise AssertionError(f"sem a etiqueta {tag}")


def numbers(blob, position):
    """(where the values are, their format, the values) of a SHORT or LONG entry."""
    kind, count = struct.unpack_from("<HI", blob, position + 2)
    form = f"<{count}{'H' if kind == 3 else 'I'}"
    where = position + 8
    if struct.calcsize(form) > 4:
        (where,) = struct.unpack_from("<I", blob, where)
    return where, form, list(struct.unpack_from(form, blob, where))


def change(blob, directory, tag, index, value):
    where, form, values = numbers(blob, entry(blob, directory, tag))
    values[index] = value
    struct.pack_into(form, blob, where, *values)


def directories(blob):
    """(IFD0, [SubIFDs]) offsets."""
    (first,) = struct.unpack_from("<I", blob, 4)
    return first, numbers(blob, entry(blob, first, 330))[2]


def overshoot(blob, directory):
    """Make the last strip of `directory` declare one byte past the end of the file."""
    start = numbers(blob, entry(blob, directory, 273))[2][-1]
    change(blob, directory, 279, -1, len(blob) - start + 1)


def sensor_one_byte_over(blob):
    overshoot(blob, directories(blob)[1][0])


def thumbnail_one_byte_over(blob):
    overshoot(blob, directories(blob)[0])


def point_extra_at(value):
    def damage(blob):
        change(blob, directories(blob)[0], 330, -1, value(blob))

    return damage


def junk_at_the_end(blob):
    blob.extend(b"\xff" * 64)
    return len(blob) - 64


def tag_data_outside(blob):
    for directory in directories(blob)[1]:  # XResolution, kept outside the entry
        struct.pack_into("<I", blob, entry(blob, directory, 282) + 8, len(blob) + 1000)


def absurd_count(blob):
    change(blob, directories(blob)[1][0], 279, -1, 0xFFFFFFFF)


def small_image_far_over(blob):
    directory = directories(blob)[1][-1]
    start = numbers(blob, entry(blob, directory, 273))[2][0]
    change(blob, directory, 279, 0, len(blob) - start + 8000)  # still far less than the sensor


def offsets_as_text(blob):
    struct.pack_into("<H", blob, entry(blob, directories(blob)[1][-1], 273) + 2, 2)  # ASCII


DAMAGE = {
    "sensor_um_byte": sensor_one_byte_over,
    "miniatura_um_byte": thumbnail_one_byte_over,
    "subifd_zerado": point_extra_at(lambda blob: 0),
    "subifd_fora": point_extra_at(lambda blob: len(blob) + 1000),
    "subifd_lixo": point_extra_at(junk_at_the_end),
    "etiqueta_fora": tag_data_outside,
    "contagem_absurda": absurd_count,
    "so_a_previa_sobra": small_image_far_over,
    "posicao_em_texto": offsets_as_text,
}


@pytest.mark.parametrize("name", DAMAGE)
def test_an_imperfect_but_whole_nef_opens(tmp_path, name):
    blob = bytearray(write_nef(tmp_path / "boa.nef", extra_dir=True).read_bytes())
    DAMAGE[name](blob)
    folder = tmp_path / "evento"
    folder.mkdir()
    path = folder / "DSC_0001.NEF"
    path.write_bytes(bytes(blob))
    with rawpy.imread(str(path)) as raw:  # the library develops it
        assert raw.postprocess(half_size=True).shape == (HEIGHT // 2, WIDTH // 2, 3)
    assert inventory.check_nef(path)[0] == "NIKON D750"
    assert inventory.inventory(folder, "s")["errors"] == {}


@pytest.mark.parametrize("keep", [0.5, 0.1, 0.05])
def test_a_cut_nef_is_still_refused_and_the_jpeg_of_the_pair_stays(tmp_path, keep):
    whole = write_nef(tmp_path / "inteira.nef", extra_dir=True).read_bytes()
    folder = tmp_path / "evento"
    folder.mkdir()
    (folder / "DSC_0001.NEF").write_bytes(whole[: int(len(whole) * keep)])
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif[34665] = {40961: 1}
    Image.new("RGB", (64, 48)).save(folder / "DSC_0001.JPG", exif=exif)
    data = inventory.inventory(folder, "s", prefer_raw=True)
    assert data["errors"] == {"DSC_0001.NEF": "falha de leitura"}
    assert data["selected"] == ["DSC_0001.JPG"]


def test_an_imperfect_tag_does_not_hide_a_cut(tmp_path):
    blob = bytearray(write_nef(tmp_path / "boa.nef", extra_dir=True).read_bytes())
    tag_data_outside(blob)
    path = tmp_path / "cortada.nef"
    path.write_bytes(bytes(blob[: len(blob) // 2]))
    with pytest.raises(ValueError):
        inventory.check_nef(path)
