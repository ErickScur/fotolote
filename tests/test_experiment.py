import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from fotolote.engines import command, measure
from fotolote.experiment import preview, run
from fotolote.inventory import save_inventory


def jpeg(path, orientation=1, profile=None):
    exif = Image.Exif()
    exif[274] = orientation
    exif[315] = "secret"
    Image.new("RGB", (32, 18), "orange").save(path, exif=exif, icc_profile=profile)


def test_color_policy(tmp_path):
    source = tmp_path / "a.jpg"
    jpeg(source, 8)
    output = tmp_path / "b.jpg"
    with pytest.raises(ValueError):
        preview(source, output)
    with pytest.raises(ValueError):
        preview(source, output, camera=True)
    source.unlink()
    jpeg(source, 8, ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    result = preview(source, output)
    assert result["size"] == [18, 32]
    with Image.open(output) as im:
        assert not im.getexif() and im.info["icc_profile"]
    with pytest.raises(FileExistsError):
        preview(source, output)


@pytest.mark.parametrize("engine", ["rawpy", "darktable", "rawtherapee"])
def test_commands(tmp_path, engine):
    photo = tmp_path / "in.nef"
    output = tmp_path / "out.tif"
    args = command(engine, photo, output, tmp_path)
    assert str(photo) in args and str(output) in args
    with pytest.raises(ValueError):
        command(engine, tmp_path / "in.jpg", output, tmp_path)
    if engine == "darktable":
        assert "--configdir" in args and "--disable-opencl" in args
    if engine == "rawtherapee":
        assert "-p" in args and "-b16" in args


def test_process(tmp_path):
    report = measure(
        [sys.executable, "-c", "import os; assert os.getcwd()==os.environ['HOME']"], tmp_path
    )
    assert report["seconds"] > 0
    if sys.platform == "darwin":
        assert report["rss_bytes"] > 0
    with pytest.raises(subprocess.CalledProcessError):
        measure([sys.executable, "-c", "raise SystemExit(1)"], tmp_path)


def test_bad_manifest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = Path("input")
    root.mkdir()
    manifest = Path("local/m.json")
    save_inventory(root, manifest, "s")
    with pytest.raises(ValueError):
        run(root, manifest, Path("local/out"))
    assert not Path("local/out/index.html").exists()


def test_cli_bad_input(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(Path.cwd())}
    result = subprocess.run(
        [sys.executable, "-m", "fotolote.experiment", "secret", "local/a.json", "local/out"],
        capture_output=True,
        check=False,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 1
    assert "secret" not in result.stderr


def test_l01_synthetic(tmp_path, monkeypatch):
    import numpy as np
    import tifffile

    from fotolote import experiment

    monkeypatch.chdir(tmp_path)
    root = Path("source")
    root.mkdir()
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for n in ("3179", "3318", "3313"):
        jpeg(root / f"PRONTAS-{n}.jpg", profile=profile)
    jpeg(root / "ELI_3179.JPG", profile=profile)
    jpeg(root / "ESP_3318.JPG", 8, profile)
    (root / "ESP_3313.NEF").write_bytes(b"fake")
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda p: ("body", "time", ""))
    manifest = Path("local/m.json")
    save_inventory(root, manifest, "s")

    def fake_render(engine, source, work, recipe):
        assert source.read_bytes() == b"fake" and source.parent != root.resolve()
        work.mkdir()
        for i in (1, 2):
            tifffile.imwrite(
                work / f"render{i}.tif",
                np.zeros((12, 8, 3), dtype=np.uint16),
                photometric="rgb",
                extratags=[(34675, "B", len(profile), profile, False)],
            )
        return [{"seconds": 1, "rss_bytes": 5}] * 2

    monkeypatch.setattr(experiment, "render", fake_render)
    monkeypatch.setattr(experiment, "binary_available", lambda engine: True)
    output = Path("local/show")
    run(root, manifest, output)
    assert len(list(output.glob("*.jpg"))) == 10
    assert (output / "index.html").is_file()
    assert len(json.loads((output / "report.json").read_text())["rows"]) == 10
    with pytest.raises(FileExistsError):
        run(root, manifest, output)
    (root / "ESP_3313.NEF").write_bytes(b"changed")
    with pytest.raises(ValueError):
        run(root, manifest, Path("local/other"))


def test_render_profile_and_failures(tmp_path, monkeypatch):
    from fotolote import engines

    source = tmp_path / "input.nef"
    source.write_bytes(b"mock")
    monkeypatch.setattr(engines, "digest", lambda p: "bad")
    with pytest.raises(ValueError, match="divergente"):
        engines.render("rawtherapee", source, tmp_path / "bad", "camera")
    monkeypatch.setattr(engines, "digest", lambda p: engines.BINARIES["rawtherapee"][3])
    monkeypatch.setattr(engines, "measure", lambda args, work: {})
    with pytest.raises(ValueError, match="ausente"):
        engines.render("rawtherapee", source, tmp_path / "missing", "camera")

    def fake_measure(args, work):
        assert "Setting=Camera" in (work / "camera.pp3").read_text()
        Path(args[args.index("-O") + 1]).write_bytes(b"mock")
        return {"seconds": 1}

    monkeypatch.setattr(engines, "measure", fake_measure)
    assert len(engines.render("rawtherapee", source, tmp_path / "ok", "camera")) == 2


def test_camera_exif_and_mpo(tmp_path):
    exif = Image.Exif()
    exif[274] = 8
    exif[34665] = {40961: 1}
    frame = Image.new("RGB", (30, 10), "blue")
    source = tmp_path / "frame.jpg"
    frame.save(
        source, "MPO", save_all=True, append_images=[Image.new("RGB", frame.size, "red")], exif=exif
    )
    result = preview(source, tmp_path / "out.jpg", camera=True)
    assert result["size"] == [10, 30]
    with Image.open(tmp_path / "out.jpg") as im:
        assert im.getpixel((1, 1))[2] > 230


def test_repeat_checks_geometry_color_and_orientation(tmp_path):
    import numpy as np
    import tifffile

    from fotolote.experiment import pixel_hash

    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()

    def fingerprint(name, shape=(3, 2, 3), icc=profile, orientation=1):
        path = tmp_path / name
        tifffile.imwrite(
            path,
            np.zeros(shape, dtype=np.uint16),
            photometric="rgb",
            extratags=[(34675, "B", len(icc), icc, False), (274, "H", 1, orientation, False)],
        )
        return pixel_hash(path)

    first = fingerprint("a.tif")
    assert first != fingerprint("b.tif", (2, 3, 3))
    assert first == fingerprint(
        "time.tif", icc=profile[:35] + bytes([(profile[35] + 1) % 60]) + profile[36:]
    )
    with pytest.raises(ValueError):
        fingerprint("c.tif", icc=b"invalid")
    with pytest.raises(ValueError):
        fingerprint("d.tif", orientation=8)


def test_experiment_main(tmp_path, monkeypatch, capsys):
    from fotolote import experiment

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["experiment", "source", "local/m.json", "local/out"])
    assert experiment.main() == 1
    assert "source" not in capsys.readouterr().err
    monkeypatch.setattr(experiment, "run", lambda *args: 10)
    assert experiment.main() == 0
    assert "10" in capsys.readouterr().out
