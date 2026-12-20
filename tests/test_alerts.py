import threading
import time

import numpy as np
import pytest

from fotolote import alerts, tone


class StubDetector:
    def __init__(self, boxes=(), available=True, error=None):
        self._boxes = list(boxes)
        self.available = available
        self._error = error

    def detect(self, linear):
        if self._error is not None:
            raise self._error
        return list(self._boxes)


def make_frame(bg=(0.25, 0.25, 0.25), shape=(100, 100)):
    frame = np.empty((*shape, 3), dtype=np.float32)
    frame[:] = bg
    return frame


def test_dark_face_box_flags_rosto_escuro():
    frame = make_frame(bg=(0.35, 0.35, 0.35))
    # Dark face region in the center: x=0.30..0.60, y=0.25..0.55
    frame[25:55, 30:60] = (0.03, 0.025, 0.02)
    detector = StubDetector([{"x": 0.30, "y": 0.25, "w": 0.30, "h": 0.30, "score": 0.92}])

    result = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=detector)
    assert "Rosto escuro" in result["alerts"]
    assert "Corte próximo" not in result["alerts"]
    assert result["detector_status"] == "ok"
    assert len(result["faces"]) == 1


def test_well_lit_face_box_does_not_flag_rosto_escuro():
    frame = make_frame(bg=(0.15, 0.15, 0.15))
    frame[25:55, 30:60] = (0.28, 0.22, 0.18)
    detector = StubDetector([{"x": 0.30, "y": 0.25, "w": 0.30, "h": 0.30, "score": 0.95}])

    result = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=detector)
    assert "Rosto escuro" not in result["alerts"]
    assert "Corte próximo" not in result["alerts"]
    assert result["detector_status"] == "ok"


def test_face_near_top_or_side_border_flags_corte_proximo():
    frame = make_frame(bg=(0.25, 0.25, 0.25))
    # Near top border (y = 0.01 < 0.04)
    top_detector = StubDetector([{"x": 0.35, "y": 0.01, "w": 0.25, "h": 0.25, "score": 0.9}])
    top_res = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=top_detector)
    assert "Corte próximo" in top_res["alerts"]

    # Near right border (x + w = 0.98 > 0.96)
    side_detector = StubDetector([{"x": 0.78, "y": 0.25, "w": 0.20, "h": 0.25, "score": 0.9}])
    side_res = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=side_detector)
    assert "Corte próximo" in side_res["alerts"]


def test_no_face_detected_degrades_cleanly():
    frame = make_frame(bg=(0.20, 0.20, 0.20))
    detector = StubDetector([])

    detected = alerts.detect_faces(frame, detector=detector)
    assert detected["boxes"] == []
    assert detected["status"] in {"sem_rosto", "ok"}

    result = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=detector)
    assert "Rosto escuro" not in result["alerts"]
    assert "Corte próximo" not in result["alerts"]
    assert result["detector_status"] in {"sem_rosto", "ok"}


def test_detector_exception_degrades_cleanly_and_preserves_other_alerts():
    frame = make_frame(bg=(0.20, 0.20, 0.20))
    # Add clipped highlights patch (10% of image >= 0.02 threshold)
    frame[:20, :50] = (1.0, 1.0, 1.0)
    broken = StubDetector(error=RuntimeError("falha simulada na inferência CPU"))

    detected = alerts.detect_faces(frame, detector=broken)
    assert detected["boxes"] == []
    assert detected["status"] in {"falha", "indisponivel"}

    result = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=broken)
    assert result["detector_status"] in {"falha", "indisponivel"}
    assert "Rosto escuro" not in result["alerts"]
    assert "Branco sem detalhe" in result["alerts"]


def test_default_yunet_detector_unavailable_degrades_cleanly_without_network(tmp_path, monkeypatch):
    missing_model = tmp_path / "inexistente_yunet.onnx"
    monkeypatch.setenv("FOTOLOTE_YUNET_MODEL", str(missing_model))
    yunet = alerts.YuNetFaceDetector(model_path=missing_model)
    assert yunet.available is False

    frame = make_frame(bg=(0.22, 0.22, 0.22))
    detected = alerts.detect_faces(frame, detector=yunet)
    assert detected["boxes"] == []
    assert detected["status"] == "indisponivel"

    result = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=yunet)
    assert result["detector_status"] == "indisponivel"
    assert result["alerts"] == []


def test_branco_sem_detalhe_cor_incerta_and_falha_de_leitura():
    # Clipped highlights -> Branco sem detalhe
    clipped_frame = make_frame(bg=(0.25, 0.25, 0.25))
    clipped_frame[:25, :25] = (0.995, 0.995, 0.995)
    res_clip = alerts.evaluate_alerts(
        clipped_frame,
        controls=tone.neutral(),
        detector=StubDetector([], available=False),
    )
    assert "Branco sem detalhe" in res_clip["alerts"]

    # Strong colour cast -> Cor incerta (unless B&W is enabled!)
    cast_frame = make_frame(bg=(0.45, 0.14, 0.08))
    res_cast = alerts.evaluate_alerts(
        cast_frame,
        controls=tone.neutral(),
        detector=StubDetector([], available=False),
    )
    assert "Cor incerta" in res_cast["alerts"]

    # In explicit B&W mode, colour cast should not trigger Cor incerta
    res_bw = alerts.evaluate_alerts(
        cast_frame,
        controls={**tone.neutral(), "bw": True},
        detector=StubDetector([], available=False),
    )
    assert "Cor incerta" not in res_bw["alerts"]

    # Unreadable source -> Falha de leitura
    res_err = alerts.evaluate_alerts(None, read_error=True)
    assert res_err["alerts"] == ["Falha de leitura"]


def test_select_random_sample_counts_exclusions_and_determinism():
    ids_120 = [f"p{i:03d}" for i in range(120)]
    alerted_20 = set(ids_120[:20])  # leaves 100 released photos
    sample_100 = alerts.select_random_sample(ids_120, alerted_20, ratio=0.10, minimum=5, seed=42)
    assert len(sample_100) == 10
    assert not (set(sample_100) & alerted_20)
    assert sample_100 == alerts.select_random_sample(
        ids_120, alerted_20, ratio=0.10, minimum=5, seed=42
    )
    assert sample_100 != alerts.select_random_sample(
        ids_120, alerted_20, ratio=0.10, minimum=5, seed=99
    )

    # 20 released photos -> minimum 5
    ids_22 = [f"m{i:02d}" for i in range(22)]
    sample_20 = alerts.select_random_sample(ids_22, {"m00", "m01"}, ratio=0.10, minimum=5, seed=42)
    assert len(sample_20) == 5
    assert "m00" not in sample_20 and "m01" not in sample_20

    # 3 released photos (< 5) -> all 3 sampled
    ids_5 = ["a", "b", "c", "d", "e"]
    sample_3 = alerts.select_random_sample(ids_5, {"a", "d"}, ratio=0.10, minimum=5, seed=42)
    assert sorted(sample_3) == ["b", "c", "e"]

    # 0 released photos -> empty
    assert alerts.select_random_sample(["x"], {"x"}, ratio=0.10, minimum=5, seed=42) == []
    with pytest.raises(ValueError):
        alerts.select_random_sample(["x"], set(), ratio=1.5)


def test_yunet_detector_with_mocked_cv2_and_local_model(tmp_path, monkeypatch):
    model_file = tmp_path / "yunet_local.onnx"
    model_file.write_bytes(b"synthetic-onnx")

    class FakeEngine:
        def detect(self, bgr):
            assert bgr.dtype == np.uint8
            assert bgr.shape == (80, 100, 3)
            faces = np.array([[20.0, 15.0, 30.0, 30.0, 0.0, 0.0, 0.91]], dtype=np.float32)
            return 1, faces

    class FakeFaceDetectorYN:
        @staticmethod
        def create(model, config, size, score_thresh, nms_thresh, top_k):
            assert model == str(model_file)
            assert size == (100, 80)
            return FakeEngine()

    class FakeCV2:
        FaceDetectorYN = FakeFaceDetectorYN

    monkeypatch.setattr(alerts, "_load_cv2", lambda: FakeCV2)
    yunet = alerts.YuNetFaceDetector(model_path=model_file)
    assert yunet.available is True

    frame = make_frame(bg=(0.30, 0.30, 0.30), shape=(80, 100))
    frame[12:36, 20:50] = (0.02, 0.02, 0.02)
    res = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=yunet)
    assert "Rosto escuro" in res["alerts"]
    assert res["detector_status"] == "ok"

    # Tiny frame (<16px) returns empty boxes safely
    tiny = make_frame(shape=(8, 8))
    assert yunet.detect(tiny) == []


def test_nan_face_box_bottom_border_crop_and_yunet_instance_reuse(tmp_path, monkeypatch):
    frame = make_frame(bg=(0.25, 0.25, 0.25), shape=(100, 100))

    # NaN coordinates in face box must degrade cleanly without uncaught ValueError
    nan_detector = StubDetector([{"x": float("nan"), "y": 0.2, "w": 0.3, "h": 0.3, "score": 0.9}])
    nan_detected = alerts.detect_faces(frame, detector=nan_detector)
    assert nan_detected["boxes"] == []
    assert nan_detected["status"] in {"sem_rosto", "falha"}
    nan_eval = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=nan_detector)
    assert "Rosto escuro" not in nan_eval["alerts"]

    # Face box near bottom border (y + h = 0.98 > 0.96) -> flags Corte próximo
    bottom_detector = StubDetector([{"x": 0.35, "y": 0.75, "w": 0.25, "h": 0.23, "score": 0.9}])
    bottom_eval = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=bottom_detector)
    assert "Corte próximo" in bottom_eval["alerts"]

    # YuNetFaceDetector reuses underlying engine via setInputSize instead of calling create() twice
    model_file = tmp_path / "yunet_reuse.onnx"
    model_file.write_bytes(b"synthetic-onnx")
    calls = {"create": 0, "setInputSize": []}

    class ReusableEngine:
        def setInputSize(self, size):
            calls["setInputSize"].append(size)

        def detect(self, bgr):
            return 1, None

    class CountingFaceDetectorYN:
        @staticmethod
        def create(model, config, size, score_thresh, nms_thresh, top_k):
            calls["create"] += 1
            return ReusableEngine()

    class FakeCV2:
        FaceDetectorYN = CountingFaceDetectorYN

    monkeypatch.setattr(alerts, "_load_cv2", lambda: FakeCV2)
    yunet = alerts.YuNetFaceDetector(model_path=model_file)
    yunet.detect(make_frame(shape=(80, 100)))
    yunet.detect(make_frame(shape=(60, 90)))
    assert calls["create"] == 1
    assert (90, 60) in calls["setInputSize"]


def test_yunet_detector_serializes_concurrent_threads_with_lock(tmp_path, monkeypatch):
    model_file = tmp_path / "yunet_threaded.onnx"
    model_file.write_bytes(b"synthetic-onnx")
    mismatches = []

    class RaceSensitiveEngine:
        def __init__(self, initial_size):
            self.current_size = initial_size

        def setInputSize(self, size):
            self.current_size = size
            # Yield GIL between setInputSize and detect to expose any missing lock
            time.sleep(0.01)

        def detect(self, bgr):
            h, w = bgr.shape[:2]
            if self.current_size != (w, h):
                mismatches.append((self.current_size, (w, h)))
            return 1, None

    class ThreadedFaceDetectorYN:
        @staticmethod
        def create(model, config, size, score_thresh, nms_thresh, top_k):
            return RaceSensitiveEngine(size)

    class FakeCV2:
        FaceDetectorYN = ThreadedFaceDetectorYN

    monkeypatch.setattr(alerts, "_load_cv2", lambda: FakeCV2)
    yunet = alerts.YuNetFaceDetector(model_path=model_file)
    # Warm up engine creation first so both worker threads hit setInputSize + detect concurrently
    yunet.detect(make_frame(shape=(50, 50)))

    errors = []

    def worker(shape):
        try:
            for _ in range(6):
                yunet.detect(make_frame(shape=shape))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=((80, 100),))
    t2 = threading.Thread(target=worker, args=((64, 120),))
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert errors == []
    assert mismatches == []


def test_off_reference_alert_is_nominal_but_never_computed_from_the_image():
    assert alerts.ALERT_OFF_REFERENCE == "Luz diferente da referência"
    assert alerts.ALERT_OFF_REFERENCE in alerts.NOMINAL_ALERTS
    frame = make_frame(shape=(40, 40))
    assert alerts.ALERT_OFF_REFERENCE not in alerts.evaluate_alerts(frame)["alerts"]


# ------------------------------------------------- F24: texts, where, and the suggested fix

FACE = {"x": 0.30, "y": 0.25, "w": 0.30, "h": 0.30, "score": 0.9}


def dark_face_frame(face=0.04, bg=0.30):
    frame = make_frame(bg=(bg, bg, bg))
    frame[25:55, 30:60] = (face, face, face)
    return frame


@pytest.mark.parametrize("name", alerts.NOMINAL_ALERTS)
def test_every_alert_has_plain_texts(name):
    info = alerts.describe(name)
    assert info["aviso"] == info["titulo"] == name
    for key in ("explicacao", "o_que_fazer"):
        assert isinstance(info[key], str) and len(info[key]) > 15 and info[key].endswith(".")
    no_fix = (alerts.ALERT_CLOSE_CROP, alerts.ALERT_READ_FAILURE, alerts.ALERT_HARD_LIGHT)
    has_fix = name not in no_fix
    assert (info["botao"] is not None) is has_fix
    assert info["pode_dispensar"] is (name != alerts.ALERT_READ_FAILURE)
    text = " ".join(str(v) for v in info.values())
    for jargon in ("EV", "pixel", "histograma", "clipping", "luma", "RGB", "limiar"):
        assert jargon not in text
    if name == alerts.ALERT_READ_FAILURE:
        assert "não entra na gravação" in info["o_que_fazer"]
    info["titulo"] = "x"  # a copy: the table is not changed by callers
    assert alerts.describe(name)["titulo"] == name


def test_describe_refuses_unknown_names():
    for bad in ("Olhos fechados", "", None, 3):
        with pytest.raises(ValueError, match="Aviso desconhecido"):
            alerts.describe(bad)


def test_evaluate_alerts_keeps_its_shape_and_details_add_measure_and_region():
    frame = dark_face_frame()
    detector = StubDetector([FACE])
    plain = alerts.evaluate_alerts(frame, controls=tone.neutral(), detector=detector)
    assert set(plain) == {"alerts", "faces", "detector_status"}
    full = alerts.alert_details(frame, controls=tone.neutral(), detector=detector)
    assert full["alerts"] == plain["alerts"] == ["Rosto escuro"]
    dark = full["detalhes"]["Rosto escuro"]
    assert dark["medida"] == pytest.approx(0.04, abs=0.005)
    assert dark["regiao"] == {"x": 0.3, "y": 0.25, "w": 0.3, "h": 0.3}


def test_details_point_at_the_darkest_face_the_border_face_and_the_white_area():
    frame = dark_face_frame(face=0.06)
    frame[60:90, 0:20] = (0.02, 0.02, 0.02)  # a darker face touching the left border
    frame[0:20, 70:100] = (1.0, 1.0, 1.0)  # a blown window, 6% of the frame
    edge = {"x": 0.0, "y": 0.60, "w": 0.20, "h": 0.30, "score": 0.8}
    full = alerts.alert_details(frame, controls=tone.neutral(), detector=StubDetector([FACE, edge]))
    assert set(full["alerts"]) == {"Rosto escuro", "Corte próximo", "Branco sem detalhe"}
    assert full["detalhes"]["Rosto escuro"]["regiao"]["x"] == 0.0  # the darkest one
    assert full["detalhes"]["Corte próximo"]["regiao"] == {"x": 0.0, "y": 0.6, "w": 0.2, "h": 0.3}
    white = full["detalhes"]["Branco sem detalhe"]
    assert white["medida"] == pytest.approx(0.06, abs=0.005)
    assert white["regiao"] == {"x": 0.7, "y": 0.0, "w": 0.3, "h": 0.2}
    for box in (d["regiao"] for d in full["detalhes"].values()):
        assert 0 <= box["x"] <= 1 and 0 <= box["y"] <= 1
        assert box["x"] + box["w"] <= 1.0001 and box["y"] + box["h"] <= 1.0001


def test_uncertain_colour_has_a_measure_and_no_region_and_read_failure_has_nothing():
    frame = make_frame(bg=(0.6, 0.2, 0.05))
    full = alerts.alert_details(frame, controls=tone.neutral(), detector=StubDetector([]))
    assert full["alerts"] == ["Cor incerta"]
    assert full["detalhes"]["Cor incerta"]["regiao"] is None
    assert full["detalhes"]["Cor incerta"]["medida"] >= alerts.COLOR_CAST_THRESHOLD
    failed = alerts.alert_details(None, read_error=True)
    assert failed["alerts"] == ["Falha de leitura"]
    assert failed["detalhes"] == {"Falha de leitura": {"medida": None, "regiao": None}}


@pytest.mark.parametrize("face", [0.03, 0.05, 0.08])
def test_dark_face_fix_brightens_the_face_without_a_new_alert(face):
    frame = dark_face_frame(face=face)
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    fix = alerts.suggest_fix("Rosto escuro", frame, base, detector=detector)
    assert fix["resolve"] is True
    assert fix["depois"] >= alerts.FACE_FIX_LUMA > alerts.FACE_DARK_LUMA > fix["antes"]
    assert fix["controls"]["exposure_ev"] > 0 or fix["controls"]["shadows"] > 0
    assert fix["controls"]["exposure_ev"] <= 1.5
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
    assert after["alerts"] == []
    # just enough: the face does not jump far above the limit
    assert fix["depois"] < 0.25


def test_dark_face_fix_stops_before_blowing_the_whites():
    frame = dark_face_frame(face=0.012, bg=0.80)  # bright room: raising the light clips it
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    fix = alerts.suggest_fix("Rosto escuro", frame, base, detector=detector)
    assert fix is not None and fix["resolve"] is False
    assert fix["antes"] < fix["depois"] < alerts.FACE_DARK_LUMA
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
    assert after["alerts"] == ["Rosto escuro"]  # better, still flagged, nothing new


def test_dark_face_fix_is_absent_when_nothing_safe_helps():
    frame = dark_face_frame(face=0.0, bg=0.30)  # pure black: no light to raise
    fix = alerts.suggest_fix(
        "Rosto escuro",
        frame,
        tone.normalize_controls(tone.neutral()),
        detector=StubDetector([FACE]),
    )
    assert fix is None


def test_clipped_white_fix_recovers_the_whites_gently():
    frame = make_frame(bg=(0.30, 0.30, 0.30))
    frame[0:20, 50:100] = (1.0, 1.0, 1.0)  # 10% blown
    base = tone.normalize_controls(tone.neutral())
    detector = StubDetector([])
    fix = alerts.suggest_fix("Branco sem detalhe", frame, base, detector=detector)
    assert fix["resolve"] is True and fix["depois"] < alerts.WHITE_CLIP_THRESHOLD <= fix["antes"]
    changed = {k for k in base if fix["controls"][k] != base[k]}
    assert changed and changed <= {"highlights", "whites", "exposure_ev"}
    assert fix["controls"]["exposure_ev"] == 0.0  # exposure only as the last resort
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
    assert after["alerts"] == []
    # the rest of the picture keeps its light (within a tenth of a stop)
    rendered = tone.apply(frame, fix["controls"])
    assert float(rendered[60, 20, 1]) == pytest.approx(0.30, rel=0.07)


def test_clipped_white_fix_caused_by_exposure_takes_the_exposure_down_last():
    frame = make_frame(bg=(0.60, 0.60, 0.60))
    base = tone.normalize_controls({**tone.neutral(), "exposure_ev": 1.6})
    fix = alerts.suggest_fix("Branco sem detalhe", frame, base, detector=StubDetector([]))
    assert fix["resolve"] is True and fix["depois"] < fix["antes"]
    assert fix["controls"]["exposure_ev"] <= base["exposure_ev"]


def test_clipped_white_fix_never_creates_a_dark_face():
    frame = dark_face_frame(face=0.11, bg=0.30)
    frame[0:20, 50:100] = (4.0, 4.0, 4.0)  # only a strong exposure cut would recover this
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    fix = alerts.suggest_fix("Branco sem detalhe", frame, base, detector=detector)
    if fix is not None:
        after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
        assert "Rosto escuro" not in after["alerts"]
        assert fix["depois"] < fix["antes"]


def test_uncertain_colour_fix_uses_the_reference_colour_only_when_it_helps():
    frame = make_frame(bg=(0.50, 0.25, 0.10))  # warm cast
    detector = StubDetector([])
    base = tone.normalize_controls(tone.neutral())
    assert "Cor incerta" in alerts.evaluate_alerts(frame, controls=base)["alerts"]
    cooler = tone.normalize_controls({**tone.neutral(), "temperature": -1.0, "exposure_ev": 0.7})
    fix = alerts.suggest_fix(
        "Cor incerta", frame, base, detector=detector, reference_controls=cooler
    )
    assert fix["depois"] < fix["antes"]
    assert fix["controls"]["temperature"] == -1.0 and fix["controls"]["wb"] == cooler["wb"]
    assert fix["controls"]["exposure_ev"] == base["exposure_ev"]  # only the colour is taken
    warmer = tone.normalize_controls({**tone.neutral(), "temperature": 0.8})
    for useless in (warmer, base, None):
        assert (
            alerts.suggest_fix(
                "Cor incerta", frame, base, detector=detector, reference_controls=useless
            )
            is None
        )


def test_off_reference_fix_copies_the_reference_light_and_keeps_the_geometry():
    frame = make_frame(bg=(0.20, 0.20, 0.20))
    crop = {"rotate_deg": 1.0, "crop": None, "origem": "manual"}
    base = tone.normalize_controls({**tone.neutral(), "exposure_ev": 1.5, "geometry": crop})
    ref = tone.normalize_controls(
        {**tone.neutral(), "exposure_ev": 0.4, "shadows": 0.2, "bw": True}
    )
    fix = alerts.suggest_fix(
        alerts.ALERT_OFF_REFERENCE, frame, base, detector=StubDetector([]), reference_controls=ref
    )
    assert fix["resolve"] is True
    for key in ("exposure_ev", "shadows", "highlights", "whites", "blacks", "temperature", "bw"):
        assert fix["controls"][key] == ref[key]
    assert fix["controls"]["geometry"] == base["geometry"]
    assert alerts.suggest_fix(alerts.ALERT_OFF_REFERENCE, frame, base) is None
    # copying a reference that would blow this photo is not offered
    hot = tone.normalize_controls({**tone.neutral(), "exposure_ev": 3.0})
    assert (
        alerts.suggest_fix(alerts.ALERT_OFF_REFERENCE, frame, base, reference_controls=hot) is None
    )


def test_no_automatic_fix_for_crop_read_failure_absent_alert_or_unknown_name():
    frame = make_frame()
    base = tone.normalize_controls(tone.neutral())
    edge = StubDetector([{"x": 0.0, "y": 0.3, "w": 0.2, "h": 0.2, "score": 0.9}])
    assert alerts.suggest_fix("Corte próximo", frame, base, detector=edge) is None
    assert alerts.suggest_fix("Falha de leitura", None, base) is None
    assert alerts.suggest_fix("Rosto escuro", frame, base, detector=StubDetector([])) is None
    assert alerts.suggest_fix("Branco sem detalhe", frame, base) is None
    with pytest.raises(ValueError, match="Aviso desconhecido"):
        alerts.suggest_fix("Olhos fechados", frame, base)


def test_changes_are_described_the_way_the_sliders_show_them():
    before = tone.normalize_controls(tone.neutral())
    after = tone.normalize_controls(
        {**before, "exposure_ev": 0.5, "highlights": 0.25, "shadows": 0.2, "bw": True}
    )
    lines = alerts.describe_changes(before, after)
    assert lines == [
        {"controle": "Exposição", "de": "0,00", "para": "+0,50"},
        {"controle": "Sombras", "de": "0", "para": "+20"},
        {"controle": "Realces", "de": "0", "para": "-25"},  # the slider is inverted
        {"controle": "Preto e Branco", "de": "desligado", "para": "ligado"},
    ]
    assert alerts.changes_text(lines) == (
        "Exposição de 0,00 para +0,50. Sombras de 0 para +20. Realces de 0 para -25. "
        "Preto e Branco de desligado para ligado."
    )
    wb = {**before, "wb": {"mode": "captura", "gains": [1.2, 1.0, 0.9]}}
    assert alerts.describe_changes(before, tone.normalize_controls(wb)) == [
        {"controle": "Cor", "de": "a desta foto", "para": "a da referência"}
    ]
    assert alerts.describe_changes(before, before) == []
    assert alerts.changes_text([]) == ""


def test_dark_face_fix_is_absent_when_the_first_step_would_blow_the_room():
    frame = dark_face_frame(face=0.03, bg=0.93)
    fix = alerts.suggest_fix(
        "Rosto escuro",
        frame,
        tone.normalize_controls(tone.neutral()),
        detector=StubDetector([FACE]),
    )
    assert fix is None


def test_clipped_white_fix_gives_up_when_the_next_step_would_darken_a_face():
    frame = dark_face_frame(face=0.1005, bg=0.30)
    frame[0:20, 50:100] = (4.0, 4.0, 4.0)
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    assert alerts.evaluate_alerts(frame, controls=base, detector=detector)["alerts"] == [
        "Branco sem detalhe"
    ]
    assert alerts.suggest_fix("Branco sem detalhe", frame, base, detector=detector) is None


def test_clipped_white_fix_skips_controls_already_at_their_end():
    frame = make_frame(bg=(0.30, 0.30, 0.30))
    frame[0:20, 50:100] = (2.0, 1.0, 0.5)  # a coloured light: one channel stays blown
    base = tone.normalize_controls({**tone.neutral(), "highlights": 1.0, "whites": -1.0})
    detector = StubDetector([])
    assert alerts.evaluate_alerts(frame, controls=base)["alerts"] == ["Branco sem detalhe"]
    fix = alerts.suggest_fix("Branco sem detalhe", frame, base, detector=detector)
    assert fix["resolve"] is True and -1.0 <= fix["controls"]["exposure_ev"] < 0.0
    assert (fix["controls"]["highlights"], fix["controls"]["whites"]) == (1.0, -1.0)
    assert fix["depois"] < fix["antes"]


def test_uncertain_colour_fix_that_clears_the_alert_reports_resolve():
    frame = make_frame(bg=(0.40, 0.25, 0.12))
    base = tone.normalize_controls(tone.neutral())
    cooler = tone.normalize_controls({**tone.neutral(), "temperature": -1.0})
    fix = alerts.suggest_fix(
        "Cor incerta", frame, base, detector=StubDetector([]), reference_controls=cooler
    )
    assert fix["resolve"] is True and fix["depois"] < alerts.COLOR_CAST_THRESHOLD <= fix["antes"]
    assert alerts.evaluate_alerts(frame, controls=fix["controls"])["alerts"] == []


def test_fixed_text_per_alert():
    assert alerts.fixed_text("Rosto escuro") == "Rosto clareado."
    assert alerts.fixed_text("Corte próximo") is None and alerts.fixed_text("x") is None


# ------------------------------------------------ L05 repair: the fix is checked as it is saved


class FadingDetector:
    """Finds the face only while it is dark, as a real detector may after the light changes."""

    available = True

    def detect(self, linear):
        if float(np.asarray(linear)[40, 45, 0]) < 0.035:
            return [dict(FACE)]
        return []


def striped_frame(level=0.55, peak=0.85, face=0.02):
    """Fine bright stripes: sharpening overshoots them into pure white."""
    frame = make_frame(bg=(level, level, level))
    frame[:, ::2] = peak
    frame[25:55, 30:60] = (face, face, face)
    return frame


def test_fix_is_checked_with_sharpening_exactly_as_the_photo_will_be_saved():
    frame = striped_frame()
    detector = StubDetector([FACE])
    base = tone.normalize_controls({**tone.neutral(), "sharpen": 0.3})
    before = alerts.evaluate_alerts(frame, controls=base, detector=detector)["alerts"]
    assert before == ["Rosto escuro"]
    fix = alerts.suggest_fix("Rosto escuro", frame, base, detector=detector)
    assert fix is not None and fix["controls"]["sharpen"] == 0.3
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
    assert after["alerts"] == ["Rosto escuro"] and fix["resolve"] is False  # nothing new


def test_fix_uses_the_callers_final_controls_and_steps_back_until_they_are_safe():
    frame = striped_frame()
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    seen = []

    def finalize(candidate):  # the session recomputes sharpening from the new exposure
        seen.append(candidate["exposure_ev"])
        return {**candidate, "sharpen": 0.3 if candidate["exposure_ev"] > 0.15 else 0.0}

    plain = alerts.suggest_fix("Rosto escuro", frame, base, detector=detector)
    fix = alerts.suggest_fix("Rosto escuro", frame, base, detector=detector, finalize=finalize)
    assert plain["controls"]["exposure_ev"] > 0.15  # without sharpening it would go further
    assert fix is not None and 0 < fix["controls"]["exposure_ev"] <= 0.15
    assert fix["controls"] == finalize(fix["controls"]) and len(seen) >= 2
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=detector)
    assert after["alerts"] == ["Rosto escuro"] and fix["resolve"] is False


def test_fix_is_absent_when_every_final_candidate_would_raise_another_alert():
    frame = striped_frame(level=0.6, peak=0.9)
    base = tone.normalize_controls(tone.neutral())
    detector = StubDetector([FACE])
    assert alerts.suggest_fix("Rosto escuro", frame, base, detector=detector) is not None
    fix = alerts.suggest_fix(
        "Rosto escuro",
        frame,
        base,
        detector=detector,
        finalize=lambda candidate: {**candidate, "sharpen": 1.0},
    )
    assert fix is None


def test_fix_resolve_follows_the_detection_that_runs_when_the_photo_is_saved():
    frame = dark_face_frame(face=0.03, bg=0.80)  # bright room: the fix stops early
    base = tone.normalize_controls(tone.neutral())
    steady = alerts.suggest_fix("Rosto escuro", frame, base, detector=StubDetector([FACE]))
    assert steady["resolve"] is False
    fading = FadingDetector()
    fix = alerts.suggest_fix("Rosto escuro", frame, base, detector=fading)
    after = alerts.evaluate_alerts(frame, controls=fix["controls"], detector=fading)
    assert after["alerts"] == [] and fix["resolve"] is True


def test_partial_text_says_the_alert_stays_and_read_failure_points_at_the_retry_button():
    assert alerts.partial_text("Rosto escuro") == (
        "O programa clareou o rosto o quanto era seguro; o aviso continua para você decidir."
    )
    assert "o aviso continua" in alerts.partial_text("Branco sem detalhe")
    assert "o aviso continua" in alerts.partial_text("Cor incerta")
    assert alerts.partial_text("Corte próximo") is None and alerts.partial_text("x") is None
    card = alerts.describe("Falha de leitura")
    assert '"Tentar ler de novo"' in card["o_que_fazer"]
    assert "feche e abra" not in card["o_que_fazer"]
    assert card["tentar_de_novo"] is True and "tentar_de_novo" not in alerts.describe("Cor incerta")


# ------------------------------------------------- F22 repair: the light could not be measured


def test_hard_light_alert_is_nominal_explained_and_never_computed_from_the_image():
    assert alerts.ALERT_HARD_LIGHT == "Luz difícil de medir"
    assert alerts.ALERT_HARD_LIGHT in alerts.NOMINAL_ALERTS
    frame = make_frame(shape=(40, 40))
    assert alerts.ALERT_HARD_LIGHT not in alerts.evaluate_alerts(frame)["alerts"]
    info = alerts.describe(alerts.ALERT_HARD_LIGHT)
    assert info["titulo"] == "Luz difícil de medir" and info["botao"] is None
    assert info["pode_dispensar"] is True
    assert "não conseguiu medir bem a luz do assunto" in info["explicacao"].lower()
    assert "clareou com cuidado" in info["explicacao"]
    assert "Confira se o assunto está claro o bastante" in info["o_que_fazer"]
    assert "Exposição" in info["o_que_fazer"]
    assert alerts.fixed_text(alerts.ALERT_HARD_LIGHT) is None
    assert alerts.suggest_fix(alerts.ALERT_HARD_LIGHT, frame, tone.neutral()) is None


def test_hard_light_alert_follows_the_review_reasons_of_the_proposal():
    for reason in tone.REVIEW_ATTENTION:
        assert alerts.light_alerts(["cena escura, fundo preservado", reason]) == [
            "Luz difícil de medir"
        ]
    assert alerts.light_alerts([tone.REVIEW_UNCERTAIN, tone.REVIEW_EXTREME]) == [
        "Luz difícil de medir"
    ]
    quiet = ["ganho reduzido para proteger realces", "área estourada, revisar realces"]
    assert alerts.light_alerts([*quiet, "ISO ausente", "quadro isolado do grupo"]) == []
    # a gain above the ceiling alone is not a hard light: the proposal is still the measured one
    assert alerts.light_alerts([tone.REVIEW_EXTREME, "cena escura, fundo preservado"]) == []
    assert alerts.light_alerts([]) == []


def test_stored_session_alerts_are_carried_over_a_new_measure_of_the_same_edit():
    carry = alerts.carry_session_alerts
    assert carry(["Rosto escuro", "Luz difícil de medir"], ["Branco sem detalhe"]) == [
        "Branco sem detalhe",
        "Luz difícil de medir",
    ]
    assert carry(["Luz difícil de medir"], ["Luz difícil de medir"]) == ["Luz difícil de medir"]
    assert carry(["Rosto escuro", "Falha de leitura"], []) == []
    assert carry([], ["Cor incerta"]) == ["Cor incerta"]


def test_fix_is_dropped_when_the_saved_controls_would_not_help_or_would_alert():
    frame = dark_face_frame(face=0.03, bg=0.30)
    detector = StubDetector([FACE])
    base = tone.normalize_controls(tone.neutral())
    assert alerts.suggest_fix("Rosto escuro", frame, base, detector=detector) is not None
    undone = alerts.suggest_fix(  # the caller's final controls throw the change away
        "Rosto escuro", frame, base, detector=detector, finalize=lambda candidate: dict(base)
    )
    assert undone is None
    reference = tone.normalize_controls({**tone.neutral(), "exposure_ev": 0.2})
    assert (
        alerts.suggest_fix(
            "Luz diferente da referência",
            frame,
            base,
            detector=detector,
            reference_controls=reference,
        )["controls"]["exposure_ev"]
        == 0.2
    )
    blown = alerts.suggest_fix(
        "Luz diferente da referência",
        frame,
        base,
        detector=detector,
        reference_controls=reference,
        finalize=lambda candidate: {**candidate, "exposure_ev": 4.0},
    )
    assert blown is None
