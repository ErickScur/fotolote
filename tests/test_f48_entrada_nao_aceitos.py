"""F48: files the program does not accept are counted by type, never left out in silence."""

import pytest
from PIL import Image

from fotolote.selection import SelectionManager


def fill(folder, *names):
    folder.mkdir(exist_ok=True)
    for name in names:
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x")
    return folder


def jpeg(folder):
    folder.mkdir(exist_ok=True)
    Image.new("RGB", (8, 8)).save(folder / "DSC_0001.JPG", "JPEG")
    return folder


def test_counts_by_type_in_every_folder(tmp_path):
    source = fill(jpeg(tmp_path / "ev"), "a.CR3", "b.cr3", "extra/c.Cr3", "d.heic")
    view = SelectionManager().start(source)
    assert view["total"] == 1
    assert view["fora"] == ("3 arquivos CR3 e 1 arquivo HEIC não são aceitos e ficaram de fora.")


@pytest.mark.parametrize(
    ("names", "sentence"),
    [
        (["a.arw"], "1 arquivo ARW não é aceito e ficou de fora."),
        (["a.arw", "b.ARW"], "2 arquivos ARW não são aceitos e ficaram de fora."),
        (
            ["a.arw", "b.dng", "c.png"],
            "1 arquivo ARW, 1 arquivo DNG e 1 arquivo PNG não são aceitos e ficaram de fora.",
        ),
    ],
)
def test_the_sentence(tmp_path, names, sentence):
    assert SelectionManager().start(fill(jpeg(tmp_path / "ev"), *names))["fora"] == sentence


def test_sidecars_system_and_hidden_files_do_not_count(tmp_path):
    source = fill(
        jpeg(tmp_path / "ev"),
        "a.xmp",
        "Thumbs.db",
        "desktop.ini",
        ".DS_Store",
        "._DSC_0001.ARW",
        ".cache/b.png",
        "notas.txt",
        "semextensao",
    )
    assert SelectionManager().start(source)["fora"] == ""


def test_the_sentence_stays_on_every_page(tmp_path):
    manager = SelectionManager()
    token = manager.start(fill(jpeg(tmp_path / "ev"), "a.arw"))["token"]
    assert manager.page(token)["fora"].startswith("1 arquivo ARW")


def test_a_folder_with_only_arw_says_why(tmp_path):
    source = fill(tmp_path / "ev", "a.arw", "b.arw", "a.xmp", "Thumbs.db")
    with pytest.raises(ValueError) as refused:
        SelectionManager().start(source)
    assert str(refused.value) == (
        "2 arquivos ARW não são aceitos e ficaram de fora. O programa abre fotos JPG e NEF."
    )


def test_an_empty_folder_keeps_the_old_sentence(tmp_path):
    with pytest.raises(ValueError, match="^Nenhuma foto foi escolhida.$"):
        SelectionManager().start(fill(tmp_path / "ev", "a.xmp"))


def test_chosen_files_do_not_count_what_was_not_chosen(tmp_path):
    source = fill(jpeg(tmp_path / "ev"), "a.arw")
    view = SelectionManager().start(source, ["DSC_0001.JPG"], "arquivos")
    assert view["fora"] == ""
