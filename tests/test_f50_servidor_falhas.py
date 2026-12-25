"""F50: a photo that does not open counts once; a failed recording counts in each destination."""

from pathlib import Path

import pytest
from test_export import NoFaces, approve_all, write_source
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)

from fotolote import export


@pytest.mark.parametrize("places", [1, 2])
def test_the_count_the_screen_makes(server, tmp_path, places):  # noqa: F811
    source = tmp_path / "evento"
    write_source(source / "a.jpg")
    write_source(source / "b.jpg", shift=7)
    (source / "c.jpg").write_bytes((source / "a.jpg").read_bytes()[:300])
    server.detector = NoFaces()
    rev = server.open_new_session(source)
    approve_all(rev)

    def render(path, kind, controls):
        if Path(path).name == "b.jpg":
            raise OSError("x")
        return export.render_linear(path, kind, controls)

    lines = []
    for n in range(places):
        (tmp_path / f"destino{n}").mkdir()
        lines.append({"dest": str(tmp_path / f"destino{n}"), "profile": "pen_drive"})
    export.run_export_multi(rev, [{**line, "color_space": "srgb"} for line in lines], render=render)
    view = server.exports.status(rev)

    assert len(view["falhas"]) == places  # one failed recording per destination
    # what 40-gravar.js computes: unreadable = resumo.falhas - len(falhas)
    assert view["resumo"]["falhas"] - len(view["falhas"]) == 1
    if places > 1:
        assert view["resumo"]["texto"] == (
            "Pronto! 2 entregas gravadas. 1 foto com falha; veja abaixo. 1 foto não pôde ser lida."
        )
    else:
        assert view["resumo"]["texto"].endswith("2 com falha.")
