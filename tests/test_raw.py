import subprocess
import sys
from unittest.mock import MagicMock

import numpy as np
import pytest
import tifffile

import fotolote.raw as worker
from fotolote.raw import RawError, main, render_raw


@pytest.fixture
def decoder(monkeypatch):
    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.postprocess.return_value = np.arange(18, dtype=np.uint16).reshape(3, 2, 3)
    imread = MagicMock(return_value=raw)
    monkeypatch.setattr("fotolote.raw.rawpy.imread", imread)
    return raw, imread


@pytest.mark.parametrize("recipe", ["neutral", "fixed", "scene"])
def test_rgb16_tiff_profile_and_orientation(tmp_path, decoder, recipe):
    source = tmp_path / "input.nef"
    source.write_bytes(b"synthetic")
    output = tmp_path / "output.tif"
    render_raw(source, output, recipe)
    with tifffile.TiffFile(output) as tif:
        np.testing.assert_array_equal(tif.asarray(), decoder[0].postprocess.return_value)
        assert tif.pages[0].tags[34675].value[36:40] == b"acsp"
        assert tif.pages[0].dtype == np.uint16
    params = decoder[0].postprocess.call_args.kwargs
    assert params["use_camera_wb"] is True
    assert params["use_auto_wb"] is False
    assert params["no_auto_bright"] is True
    assert params["gamma"] == (2.4, 12.92)
    assert params["output_bps"] == 16
    assert "user_flip" not in params  # LibRaw consumes camera orientation once.


def test_output_exclusive(tmp_path, decoder):
    source = tmp_path / "in.nef"
    source.touch()
    output = tmp_path / "out.tif"
    output.write_bytes(b"keep")
    with pytest.raises(RawError):
        render_raw(source, output, "neutral")
    assert output.read_bytes() == b"keep"


def test_failure_sanitized(tmp_path, decoder, capsys):
    source = tmp_path / "private.nef"
    source.touch()
    decoder[0].postprocess.side_effect = RuntimeError("private metadata")
    output = tmp_path / "out.tif"
    assert main([str(source), str(output), "neutral"]) == 1
    assert capsys.readouterr().err == "RAW processing failed.\n"
    assert not output.exists()


@pytest.mark.parametrize("recipe", ["unknown", "", "NEUTRAL"])
def test_reject_recipe(tmp_path, decoder, recipe):
    with pytest.raises(RawError):
        render_raw(tmp_path / "in.nef", tmp_path / "out.tif", recipe)
    decoder[1].assert_not_called()


def test_invalid_pixels(tmp_path, decoder):
    source = tmp_path / "in.nef"
    source.touch()
    decoder[0].postprocess.return_value = np.zeros((2, 3, 3), dtype=np.uint8)
    with pytest.raises(RawError):
        render_raw(source, tmp_path / "out.tif", "neutral")


def test_usage(capsys):
    assert main([]) == 2
    assert "Usage:" in capsys.readouterr().err


def test_cli_isolated_native_decode_failure(tmp_path):
    source = tmp_path / "synthetic.nef"
    source.write_bytes(b"invalid synthetic RAW")
    output = tmp_path / "out.tif"
    result = subprocess.run(
        [sys.executable, "-I", str(worker.__file__), str(source), str(output), "neutral"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr == "RAW processing failed.\n"
    assert not result.stdout
    assert not output.exists()


def test_writer_failure_cleanup(tmp_path, decoder, monkeypatch):
    source = tmp_path / "in.nef"
    source.touch()
    monkeypatch.setattr(worker.tifffile, "imwrite", MagicMock(side_effect=OSError("private")))
    output = tmp_path / "out.tif"
    with pytest.raises(RawError, match="^RAW processing failed.$"):
        render_raw(source, output, "neutral")
    assert not output.exists()


def test_main_success(tmp_path, decoder):
    source = tmp_path / "in.nef"
    source.touch()
    assert main([str(source), str(tmp_path / "out.tif"), "scene"]) == 0
    params = decoder[0].postprocess.call_args.kwargs
    assert params["exp_shift"] == 1.25
    assert params["exp_preserve_highlights"] == 1.0
