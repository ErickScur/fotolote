import json
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _write_jpeg(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (2, 2), color=(20, 40, 60)).save(path, format="JPEG")


def _run_cli(cwd: Path, source: Path, output: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "fotolote",
            str(source),
            str(output),
            "--session",
            "cli-sintetica",
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_prints_only_inventory_summary_and_rejects_output_collision(tmp_path: Path) -> None:
    source = tmp_path / "entrada"
    source.mkdir()
    for number in range(1, 24):
        _write_jpeg(source / f"IMG_{number:04}.jpg")
    for number in range(1, 24):
        _write_jpeg(source / f"PRONTAS-{number:04}.jpg")
    _write_jpeg(source / "PRONTAS-5599.jpg")
    output = tmp_path / "local" / "manifesto.json"

    result = _run_cli(tmp_path, source, output)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert json.loads(result.stdout) == {
        "errors": 0,
        "files": 47,
        "inputs": 23,
        "references": 24,
        "selected": 23,
    }
    assert output.is_file()
    assert json.loads(output.read_text(encoding="utf-8"))["orphans"] == ["PRONTAS-5599.jpg"]
    assert str(source) not in result.stdout + result.stderr
    assert str(output) not in result.stdout + result.stderr

    collision = _run_cli(tmp_path, source, output)

    assert collision.returncode != 0
    assert str(source) not in collision.stdout + collision.stderr
    assert str(output) not in collision.stdout + collision.stderr


def test_session_validation_and_output_errors(tmp_path, monkeypatch, capsys):
    from fotolote.__main__ import main

    monkeypatch.chdir(tmp_path)
    source = Path("data")
    source.mkdir()
    for session, status in [(" ", 1), ("s", 0), ("s", 1)]:
        monkeypatch.setattr(sys, "argv", ["fotolote", "data", "local/a.json", "--session", session])
        assert main() == status
        streams = capsys.readouterr()
        assert "local/a.json" not in streams.err
        assert bool(streams.out) == (status == 0)
