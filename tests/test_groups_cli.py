import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DARK = [("IMG_0009.jpg", "2026:01:01 12:00:00"), ("IMG_0002.jpg", "2026:01:01 12:00:30")]
BRIGHT = [("DSC_0001.jpg", "2026:01:01 12:02:00"), ("DSC_0007.jpg", "2026:01:01 12:02:30")]


def jpeg(path, gray, capture):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "Z 6"
    sub = exif.get_ifd(34665)
    sub.update({36867: capture, 34855: 100, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1})
    Image.fromarray(np.full((48, 64, 3), gray, dtype=np.uint8)).save(
        path, "JPEG", exif=exif, quality=95, subsampling=0
    )


def cli(cwd, *args):
    env = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "fotolote.groups", *map(str, args)],
        cwd=cwd, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip


def workspace(tmp_path):
    source = tmp_path / "entrada"
    source.mkdir()
    (tmp_path / "local").mkdir()
    items = []
    for gray, rows in ((60, DARK), (200, BRIGHT)):
        for name, capture in rows:
            jpeg(source / name, gray, capture)
            items.append({
                "path": name, "sha256": hashlib.sha256((source / name).read_bytes()).hexdigest(),
                "kind": "jpeg", "camera": "Z 6", "capture": capture, "reference": False,
            })  # fmt: skip
    manifest = tmp_path / "local" / "manifesto.json"
    manifest.write_text(json.dumps({
        "schema": 1, "session": "cli", "items": items, "selected": [i["path"] for i in items],
    }), encoding="utf8")  # fmt: skip
    return source, manifest


def clean(result, tmp_path):
    text = result.stdout + result.stderr
    assert str(tmp_path) not in text
    assert "Traceback" not in text
    for name, _ in DARK + BRIGHT:
        assert name not in text
        assert Path(name).stem not in text
    assert "NIKON" not in text


def test_cli_propose_split_merge_score(tmp_path):
    source, manifest = workspace(tmp_path)
    proposed = tmp_path / "local" / "g0.json"
    first = cli(tmp_path, "propose", source, manifest, proposed)
    assert first.returncode == 0, first.stderr
    assert first.stderr == ""
    assert json.loads(first.stdout) == {
        "groups": 2, "photos": 4, "exceptions": 0, "errors": 0, "revision": 0,
    }  # fmt: skip
    assert len(first.stdout.strip().splitlines()) == 1
    clean(first, tmp_path)

    split = tmp_path / "local" / "g1.json"
    second = cli(tmp_path, "split", proposed, split, "--at", DARK[1][0])
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["groups"] == 3
    assert json.loads(second.stdout)["revision"] == 1
    clean(second, tmp_path)

    merged = tmp_path / "local" / "g2.json"
    third = cli(tmp_path, "merge", split, merged, "--at", DARK[1][0])
    assert third.returncode == 0, third.stderr
    assert json.loads(third.stdout) == {
        "groups": 2, "photos": 4, "exceptions": 0, "errors": 0, "revision": 2,
    }  # fmt: skip
    clean(third, tmp_path)
    saved = json.loads(proposed.read_text(encoding="utf8"))
    assert saved["revision"] == 0
    assert json.loads(split.read_text(encoding="utf8"))["revision"] == 1

    marks = tmp_path / "local" / "marcas.json"
    marks.write_text(json.dumps({"boundaries": [BRIGHT[0][0]], "minutes": 15}), encoding="utf8")
    result = cli(tmp_path, "score", merged, marks)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"matched": 1, "missed": 0, "extra": 0, "minutes": 15}
    clean(result, tmp_path)


def test_cli_generic_errors_without_paths(tmp_path):
    source, manifest = workspace(tmp_path)
    output = tmp_path / "local" / "g0.json"
    assert cli(tmp_path, "propose", source, manifest, output).returncode == 0
    kept = output.read_bytes()

    collision = cli(tmp_path, "propose", source, manifest, output)
    assert collision.returncode == 1
    assert collision.stdout == ""
    assert collision.stderr.strip()
    assert output.read_bytes() == kept
    clean(collision, tmp_path)

    bad = tmp_path / "local" / "ruim.json"
    bad.write_text(json.dumps({"schema": 2}), encoding="utf8")
    invalid = cli(tmp_path, "propose", source, bad, tmp_path / "local" / "g9.json")
    assert invalid.returncode == 1
    assert invalid.stdout == ""
    assert invalid.stderr.strip()
    assert not (tmp_path / "local" / "g9.json").exists()
    clean(invalid, tmp_path)

    outside = cli(tmp_path, "split", output, tmp_path / "fora.json", "--at", DARK[1][0])
    assert outside.returncode == 1
    assert not (tmp_path / "fora.json").exists()
    clean(outside, tmp_path)

    existing = cli(tmp_path, "merge", output, output, "--at", BRIGHT[0][0])
    assert existing.returncode == 1
    assert output.read_bytes() == kept
    clean(existing, tmp_path)

    unknown = cli(tmp_path, "score", output, bad)
    assert unknown.returncode == 1
    clean(unknown, tmp_path)


def test_main_in_process(tmp_path, monkeypatch, capsys):
    from fotolote.groups import main

    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    local = tmp_path / "local"
    assert main(["propose", str(source), str(manifest), str(local / "a.json")]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == 2
    assert main(["split", str(local / "a.json"), str(local / "b.json"), "--at", DARK[1][0]]) == 0
    assert json.loads(capsys.readouterr().out)["revision"] == 1
    assert main(["merge", str(local / "b.json"), str(local / "c.json"), "--at", DARK[1][0]]) == 0
    assert json.loads(capsys.readouterr().out)["groups"] == 2
    (local / "m.json").write_text(json.dumps({"boundaries": []}), encoding="utf8")
    assert main(["score", str(local / "c.json"), str(local / "m.json")]) == 0
    assert json.loads(capsys.readouterr().out)["extra"] == 1
    assert main(["merge", str(local / "b.json"), str(local / "c.json"), "--at", "x"]) == 1
    assert main(["merge", str(local / "b.json"), str(tmp_path / "f.json"), "--at", "x"]) == 1
    err = capsys.readouterr()
    assert err.out == ""
    assert str(tmp_path) not in err.err


GENERIC = "Erro: não foi possível concluir a operação.\n"


def mutate_doc(local, change):
    doc = json.loads((local / "a.json").read_text(encoding="utf8"))
    change(doc)
    (local / "bad.json").write_text(json.dumps(doc), encoding="utf8")


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["features"][DARK[0][0]].__setitem__("chroma", [0]),
        lambda d: d["streams"][0].__setitem__("order", "ab"),
        lambda d: d.__setitem__("groups", [{}]),
        lambda d: d["features"].pop(DARK[1][0]),
    ],
    ids=["chroma", "order", "groups", "features"],
)
def test_malformed_group_documents_give_generic_error(tmp_path, monkeypatch, capsys, change):
    from fotolote.groups import main

    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    local = tmp_path / "local"
    assert main(["propose", str(source), str(manifest), str(local / "a.json")]) == 0
    capsys.readouterr()
    mutate_doc(local, change)
    assert main(["split", str(local / "bad.json"), str(local / "o.json"), "--at", DARK[1][0]]) == 1
    result = capsys.readouterr()
    assert (result.out, result.err) == ("", GENERIC)
    assert not (local / "o.json").exists()


@pytest.mark.parametrize(
    "marks", [{"boundaries": 5}, {"boundaries": [1]}, {"boundaries": [], "minutes": "x"}, []]
)
def test_malformed_marks_give_generic_error(tmp_path, monkeypatch, capsys, marks):
    from fotolote.groups import main

    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    local = tmp_path / "local"
    assert main(["propose", str(source), str(manifest), str(local / "a.json")]) == 0
    capsys.readouterr()
    (local / "m.json").write_text(json.dumps(marks), encoding="utf8")
    assert main(["score", str(local / "a.json"), str(local / "m.json")]) == 1
    result = capsys.readouterr()
    assert (result.out, result.err) == ("", GENERIC)


def test_duplicate_selected_is_a_generic_cli_error(tmp_path):
    source, manifest = workspace(tmp_path)
    data = json.loads(manifest.read_text(encoding="utf8"))
    data["selected"].append(data["selected"][0])
    manifest.write_text(json.dumps(data), encoding="utf8")
    result = cli(tmp_path, "propose", source, manifest, tmp_path / "local" / "g.json")
    assert (result.returncode, result.stdout, result.stderr) == (1, "", GENERIC)


@pytest.mark.parametrize("name", ["existente.json", "fora.txt"])
def test_destination_is_validated_before_measuring(tmp_path, monkeypatch, capsys, name):
    from fotolote import groups

    monkeypatch.chdir(tmp_path)
    source, manifest = workspace(tmp_path)
    existing = tmp_path / "local" / name
    existing.write_text("guardado", encoding="utf8")

    def boom(*args):
        raise AssertionError("measure must not run")

    monkeypatch.setattr(groups, "measure", boom)
    assert groups.main(["propose", str(source), str(manifest), str(existing)]) == 1
    assert capsys.readouterr().err == GENERIC
    assert existing.read_text(encoding="utf8") == "guardado"
