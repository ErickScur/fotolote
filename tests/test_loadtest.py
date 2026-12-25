"""F08 synthetic load rehearsal: coordination, database and writes, not RAW or the target PC."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from fotolote import export, loadtest

ROOT = Path(__file__).resolve().parent.parent
STAGES = {
    "gerar",
    "criar_sessao",
    "estado_1",
    "estado_2",
    "aplicar_grupo",
    "aprovar_todas",
    "previas_amostra",
    "exportar_parte_1",
    "exportar_parte_2",
    "reexecucao",
}


def test_run_reports_every_stage_and_reconciles(tmp_path):
    out = tmp_path / "carga"
    report = loadtest.run([3, 8], out)
    assert report["conciliado"] is True
    assert report["natureza"].startswith("sintetico: mede coordenacao")
    assert [entry["n"] for entry in report["tamanhos"]] == [3, 8]
    for entry in report["tamanhos"]:
        n = entry["n"]
        assert set(entry["tempos_s"]) == STAGES
        assert all(value >= 0 for value in entry["tempos_s"].values())
        assert entry["fotos_por_s_exportacao"] > 0
        assert set(entry["bytes"]) == {"banco", "cache", "entrega"}
        assert entry["bytes"]["banco"] > 0 and entry["bytes"]["entrega"] > 0
        assert entry["bytes"]["cache"] > 0
        assert "pico_memoria_bytes" in entry
        counts = entry["contagens"]
        assert counts["fontes"] == counts["aprovadas"] == counts["entregues"] == n
        assert counts["duplicados"] == 0 and counts["temporarios"] == 0
        assert counts["regravados_na_reexecucao"] == 0
        assert counts["pendentes_apos_parte_1"] > 0
        assert entry["origem_inalterada"] is True and entry["conciliado"] is True
        delivered = sorted(p.name for p in (out / f"entrega-{n}").iterdir())
        assert len(delivered) == n and not any(name.endswith(".part") for name in delivered)


def test_report_file_is_written_exclusively_without_absolute_paths(tmp_path):
    out = tmp_path / "carga"
    loadtest.run([3], out)
    text = (out / "relatorio.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in text and json.loads(text)["tamanhos"][0]["n"] == 3


def test_sources_are_never_touched_after_generation(tmp_path):
    out = tmp_path / "carga"
    loadtest.run([4], out)
    before = {p.name: p.read_bytes() for p in (out / "origem-4").iterdir()}
    loadtest.run([4], tmp_path / "outra")
    assert before.keys() == {p.name for p in (tmp_path / "outra" / "origem-4").iterdir()}
    assert not any(p.suffix != ".jpg" for p in (out / "origem-4").iterdir())


def test_non_empty_out_is_refused_and_nothing_removed(tmp_path):
    out = tmp_path / "carga"
    out.mkdir()
    (out / "meu.txt").write_text("importante", encoding="utf-8")
    with pytest.raises(ValueError):
        loadtest.run([3], out)
    assert (out / "meu.txt").read_text(encoding="utf-8") == "importante"
    assert sorted(p.name for p in out.iterdir()) == ["meu.txt"]


def test_existing_empty_out_is_accepted(tmp_path):
    out = tmp_path / "vazia"
    out.mkdir()
    assert loadtest.run([3], out)["conciliado"] is True


def test_invalid_sizes_are_refused(tmp_path):
    for bad in ([], [0], [-2], [True]):
        with pytest.raises(ValueError):
            loadtest.run(bad, tmp_path / "x")
    assert not (tmp_path / "x").exists()


def test_failed_reconciliation_marks_report_and_cli_exit_code(tmp_path, monkeypatch, capsys):
    real = export.run_export

    def short_export(rev, dest, **kwargs):
        result = real(rev, dest, **kwargs)
        victim = min(Path(dest).glob("*.jpg"))
        victim.unlink()
        return result

    monkeypatch.setattr(export, "run_export", short_export)
    out = tmp_path / "carga"
    code = loadtest.main(["--sizes", "3", "--out", str(out)])
    assert code == 1
    report = json.loads((out / "relatorio.json").read_text(encoding="utf-8"))
    assert report["conciliado"] is False
    assert report["tamanhos"][0]["conciliado"] is False
    assert json.loads(capsys.readouterr().out)["conciliado"] is False


def test_main_refuses_non_empty_out_with_code_2(tmp_path, capsys):
    (tmp_path / "ocupada").mkdir()
    (tmp_path / "ocupada" / "a").write_text("x", encoding="utf-8")
    code = loadtest.main(["--sizes", "3", "--out", str(tmp_path / "ocupada")])
    assert code == 2
    assert str(tmp_path) not in capsys.readouterr().err


def test_cli_end_to_end_via_subprocess(tmp_path):
    out = tmp_path / "carga"
    result = subprocess.run(
        [sys.executable, "-m", "fotolote.loadtest", "--sizes", "3", "5", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["conciliado"] is True and [t["n"] for t in summary["tamanhos"]] == [3, 5]
    assert (out / "relatorio.json").is_file()
    assert str(tmp_path) not in result.stdout


def test_peak_memory_is_none_without_resource_module(monkeypatch):
    monkeypatch.setattr(loadtest, "resource", None)
    monkeypatch.setattr(loadtest.sys, "platform", "linux")  # Windows has its own path (F43)
    assert loadtest.peak_memory_bytes() is None
    monkeypatch.undo()
    value = loadtest.peak_memory_bytes()
    assert value is None or value > 1_000_000
