"""F80: the performance ruler (scripts/desempenho.py). No window and no browser here."""

import importlib.util
import json
import threading
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "desempenho.py"
_spec = importlib.util.spec_from_file_location("desempenho", SCRIPT)
regua = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(regua)

SMALL = (320, 200)


def _report(median, samples=None):
    return {"casos": {"soltar": {"mediana_ms": median, "amostras_ms": samples or [median] * 5}}}


def test_second_measurement_waits_for_the_first(tmp_path):
    lock = tmp_path / "trava"
    order = []

    def second():
        with regua.trava(lock):
            order.append("segunda")

    with regua.trava(lock):
        thread = threading.Thread(target=second)
        thread.start()
        time.sleep(0.4)
        order.append("primeira terminou")
    thread.join(10)
    assert order == ["primeira terminou", "segunda"]


def test_interrupted_measurement_frees_the_lock_and_removes_only_its_own(tmp_path):
    work_parent = tmp_path / "temporarios"
    work_parent.mkdir()
    foreign = work_parent / "alheio.txt"
    foreign.write_text("fica", encoding="utf8")
    seen = []

    def interrupted(context):
        (context.work / "foto.jpg").write_bytes(b"x")
        seen.append(context.work)
        raise KeyboardInterrupt

    out = tmp_path / "saida"
    lock = tmp_path / "trava"
    with pytest.raises(KeyboardInterrupt):
        regua.executar(out, interrupted, lock_path=lock, work_parent=work_parent)
    assert seen and not seen[0].exists()
    assert foreign.read_text(encoding="utf8") == "fica"
    assert not out.exists()
    with regua.trava(lock, wait=False):
        pass


@pytest.mark.parametrize("with_file", [False, True])
def test_existing_output_folder_is_refused(tmp_path, with_file):
    out = tmp_path / "saida"
    out.mkdir()
    if with_file:
        (out / "desempenho.json").write_text("{}", encoding="utf8")
    with pytest.raises(ValueError):
        regua.executar(out, lambda context: {}, lock_path=tmp_path / "trava")
    assert out.is_dir()


@pytest.mark.parametrize(
    ("before", "after", "word"),
    [(100, 105, "igual"), (100, 96, "igual"), (100, 70, "ganho"), (100, 130, "perda")],
)
def test_comparison_only_calls_a_difference_beyond_the_variation(before, after, word):
    lines = regua.comparar(_report(before), _report(after))
    assert [(line["caso"], line["resultado"]) for line in lines] == [("soltar", word)]


def test_noisy_samples_widen_what_counts_as_equal():
    noisy = [60, 80, 100, 120, 140]
    assert regua.comparar(_report(100, noisy), _report(75, noisy))[0]["resultado"] == "igual"


def test_report_of_a_real_server_run_has_no_path(tmp_path):
    out = tmp_path / "saida"
    code = regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "soltar", "--repeticoes", "2"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    text = (out / "desempenho.json").read_text(encoding="utf8")
    report = json.loads(text)
    case = report["casos"]["soltar"]
    assert code == 0
    assert case["modo"] == "servidor" and case["repeticoes"] == 2 and case["mediana_ms"] > 0
    assert {"ler", "calcular", "codificar"} <= set(case["etapas"])
    assert report["maquina"]["processador"] is not None
    assert str(tmp_path) not in text and tmp_path.name not in text


def test_a_failing_case_keeps_the_others_and_hides_the_message(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError(f"não achei {tmp_path}")

    monkeypatch.setitem(regua.SERVER_CASES, "soltar", broken)
    out = tmp_path / "saida"
    regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "soltar", "--so", "foto-fria"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    text = (out / "desempenho.json").read_text(encoding="utf8")
    cases = json.loads(text)["casos"]
    assert cases["soltar"]["erro"] == "OSError"
    assert cases["foto-fria"]["mediana_ms"] > 0
    assert tmp_path.name not in text


def test_a_vanished_internal_name_leaves_the_stage_empty(tmp_path, monkeypatch):
    from fotolote import preview

    monkeypatch.delattr(preview, "_load_proxy_linear")
    out = tmp_path / "saida"
    regua.main(
        ["--saida", str(out), "--so-servidor", "--so", "foto-fria", "--repeticoes", "1"],
        size=SMALL,
        lock_path=tmp_path / "trava",
        work_parent=tmp_path,
    )
    case = json.loads((out / "desempenho.json").read_text(encoding="utf8"))["casos"]["foto-fria"]
    assert "erro" not in case
    assert case["etapas"] == {"ler": None, "calcular": None, "codificar": None}
    assert case["mediana_ms"] is None


def test_the_end_is_the_first_sharp_picture_of_the_last_one():
    changes = [
        {"t": 10, "sig": "a", "leve": True},
        {"t": 20, "sig": "b", "leve": True},
        {"t": 30, "sig": "c", "leve": False},
        {"t": 90, "sig": "c", "leve": False},  # the same pixels asked again
    ]
    assert regua.final_change(changes)["t"] == 30
    assert regua.final_change(changes[:2])["t"] == 20
    assert regua.final_change([]) is None


def test_drag_delay_goes_from_the_movement_to_the_picture_of_that_position():
    inputs = [(0, 0.1), (16, 0.2), (32, 0.3), (48, 0.2)]
    pictures = [(40, 0.1), (100, 0.2), (120, 0.9)]
    assert regua.drag_delays(inputs, pictures) == [40, 52]


def test_websocket_frames_round_trip():
    for length in (5, 200, 70_000):
        payload = bytes(range(256)) * (length // 256 + 1)
        payload = payload[:length]
        stream = iter([regua.encode_frame(1, payload, mask=b"\x01\x02\x03\x04")])
        data = bytearray(next(stream))

        def read(n, data=data):
            piece = bytes(data[:n])
            del data[:n]
            return piece

        assert regua.decode_frame(read) == (True, 1, payload)
        assert not data
