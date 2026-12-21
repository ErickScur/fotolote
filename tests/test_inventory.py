import json
from pathlib import Path

import pytest
from PIL import Image

from fotolote.inventory import inventory, save_inventory


def jpg(path, red=1):
    Image.new("RGB", (8, 7), (red, 20, 60)).save(path, "JPEG")


def test_identity_duplicates_and_orphan(tmp_path):
    jpg(tmp_path / "ação_001.JpG")
    jpg(tmp_path / "PRONTAS-001.jpg")
    jpg(tmp_path / "PRONTAS-5599.JPG")
    data = inventory(tmp_path, "a")
    assert data["orphans"] == ["PRONTAS-5599.JPG"]
    assert len(data["candidates"]) == 1
    assert len(data["duplicates"]) == 1
    ids = {item["id"] for item in data["items"]}
    assert len(ids) == 3
    assert data == inventory(tmp_path, "a")
    assert ids.isdisjoint(i["id"] for i in inventory(tmp_path, "b")["items"])
    jpg(tmp_path / "ação_001.JpG", 200)
    assert len(ids.intersection(i["id"] for i in inventory(tmp_path, "a")["items"])) == 2


def test_ambiguous_and_broken(tmp_path):
    for name in ("eli_1.jpg", "esp_1.jpeg", "prontas-1.jpg", "esp_2.jpg"):
        jpg(tmp_path / name)
    (tmp_path / "esp_2.nef").write_bytes(b"bad")
    (tmp_path / "x.jpg").write_bytes((tmp_path / "eli_1.jpg").read_bytes()[:-15])
    data = inventory(tmp_path, "s", True)
    assert not data["candidates"]
    assert data["ambiguous"] == ["1"]
    assert len(data["errors"]) == 2
    assert "esp_2.jpg" in data["selected"]


def test_pair_requires_preference(tmp_path, monkeypatch):
    jpg(tmp_path / "a_42.jpg")
    (tmp_path / "a_42.NeF").write_bytes(b"sensor")
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda path: ("camera", "time", "A"))
    monkeypatch.setattr("fotolote.inventory.check_jpeg", lambda path: ("camera", "time", "A"))
    assert inventory(tmp_path, "s")["selected"] == ["a_42.jpg"]
    assert inventory(tmp_path, "s", True)["selected"] == ["a_42.NeF"]
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda path: ("other", "time", "A"))
    assert len(inventory(tmp_path, "s", True)["selected"]) == 2


def test_safe_output_and_links(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = Path("local/source")
    root.mkdir(parents=True)
    jpg(root / "1.jpg")
    (root / "loop").symlink_to(root.resolve(), target_is_directory=True)
    (root / "alias.jpg").symlink_to("1.jpg")
    Path("local/alias").symlink_to(root.resolve(), target_is_directory=True)
    for path in ["local/alias/o.json", "local/source/sub/o.json", "out.json"]:
        with pytest.raises(ValueError):
            save_inventory(root, Path(path), "s")
    assert not (root / "sub").exists()
    out = Path("local/new/o.json")
    data = save_inventory(root, out, "s")
    assert data == json.loads(out.read_text(encoding="utf8"))
    assert len(data["errors"]) == 2
    assert data["summary"]["files"] == 1
    with pytest.raises(FileExistsError):
        save_inventory(root, out, "s")


def test_portable_names_and_invalid_session(tmp_path):
    from fotolote.inventory import portable

    assert portable("AÇÃo.jpg") == portable("ac\u0327a\u0303o.JPG")
    with pytest.raises(ValueError):
        inventory(tmp_path, " ")


def test_case_insensitive_source_alias(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = Path("local/ALBUM")
    source.mkdir(parents=True)
    if not Path("local/album").exists():
        pytest.skip("Volume sensível à caixa")
    with pytest.raises(ValueError):
        save_inventory(source, Path("local/album/new/result.json"), "s")
    assert not (source / "new").exists()


@pytest.mark.parametrize("serial", ["", "B"])
def test_pair_needs_same_known_body(tmp_path, monkeypatch, serial):
    jpg(tmp_path / "a_42.jpg")
    (tmp_path / "a_42.nef").write_bytes(b"sensor")
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda p: ("model", "time", serial))
    monkeypatch.setattr("fotolote.inventory.check_jpeg", lambda p: ("model", "time", "A"))
    data = inventory(tmp_path, "s", True)
    assert len(data["selected"]) == 2
    assert data["ambiguous"] == ["42"]
    assert "body" not in data["items"][0]


# PARES-SEM-SERIE-BEGIN
def test_pair_without_body_serial_in_both_files_is_one_photo(tmp_path, monkeypatch):
    """Cameras that write no body serial: same name, model and capture time are one shot."""
    jpg(tmp_path / "DSC_0042.JPG")
    (tmp_path / "DSC_0042.NEF").write_bytes(b"sensor")
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda p: ("model", "time", ""))
    monkeypatch.setattr("fotolote.inventory.check_jpeg", lambda p: ("model", "time", ""))
    data = inventory(tmp_path, "s")
    assert data["selected"] == ["DSC_0042.JPG"]
    assert data["pairs"] == [["DSC_0042.JPG", "DSC_0042.NEF"]]
    assert inventory(tmp_path, "s", True)["selected"] == ["DSC_0042.NEF"]


@pytest.mark.parametrize(
    ("nef", "jpeg"),
    [
        (("model", "", ""), ("model", "", "")),  # no capture time: nothing confirms the pair
        (("", "time", ""), ("", "time", "")),  # no model either
        (("model", "time", ""), ("model", "other", "")),  # different moments
        (("other", "time", ""), ("model", "time", "")),  # different cameras
    ],
)
def test_pair_without_serial_still_needs_model_and_time(tmp_path, monkeypatch, nef, jpeg):
    jpg(tmp_path / "DSC_0042.JPG")
    (tmp_path / "DSC_0042.NEF").write_bytes(b"sensor")
    monkeypatch.setattr("fotolote.inventory.check_nef", lambda p: nef)
    monkeypatch.setattr("fotolote.inventory.check_jpeg", lambda p: jpeg)
    data = inventory(tmp_path, "s")
    assert len(data["selected"]) == 2
    assert data["pairs"] == []


# PARES-SEM-SERIE-END


def test_partial_io(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    root = Path("source")
    root.mkdir()
    out = Path("local/output.json")

    def fail(data, file, **kwargs):
        file.write("{")
        raise OSError("full")

    with monkeypatch.context() as patch:
        patch.setattr(json, "dump", fail)
        with pytest.raises(OSError):
            save_inventory(root, out, "s")
    assert not out.exists()
    save_inventory(root, out, "s")
