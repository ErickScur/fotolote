from pathlib import Path

import pytest

from fotolote.gallery import write_gallery


def test_write_gallery_renders_escaped_offline_scene_comparisons(tmp_path: Path) -> None:
    rows = [
        {
            "scene": "Sala <ensaio>",
            "label": 'Base "A"',
            "file": "base.jpg",
            "note": "Referência & controle",
        },
        {
            "scene": "Sala <ensaio>",
            "label": "Proposta",
            "file": "proposta.jpg",
            "note": "Avaliar cor",
        },
    ]

    index = write_gallery(tmp_path, rows)
    html = index.read_text(encoding="utf-8")

    assert index == tmp_path / "index.html"
    assert "Sala &lt;ensaio&gt;" in html
    assert "Referência &amp; controle" in html
    assert 'src="base.jpg"' in html
    assert 'src="proposta.jpg"' in html
    assert "<script" not in html.lower()
    assert "https://" not in html
    assert 'name="zoom"' in html
    assert "100%" in html
    assert 'id="zoom-fit" checked' in html
    assert "object-fit: contain" in html
    assert 'id="zoom-100"' in html
    assert 'target="_blank"' in html
    assert "registre sua avaliação nas legendas" not in html.lower()
    assert "pele, ruído, tecido e luzes" in html
    assert "img-src 'self' file:" in html


@pytest.mark.parametrize(
    "file",
    [
        "../fora.jpg",
        "/tmp/foto.jpg",
        "https://exemplo.test/foto.jpg",
        "data:foo.jpg",
        "foto%20editada.jpg",
    ],
)
def test_write_gallery_rejects_nonlocal_or_nonbasename_files(tmp_path: Path, file: str) -> None:
    with pytest.raises(ValueError):
        write_gallery(tmp_path, [{"scene": "Cena", "label": "Foto", "file": file, "note": ""}])


def test_write_gallery_refuses_to_replace_existing_index(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("preservar", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_gallery(
            tmp_path, [{"scene": "Cena", "label": "Foto", "file": "foto.jpg", "note": ""}]
        )

    assert (tmp_path / "index.html").read_text(encoding="utf-8") == "preservar"


def test_fit_constrains_intrinsic_image_and_keeps_reference_alongside(tmp_path):
    rows = [
        {"scene": "3313", "label": name, "file": "image.jpg", "note": ""}
        for name in ("Base", "Referência")
    ]
    html = write_gallery(tmp_path, rows).read_text(encoding="utf8")
    assert "grid-template: minmax(0, 1fr) / minmax(0, 1fr)" in html
    assert html.count('class="cards"') == 1
