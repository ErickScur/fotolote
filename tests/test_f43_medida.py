"""F43: measuring tool. 24 MP synthetic photo, time per stage, peak memory also on Windows."""

import ctypes
import json
import sys

import pytest
from PIL import Image

from fotolote import export, loadtest

ETAPAS = ("ler", "filtros", "codificar", "conferir", "gravar")
PATCHED = (
    "load_full_linear",
    "render_linear",
    "encode_jpeg",
    "validate_output",
    "_sha256_file",
    "_write_safely",
)
PEAK = 123_456_789


class _FakeFunction:
    def __init__(self, func):
        self.func = func

    def __call__(self, *args):
        return self.func(*args)


def _simulate_windows(monkeypatch, succeed=True):
    seen = {}

    def info(handle, reference, size):
        counters = reference._obj
        seen.update(handle=handle, size=size, cb=counters.cb, struct=ctypes.sizeof(counters))
        counters.PeakWorkingSetSize = PEAK
        counters.WorkingSetSize = 1
        return int(succeed)

    class Library:
        def __init__(self, name, **_):
            self.GetCurrentProcess = _FakeFunction(lambda: -1)
            self.K32GetProcessMemoryInfo = _FakeFunction(info)

    monkeypatch.setattr(loadtest, "resource", None)
    monkeypatch.setattr(loadtest.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", Library, raising=False)
    return seen


def test_peak_memory_on_windows_reads_peak_working_set_simulated(monkeypatch):
    seen = _simulate_windows(monkeypatch)
    assert loadtest.peak_memory_bytes() == PEAK
    pointer = ctypes.sizeof(ctypes.c_void_p)
    assert seen["cb"] == seen["size"] == seen["struct"] == 8 + 8 * pointer


def test_peak_memory_on_windows_is_none_when_the_call_fails_simulated(monkeypatch):
    _simulate_windows(monkeypatch, succeed=False)
    assert loadtest.peak_memory_bytes() is None


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows call")
def test_peak_memory_is_positive_on_real_windows():
    assert loadtest.peak_memory_bytes() > 1_000_000


def test_each_stage_has_median_and_p95_per_photo(tmp_path):
    originals = {name: getattr(export, name) for name in PATCHED}
    report = loadtest.run([4], tmp_path / "carga")
    stages = report["tamanhos"][0]["etapas_por_foto_s"]
    assert tuple(stages) == ETAPAS
    for stats in stages.values():
        assert stats["fotos"] == 4
        assert 0 <= stats["mediana"] <= stats["p95"] <= stats["total"]
    assert {name: getattr(export, name) for name in PATCHED} == originals


def test_stage_statistics_use_median_and_95th_percentile():
    stats = loadtest._stage_stats([float(v) for v in range(1, 101)])
    assert stats == {"fotos": 100, "mediana": 50.5, "p95": 95.05, "total": 5050.0}
    assert loadtest._stage_stats([]) == {"fotos": 0, "mediana": None, "p95": None, "total": 0}


def test_stages_split_the_time_without_counting_it_twice(tmp_path, monkeypatch):
    clock = [0.0]

    def spend(seconds, result=None):
        def fake(*args, **kwargs):
            clock[0] += seconds
            return result

        return fake

    monkeypatch.setattr(loadtest.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(export, "load_full_linear", spend(2))
    monkeypatch.setattr(export, "encode_jpeg", spend(5))
    monkeypatch.setattr(export, "validate_output", spend(7))
    monkeypatch.setattr(export, "_sha256_file", spend(1))

    def render(*args):
        export.load_full_linear()
        clock[0] += 3

    def write(*args):
        clock[0] += 11
        export.validate_output()
        export._sha256_file()

    monkeypatch.setattr(export, "render_linear", render)
    monkeypatch.setattr(export, "_write_safely", write)
    samples = {name: [] for name in ETAPAS}
    with loadtest._stage_meter(samples):
        export.render_linear()
        export.encode_jpeg()
        export._sha256_file()  # outside a write (re-check of a delivered file): not counted
        export._write_safely()
    assert samples == {
        "ler": [2],
        "filtros": [3],
        "codificar": [5],
        "conferir": [8],
        "gravar": [11],
    }


def test_24mp_option_generates_24_megapixel_photos(tmp_path, capsys):
    out = tmp_path / "carga"
    assert loadtest.main(["--sizes", "1", "--24mp", "--out", str(out)]) == 0
    photo = next((out / "origem-1").iterdir())
    with Image.open(photo) as image:
        assert image.size == (6000, 4000)
    delivered = next((out / "entrega-1").iterdir())
    with Image.open(delivered) as image:
        assert image.size == (6000, 4000)
    report = json.loads((out / "relatorio.json").read_text(encoding="utf-8"))
    assert report["foto"] == {"largura": 6000, "altura": 4000}
    brief = json.loads(capsys.readouterr().out)
    assert brief["tamanhos"][0]["etapas_por_foto_s"]["ler"]["fotos"] == 1


def test_measure_output_has_no_file_name_path_or_exif(tmp_path, capsys):
    out = tmp_path / "carga"
    assert loadtest.main(["--sizes", "3", "--out", str(out)]) == 0
    printed = capsys.readouterr()
    text = (out / "relatorio.json").read_text(encoding="utf-8") + printed.out + printed.err
    for private in (str(tmp_path), tmp_path.name, "IMG_", ".jpg", "NIKON", "SERIAL", "2026"):
        assert private.lower() not in text.lower(), private
