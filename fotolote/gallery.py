"""Build a self-contained, offline HTML gallery for human comparisons."""

from __future__ import annotations

import html
import re
from collections import defaultdict
from pathlib import Path


def _text(row: dict, key: str) -> str:
    value = row.get(key)
    if not isinstance(value, str):
        raise TypeError(f"Campo inválido: {key}")
    return value


def _file_name(value: str) -> str:
    if (
        Path(value).name != value
        or re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", value, re.IGNORECASE) is None
    ):
        raise ValueError("O arquivo deve ser um nome local .jpg")
    return value


def _is_reference(label: str) -> bool:
    normalized = label.casefold()
    return "referência" in normalized or "reference" in normalized or "controle" in normalized


def _card(row: dict[str, str]) -> str:
    role = "card reference" if _is_reference(row["label"]) else "card"
    return (
        f'<figure class="{role}">'
        f'<div class="frame"><a href="{html.escape(row["file"], quote=True)}" '
        'target="_blank" rel="noopener"><img src="'
        f'{html.escape(row["file"], quote=True)}" '
        f'alt="{html.escape(row["label"], quote=True)}"></a></div>'
        f"<figcaption><strong>{html.escape(row['label'])}</strong>"
        f"<p>{html.escape(row['note'])}</p></figcaption>"
        "</figure>"
    )


def _render_scene(scene: str, rows: list[dict[str, str]]) -> str:
    cards = "".join(_card(row) for row in rows)
    return (
        f'<section class="scene"><h2>{html.escape(scene)}</h2>'
        f'<div class="cards">{cards}</div></section>'
    )


def write_gallery(folder: Path, rows: list[dict]) -> Path:
    """Write an exclusive static gallery; image files remain alongside index.html."""
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            raise TypeError("Linha inválida")
        scene = _text(row, "scene")
        label = _text(row, "label")
        note = _text(row, "note")
        file_name = _file_name(_text(row, "file"))
        grouped[scene].append({"label": label, "note": note, "file": file_name})

    controls = (
        '<fieldset class="zoom"><legend>Zoom sincronizado</legend>'
        '<input type="radio" name="zoom" id="zoom-fit" checked>'
        '<label for="zoom-fit">Ajustar</label>'
        '<input type="radio" name="zoom" id="zoom-100">'
        '<label for="zoom-100">100%</label>'
        '<input type="radio" name="zoom" id="zoom-150">'
        '<label for="zoom-150">150%</label>'
        '<input type="radio" name="zoom" id="zoom-200">'
        '<label for="zoom-200">200%</label></fieldset>'
    )
    scenes = "".join(_render_scene(scene, grouped[scene]) for scene in grouped)
    document = f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' file:; style-src 'unsafe-inline'">
<title>Comparação de cenas</title>
<style>
:root {{ color-scheme: light; font: 16px/1.5 system-ui, sans-serif; color: #20242a; background: #f3f5f8; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; }}
header {{ position: sticky; top: 0; z-index: 1; padding: 1rem clamp(1rem, 4vw, 3rem); background: #17212b; color: white; }}
h1 {{ margin: 0; font-size: 1.35rem; }}
.zoom {{ display: flex; align-items: center; gap: .5rem; border: 0; padding: .5rem 0 0; margin: 0; }}
.zoom legend {{ float: left; margin-right: .5rem; }}
.zoom input {{ position: absolute; opacity: 0; }}
.zoom label {{ cursor: pointer; border: 1px solid #82909e; border-radius: .4rem; padding: .2rem .65rem; }}
.zoom input:checked + label {{ color: #17212b; background: white; border-color: white; }}
.zoom input:focus-visible + label {{ outline: 3px solid #75c8ff; outline-offset: 2px; }}
main {{ max-width: 1500px; margin: auto; padding: 1rem clamp(.75rem, 3vw, 2rem) 4rem; }}
.scene {{ margin: 1.5rem 0 2.5rem; }}
.scene h2 {{ margin: .5rem 0 1rem; font-size: 1.25rem; }}
.cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 360px), 1fr)); gap: 1rem; }}
.card {{ min-width: 0; margin: 0; overflow: hidden; border: 1px solid #d7dce2; border-radius: .7rem; background: white; box-shadow: 0 2px 8px #18233012; }}
.frame {{ height: min(62vh, 680px); min-height: 220px; overflow: auto; display: grid; grid-template: minmax(0, 1fr) / minmax(0, 1fr); place-items: center; background: #161a1f; }}
.frame a {{ display: block; width: 100%; height: 100%; }}
.frame img {{ display: block; width: 100%; height: 100%; object-fit: contain; }}
body:has(#zoom-100:checked) .frame img {{ width: auto; height: auto; max-width: none; zoom: 1; }}
figcaption {{ padding: .75rem 1rem; }}
figcaption p {{ margin: .25rem 0 0; color: #515b66; }}
.reference {{ outline: 2px solid #d79536; }}
.reference figcaption {{ background: #fff7e7; }}
body:has(#zoom-150:checked) .frame img {{ width: auto; height: auto; max-width: none; zoom: 1.5; }}
body:has(#zoom-200:checked) .frame img {{ width: auto; height: auto; max-width: none; zoom: 2; }}
@media (max-width: 600px) {{ header {{ position: static; }} .frame {{ height: 52vh; }} .zoom {{ flex-wrap: wrap; }} }}
</style>
</head>
<body>
<header><h1>L01 · Comparação por cena</h1>{controls}</header>
<main><p>O contorno dourado identifica a referência. Anote à parte se aceita, faria um ajuste leve ou prefere refazer. Avalie pele, ruído, tecido e luzes. Clique na imagem para abri-la em nova aba.</p>{scenes}</main>
</body>
</html>
"""
    destination = Path(folder)
    destination.mkdir(parents=True, exist_ok=True)
    index = destination / "index.html"
    with index.open("x", encoding="utf-8") as stream:
        stream.write(document)
    return index
