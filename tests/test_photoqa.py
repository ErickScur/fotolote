import json
import subprocess
import sys

import pytest
from PIL import Image, ImageCms

from photoqa.core import QAError, benchmark, compare, inspect


@pytest.fixture
def picture(tmp_path):
    def make(name="a.png", color=(20, 40, 60), size=(8, 6), **kwargs):
        path = tmp_path / name
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        Image.new("RGB", size, color).save(path, icc_profile=profile, **kwargs)
        return path

    return make


def test_inspect_read_only(picture):
    path = picture()
    before = path.read_bytes()
    assert inspect(path)["width"] == 8
    assert path.read_bytes() == before


def test_metrics_and_limits(picture):
    a, b = picture(), picture("b.png", (30, 50, 70))
    same = compare(a, a)
    assert same["mae"] == 0
    assert same["psnr_db"] is None
    result = compare(a, b, max_mae=9)
    assert result["mae"] == 10
    assert result["rmse"] == 10
    assert result["max_error"] == 10
    assert result["within_limits"] is False
    assert compare(a, b, max_mae=10)["within_limits"] is True


def test_geometry(picture):
    with pytest.raises(QAError, match="geometr"):
        compare(picture(), picture("b.png", size=(6, 8)))


@pytest.mark.parametrize("kind", ["missing", "corrupt", "icc", "orientation", "mode"])
def test_invalid_inputs(tmp_path, picture, kind):
    path = tmp_path / "bad.png"
    if kind == "corrupt":
        path.write_bytes(b"not an image")
    elif kind == "icc":
        Image.new("RGB", (2, 2)).save(path, icc_profile=b"invalid")
    elif kind == "orientation":
        exif = Image.Exif()
        exif[274] = 6
        path = picture(exif=exif)
    elif kind == "mode":
        Image.new("L", (2, 2)).save(path)
    with pytest.raises(QAError):
        inspect(path)


def test_missing_profile(tmp_path):
    path = tmp_path / "plain.png"
    Image.new("RGB", (2, 2)).save(path)
    with pytest.raises(QAError, match="ICC"):
        inspect(path)


def test_resource_limits(picture):
    with pytest.raises(QAError, match="pixels"):
        inspect(picture(), max_pixels=20)
    with pytest.raises(QAError):
        benchmark(picture(), repetitions=0)
    with pytest.raises(QAError):
        benchmark(picture(), repetitions=101)


def test_benchmark(picture):
    result = benchmark(picture(), repetitions=2)
    assert len(result["seconds"]) == 2
    assert result["median_seconds"] > 0
    assert result["peak_ram_bytes"] is None


@pytest.mark.parametrize("command", ["test", "compare", "benchmark"])
def test_cli_e2e(picture, command):
    path = picture()
    args = [str(path)] * (2 if command == "compare" else 1)
    result = subprocess.run(
        [sys.executable, "-m", "photoqa", command, *args],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout
    assert json.loads(result.stdout)["ok"] is True
    assert result.stderr == ""
    assert str(path) not in result.stdout


@pytest.mark.parametrize(
    "args,code",
    [
        (["test", "/private/secret.png"], 2),
        (["benchmark", "x", "--repetitions", "0"], 2),
        (["compare", "a", "b", "--max-mae", "nan"], 2),
        (["unknown"], 2),
        ([], 2),
    ],
)
def test_cli_errors_are_private_json(args, code):
    result = subprocess.run(
        [sys.executable, "-m", "photoqa", *args], check=False, capture_output=True, text=True
    )
    assert result.returncode == code
    assert json.loads(result.stdout)["ok"] is False
    assert "/private" not in result.stdout
    assert result.stderr == ""


def test_cli_limit_failure(picture):
    a, b = picture(), picture("b.png", (255, 255, 255))
    result = subprocess.run(
        [sys.executable, "-m", "photoqa", "compare", str(a), str(b), "--max-mae", "1"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["data"]["within_limits"] is False


@pytest.mark.parametrize("command", ["test", "compare", "benchmark"])
def test_cli_entrypoint(picture, capsys, command):
    from photoqa.__main__ import main

    path = str(picture())
    assert main([command, path] + ([path] if command == "compare" else [])) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_entrypoint_invalid(capsys):
    from photoqa.__main__ import main

    assert main(["invalid"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False


@pytest.mark.parametrize("limit", [-1, float("inf"), float("nan"), 256])
def test_bad_limits(picture, limit):
    with pytest.raises(QAError):
        compare(picture(), picture(), max_rmse=limit)


def test_formats_and_frames(tmp_path):
    path = tmp_path / "a.gif"
    Image.new("RGB", (2, 2)).save(path)
    with pytest.raises(QAError, match="Formato"):
        inspect(path)
    path = tmp_path / "a.tiff"
    Image.new("RGB", (2, 2)).save(path, save_all=True, append_images=[Image.new("RGB", (2, 2))])
    with pytest.raises(QAError, match="quadro"):
        inspect(path)


def test_rgb_transparency(tmp_path):
    path = tmp_path / "alpha.png"
    Image.new("RGB", (2, 2)).save(path, transparency=(0, 0, 0))
    with pytest.raises(QAError, match="Transparência"):
        inspect(path)


@pytest.mark.parametrize("suffix", ["jpg", "tiff"])
def test_real_codecs_readonly(picture, suffix):
    path = picture(f"synthetic.{suffix}")
    before = path.read_bytes()
    assert inspect(path)["icc_valid"]
    assert compare(path, path)["identical"]
    assert benchmark(path, repetitions=1)["median_seconds"] > 0
    assert path.read_bytes() == before


def test_truncated_decode(picture):
    path = picture("truncated.jpg", size=(100, 100))
    path.write_bytes(path.read_bytes()[:-20])
    with pytest.raises(QAError, match="decodificar"):
        inspect(path)


def test_broken_exif_cli(picture):
    path = picture(exif=b"Exif\x00\x00II*\x00\x08\x00\x00\x00\x01\x00")
    result = subprocess.run(
        [sys.executable, "-m", "photoqa", "test", str(path)], check=False, capture_output=True
    )
    assert result.stderr == b""
    assert result.returncode == 2
    assert not json.loads(result.stdout)["ok"]
