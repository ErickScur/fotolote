"""Local photo alerts, pluggable CPU face-box detection, and 10% random release sampling."""

import math
import os
import random
import threading
from pathlib import Path

import numpy as np

from . import tone
from .inventory import linked

ALERT_DARK_FACE = "Rosto escuro"
ALERT_CLIPPED_WHITE = "Branco sem detalhe"
ALERT_UNCERTAIN_COLOR = "Cor incerta"
ALERT_CLOSE_CROP = "Corte próximo"
ALERT_READ_FAILURE = "Falha de leitura"
ALERT_OFF_REFERENCE = "Luz diferente da referência"  # added by the session (F21), not measured
ALERT_HARD_LIGHT = "Luz difícil de medir"  # added by the session (F22) with the automatic edit
NOMINAL_ALERTS = (
    ALERT_DARK_FACE,
    ALERT_CLIPPED_WHITE,
    ALERT_UNCERTAIN_COLOR,
    ALERT_CLOSE_CROP,
    ALERT_READ_FAILURE,
    ALERT_OFF_REFERENCE,
    ALERT_HARD_LIGHT,
)

FACE_DARK_LUMA = 0.10
FACE_BORDER_MARGIN = 0.04
WHITE_CLIP_THRESHOLD = 0.02
COLOR_CAST_THRESHOLD = 0.80


def _load_cv2():
    try:
        import cv2  # type: ignore[import-not-found]
    except ImportError:
        return None
    return cv2 if hasattr(cv2, "FaceDetectorYN") else None


class YuNetFaceDetector:
    """Optional local CPU face-box detector (OpenCV YuNet). Never uses network or face identity."""

    def __init__(self, model_path=None, score_threshold=0.6):
        chosen = model_path if model_path is not None else os.environ.get("FOTOLOTE_YUNET_MODEL")
        self._model_path = Path(chosen) if chosen else None
        self._score_threshold = float(score_threshold)
        self._cv2 = _load_cv2()
        self._engine = None
        self._lock = threading.Lock()

    @property
    def available(self):
        if self._cv2 is None or self._model_path is None:
            return False
        try:
            return (
                self._model_path.exists()
                and self._model_path.is_file()
                and not linked(self._model_path)
            )
        except OSError:
            return False

    def detect(self, linear):
        if not self.available:
            return []
        arr = np.clip(np.asarray(linear, dtype=np.float32), 0.0, 1.0)
        srgb = np.where(arr <= 0.0031308, 12.92 * arr, 1.055 * arr ** (1 / 2.4) - 0.055)
        rgb8 = np.rint(srgb * 255).astype(np.uint8)
        bgr = rgb8[..., ::-1].copy()
        height, width = bgr.shape[:2]
        if height < 16 or width < 16:
            return []
        with self._lock:
            if self._engine is None:
                self._engine = self._cv2.FaceDetectorYN.create(
                    str(self._model_path),
                    "",
                    (width, height),
                    self._score_threshold,
                    0.3,
                    50,
                )
            elif hasattr(self._engine, "setInputSize"):
                self._engine.setInputSize((width, height))
            _, faces = self._engine.detect(bgr)
        if faces is None:
            return []
        boxes = []
        for row in faces:
            x, y, w, h = (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
            score = float(row[-1])
            boxes.append(
                {
                    "x": max(x / width, 0.0),
                    "y": max(y / height, 0.0),
                    "w": min(w / width, 1.0),
                    "h": min(h / height, 1.0),
                    "score": score,
                }
            )
        return boxes


def _sanitize_boxes(raw_boxes):
    clean = []
    for item in raw_boxes or ():
        if type(item) is not dict:
            continue
        try:
            rx = float(item.get("x", 0.0))
            ry = float(item.get("y", 0.0))
            rw = float(item.get("w", 0.0))
            rh = float(item.get("h", 0.0))
            score = float(item.get("score", 1.0))
        except (TypeError, ValueError):
            continue
        if not all(math.isfinite(v) for v in (rx, ry, rw, rh, score)):
            continue
        x = tone.clamp(rx, 0.0, 1.0)
        y = tone.clamp(ry, 0.0, 1.0)
        w = tone.clamp(rw, 0.0, 1.0 - x)
        h = tone.clamp(rh, 0.0, 1.0 - y)
        if w > 0.0 and h > 0.0:
            clean.append(
                {
                    "x": round(x, 4),
                    "y": round(y, 4),
                    "w": round(w, 4),
                    "h": round(h, 4),
                    "score": round(score, 4),
                }
            )
    return clean


def detect_faces(linear, detector=None):
    """Run local face-box detection with safe degradation on absence or runtime error."""
    active = YuNetFaceDetector() if detector is None else detector
    if getattr(active, "available", True) is False:
        return {"boxes": [], "status": "indisponivel"}
    try:
        raw = active.detect(linear) if hasattr(active, "detect") else active(linear)
        boxes = _sanitize_boxes(raw)
    except Exception:  # noqa: BLE001 - face detection must never crash the photo workflow
        return {"boxes": [], "status": "falha"}
    return {"boxes": boxes, "status": "ok" if boxes else "sem_rosto"}


def _chroma_cast(rendered):
    lum = rendered @ tone.LUMA
    mid = (lum >= 0.02) & (lum <= 0.90)
    mask = mid if mid.any() else slice(None)
    r, g, b = (max(float(rendered[..., c][mask].mean()), 1e-4) for c in range(3))
    return math.hypot(math.log2(r / g), math.log2(b / g))


def _measure(rendered, controls, face_result):
    """Alerts of an already rendered frame, each with its measure and (when known) its place."""
    found, details = [], {}
    boxes = face_result["boxes"]
    if boxes:
        lum = rendered @ tone.LUMA
        height, width = lum.shape
        darkest = None
        edge = None
        for box in boxes:
            x0 = min(int(box["x"] * width), width - 1)
            y0 = min(int(box["y"] * height), height - 1)
            x1 = max(x0 + 1, min(math.ceil((box["x"] + box["w"]) * width), width))
            y1 = max(y0 + 1, min(math.ceil((box["y"] + box["h"]) * height), height))
            patch = lum[y0:y1, x0:x1]
            level = float(np.median(patch)) if patch.size else None
            dark = level is not None and level < FACE_DARK_LUMA
            if dark and (darkest is None or level < darkest[0]):
                darkest = (level, box)
            gap = min(box["x"], box["y"], 1.0 - (box["x"] + box["w"]), 1.0 - (box["y"] + box["h"]))
            if (
                box["x"] < FACE_BORDER_MARGIN
                or box["y"] < FACE_BORDER_MARGIN
                or (box["x"] + box["w"]) > (1.0 - FACE_BORDER_MARGIN)
                or (box["y"] + box["h"]) > (1.0 - FACE_BORDER_MARGIN)
            ) and (edge is None or gap < edge[0]):
                edge = (gap, box)
        if darkest is not None:
            found.append(ALERT_DARK_FACE)
            details[ALERT_DARK_FACE] = {"medida": darkest[0], "regiao": _region(darkest[1])}
        if edge is not None:
            found.append(ALERT_CLOSE_CROP)
            details[ALERT_CLOSE_CROP] = {"medida": max(edge[0], 0.0), "regiao": _region(edge[1])}

    share = tone.clipped(rendered)
    if share >= WHITE_CLIP_THRESHOLD:
        found.append(ALERT_CLIPPED_WHITE)
        details[ALERT_CLIPPED_WHITE] = {"medida": share, "regiao": _clipped_region(rendered)}

    is_bw = bool(controls and controls.get("bw", False))
    if not is_bw:
        cast = _chroma_cast(rendered)
        if cast >= COLOR_CAST_THRESHOLD:
            found.append(ALERT_UNCERTAIN_COLOR)
            details[ALERT_UNCERTAIN_COLOR] = {"medida": cast, "regiao": None}
    return found, details


def _region(box):
    return {key: box[key] for key in ("x", "y", "w", "h")}


def _clipped_region(rendered):
    """Normalized box around the blown area; None when it is spread over the whole frame."""
    mask = (np.asarray(rendered) >= tone.CLIP_LEVEL).any(axis=-1)
    rows, cols = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    height, width = mask.shape
    box = {
        "x": round(float(cols[0]) / width, 4),
        "y": round(float(rows[0]) / height, 4),
        "w": round(float(cols[-1] + 1 - cols[0]) / width, 4),
        "h": round(float(rows[-1] + 1 - rows[0]) / height, 4),
    }
    return None if box["w"] * box["h"] > REGION_MAX_SHARE else box


def alert_details(linear=None, *, controls=None, read_error=False, detector=None, face_result=None):
    """`evaluate_alerts` plus `detalhes`: per alert, its measure and where it is in the frame."""
    if read_error or linear is None:
        return {
            "alerts": [ALERT_READ_FAILURE],
            "faces": [],
            "detector_status": "indisponivel",
            "detalhes": {ALERT_READ_FAILURE: {"medida": None, "regiao": None}},
        }
    rendered = (
        tone.apply(linear, controls)
        if controls is not None
        else np.clip(np.asarray(linear, dtype=np.float32), 0.0, 1.0)
    )
    if face_result is None:
        face_result = detect_faces(rendered, detector=detector)
    found, details = _measure(rendered, controls, face_result)
    return {
        "alerts": found,
        "faces": face_result["boxes"],
        "detector_status": face_result["status"],
        "detalhes": details,
    }


def evaluate_alerts(
    linear=None, *, controls=None, read_error=False, detector=None, face_result=None
):
    """Classify the 5 nominal alerts on a photo frame without crashing if face detector fails."""
    full = alert_details(
        linear,
        controls=controls,
        read_error=read_error,
        detector=detector,
        face_result=face_result,
    )
    return {key: full[key] for key in ("alerts", "faces", "detector_status")}


# ------------------------------------------------ F24: what each alert means and how to fix it

REGION_MAX_SHARE = 0.8  # a "where" box bigger than this share of the frame says nothing
FACE_FIX_LUMA = 0.13  # level the darkest face is brought to (the alert limit is FACE_DARK_LUMA)
FACE_FIX_EV_STEP = 0.1
FACE_FIX_SHADOW_STEP = 0.04
FACE_FIX_MAX_EV = 1.5  # largest Exposure raise the one-click fix may propose
WHITE_FIX_STEP = 0.25
WHITE_FIX_EV_STEP = 0.1
WHITE_FIX_MAX_EV = 1.0  # largest Exposure cut the one-click fix may propose
LIGHT_KEYS = (
    "exposure_ev",
    "shadows",
    "highlights",
    "whites",
    "blacks",
    "temperature",
    "bw",
    "wb",
    *tone.OPTIONAL,
)
UNKNOWN_ALERT_TEXT = "Aviso desconhecido."
DISMISS_HINT = 'clique em "Está bom assim"'
RETRY_READ_LABEL = "Tentar ler de novo"  # the button the read-failure card offers

ALERT_TEXTS = {
    ALERT_DARK_FACE: {
        "explicacao": "O rosto ficou escuro nesta foto.",
        "o_que_fazer": f"Clareie o rosto com um clique. Se a foto é assim mesmo, {DISMISS_HINT}.",
        "botao": "Clarear o rosto",
        "feito": "Rosto clareado.",
        "parcial": "O programa clareou o rosto o quanto era seguro; o aviso continua para você decidir.",
    },
    ALERT_CLIPPED_WHITE: {
        "explicacao": "Uma parte clara da foto ficou toda branca, sem detalhe.",
        "o_que_fazer": "Recupere os claros com um clique. Se for uma luz, uma janela ou um "
        f"refletor, {DISMISS_HINT}.",
        "botao": "Recuperar os claros",
        "feito": "Claros recuperados.",
        "parcial": "O programa recuperou os claros o quanto era seguro; o aviso continua para você decidir.",
    },
    ALERT_UNCERTAIN_COLOR: {
        "explicacao": "As cores desta foto parecem puxar para um tom só.",
        "o_que_fazer": "Use a cor da foto de referência do grupo. Se a luz do lugar era "
        f"colorida mesmo, {DISMISS_HINT}.",
        "botao": "Usar a cor da referência",
        "feito": "Cor da referência aplicada.",
        "parcial": "O programa usou a cor da referência; o aviso continua para você decidir.",
    },
    ALERT_CLOSE_CROP: {
        "explicacao": "Há um rosto encostado na borda da foto.",
        "o_que_fazer": "Confira se alguém ficou cortado. Se precisar, ajuste o corte em "
        f'"Endireitar e cortar". Se está como você quer, {DISMISS_HINT}.',
        "botao": None,
        "feito": None,
    },
    ALERT_OFF_REFERENCE: {
        "explicacao": "A luz desta foto é muito diferente da foto de referência, e o ajuste "
        "automático parou no limite.",
        "o_que_fazer": "Confira a foto. Você pode copiar os ajustes da foto de referência do "
        f"grupo, ajustar à mão ou, se está boa, {DISMISS_HINT}.",
        "botao": "Copiar a referência",
        "feito": "Ajustes da referência copiados.",
    },
    ALERT_HARD_LIGHT: {
        "explicacao": "O programa não conseguiu medir bem a luz do assunto nesta foto, então clareou "
        "com cuidado.",
        "o_que_fazer": "Confira se o assunto está claro o bastante e ajuste a Exposição se "
        f"precisar. Se a foto está boa, {DISMISS_HINT}.",
        "botao": None,
        "feito": None,
    },
    ALERT_READ_FAILURE: {
        "explicacao": "O programa não conseguiu abrir este arquivo.",
        "o_que_fazer": "Esta foto não entra na gravação. Confira se o arquivo abre no "
        "computador e se a pasta das fotos está ligada; depois clique em "
        f'"{RETRY_READ_LABEL}".',
        "botao": None,
        "feito": None,
    },
}

CHANGE_LABELS = (
    ("exposure_ev", "Exposição"),
    ("shadows", "Sombras"),
    ("highlights", "Realces"),
    ("whites", "Brancos"),
    ("blacks", "Pretos"),
    ("temperature", "Temperatura"),
    ("contrast", "Contraste"),
    ("tint", "Matiz"),
    ("vibrance", "Vibração"),
)


def light_alerts(review):
    """Session alerts owed to the review reasons of an automatic proposal (F22); not measured."""
    return [ALERT_HARD_LIGHT] if any(r in tone.REVIEW_ATTENTION for r in review) else []


def carry_session_alerts(previous, measured):
    """`measured` plus the stored session alerts of `previous` that no measure can find again.

    For any path that evaluates the alerts of a photo again WITHOUT a new revision: the alert
    spoke of the edit the photo still has, so it stays.
    """
    kept = [name for name in previous if name == ALERT_HARD_LIGHT and name not in measured]
    return [*measured, *kept]


def describe(alert):
    """Title, one-sentence explanation, what to do and the fix button label (a fresh dict)."""
    if not isinstance(alert, str) or alert not in ALERT_TEXTS:
        raise ValueError(UNKNOWN_ALERT_TEXT)
    info = ALERT_TEXTS[alert]
    card = {
        "aviso": alert,
        "titulo": alert,
        "explicacao": info["explicacao"],
        "o_que_fazer": info["o_que_fazer"],
        "botao": info["botao"],
        "pode_dispensar": alert != ALERT_READ_FAILURE,
    }
    if alert == ALERT_READ_FAILURE:  # the screen offers "Tentar ler de novo" on this card
        card["tentar_de_novo"] = True
    return card


def fixed_text(alert):
    """Short sentence shown after the one-click fix was applied."""
    return ALERT_TEXTS[alert]["feito"] if alert in ALERT_TEXTS else None


def partial_text(alert):
    """Sentence for a fix that helped but left the alert on the photo."""
    return ALERT_TEXTS[alert].get("parcial") if alert in ALERT_TEXTS else None


def _shown(key, value):
    """The number the slider shows: Exposure in stops, Realces inverted, the rest times 100."""
    if key == "exposure_ev":
        text = f"{value:+.2f}".replace(".", ",")
        return "0,00" if float(value) == 0.0 else text
    scaled = round(-value * 100) if key == "highlights" else round(value * 100)
    return "0" if scaled == 0 else f"{scaled:+d}"


def describe_changes(before, after):
    """Lines {"controle", "de", "para"} for the controls that differ, as the screen shows them."""
    lines = []
    for key, label in CHANGE_LABELS:
        old, new = before.get(key, 0.0), after.get(key, 0.0)
        if _shown(key, old) != _shown(key, new):
            lines.append({"controle": label, "de": _shown(key, old), "para": _shown(key, new)})
    if bool(before.get("bw", False)) != bool(after.get("bw", False)):
        names = {True: "ligado", False: "desligado"}
        lines.append(
            {
                "controle": "Preto e Branco",
                "de": names[bool(before.get("bw", False))],
                "para": names[bool(after.get("bw", False))],
            }
        )
    if before.get("wb") != after.get("wb"):
        lines.append({"controle": "Cor", "de": "a desta foto", "para": "a da referência"})
    return lines


def changes_text(lines):
    return " ".join(f"{item['controle']} de {item['de']} para {item['para']}." for item in lines)


def _plain(controls):
    """Controls without the spatial filters: they do not change levels and cost time."""
    return {**controls, "denoise": 0.0, "sharpen": 0.0}


def _fix_dark_face(state, base):
    """Candidates that brighten the face, the strongest safe one first."""
    tried = []
    for step in range(1, round(FACE_FIX_MAX_EV / FACE_FIX_EV_STEP) + 1):
        candidate = {
            **base,
            "exposure_ev": min(base["exposure_ev"] + FACE_FIX_EV_STEP * step, tone.MANUAL_EV_LIMIT),
            "shadows": min(base["shadows"] + FACE_FIX_SHADOW_STEP * step, 1.0),
        }
        got = state.try_(candidate)
        if got is None:  # would create another alert: stop at the last safe step
            break
        measure = got.get(ALERT_DARK_FACE, {}).get("medida")
        if measure is None:  # the face left the alert limit: keep going up to the target
            measure = state.face_level(candidate)
        tried.append((candidate, measure))
        if measure >= FACE_FIX_LUMA:
            break
    return [item for item in reversed(tried) if item[1] > state.before + 1e-4]


def _fix_clipped_white(state, base):
    """Candidates that recover the whites, the one that leaves the least white first."""
    ladder = []
    for step in range(1, 5):
        value = min(max(base["highlights"], 0.0) + WHITE_FIX_STEP * step, 1.0)
        ladder.append({"highlights": value})
    for step in range(1, 5):
        value = max(min(base["whites"], 0.0) - WHITE_FIX_STEP * step, -1.0)
        ladder.append({"highlights": 1.0, "whites": value})
    for step in range(1, round(WHITE_FIX_MAX_EV / WHITE_FIX_EV_STEP) + 1):
        value = max(base["exposure_ev"] - WHITE_FIX_EV_STEP * step, -tone.MANUAL_EV_LIMIT)
        ladder.append({"highlights": 1.0, "whites": -1.0, "exposure_ev": value})
    tried = []
    for change in ladder:
        candidate = {**base, **change}
        if candidate == base:
            continue
        got = state.try_(candidate)
        if got is None:
            break
        measure = got.get(ALERT_CLIPPED_WHITE, {}).get("medida")
        if measure is None:  # the alert is gone: the gentlest change that clears it
            tried.append((candidate, tone.clipped(state.render(candidate))))
            break
        tried.append((candidate, measure))
    tried.sort(key=lambda item: item[1])
    return [item for item in tried if item[1] < state.before - 1e-4]


class _FixState:
    """One photo while candidate controls are tried: faces are found once, alerts never grow.

    The search runs on a cheap render (no spatial filters, faces found once). What is offered
    is then confirmed on the FINAL controls, with noise reduction, sharpening and a fresh face
    detection: exactly what the session evaluates when it saves the photo.
    """

    def __init__(self, linear, base, face_result, alert, detector=None, finalize=None):
        self.linear = linear
        self.face_result = face_result
        self.alert = alert
        self.detector = detector
        self.finalize = finalize
        self.saved = self._as_saved(base)
        current = alert_details(linear, controls=_plain(base), face_result=face_result)
        self.allowed = set(current["alerts"])
        self.present = alert in self.allowed
        self.before = current["detalhes"].get(alert, {}).get("medida")
        self.region = current["detalhes"].get(alert, {}).get("regiao")

    def render(self, controls):
        return tone.apply(self.linear, _plain(controls))

    def try_(self, controls):
        """Details of the candidate, or None when it would raise an alert the photo lacks."""
        got = alert_details(self.linear, controls=_plain(controls), face_result=self.face_result)
        return None if set(got["alerts"]) - self.allowed else got["detalhes"]

    def _as_saved(self, controls):
        return alert_details(
            self.linear,
            controls=tone.without_detail(controls),  # DETALHE: real only at full size
            detector=self.detector,
            face_result=None if self.detector is not None else self.face_result,
        )

    def confirm(self, candidate, better):
        """(final controls, alert cleared) when the candidate is safe as saved, else None."""
        final = tone.normalize_controls(self.finalize(candidate) if self.finalize else candidate)
        got = self._as_saved(final)
        if set(got["alerts"]) - set(self.saved["alerts"]):
            return None
        cleared = self.alert not in got["alerts"]
        before = self.saved["detalhes"].get(self.alert, {}).get("medida")
        after = got["detalhes"].get(self.alert, {}).get("medida")
        if not cleared and None not in (before, after) and not better(after, before):
            return None  # as saved it would not even help
        return final, cleared

    def face_level(self, controls):
        lum = self.render(controls) @ tone.LUMA
        height, width = lum.shape
        box = self.region
        x0, y0 = min(int(box["x"] * width), width - 1), min(int(box["y"] * height), height - 1)
        x1 = max(x0 + 1, min(math.ceil((box["x"] + box["w"]) * width), width))
        y1 = max(y0 + 1, min(math.ceil((box["y"] + box["h"]) * height), height))
        return float(np.median(lum[y0:y1, x0:x1]))


def suggest_fix(
    alert,
    linear,
    controls,
    *,
    detector=None,
    face_result=None,
    reference_controls=None,
    finalize=None,
):
    """Safe one-click fix computed from the measure that raised the alert, or None.

    Returns {"controls": full resulting controls, "antes", "depois", "resolve"}. A fix never
    creates an alert the photo does not already have and always improves the measure;
    `resolve` is False when it helps without clearing the alert. "Corte próximo" and
    "Falha de leitura" have no automatic fix.

    `finalize` maps a candidate to the controls the caller will really save (the session
    recomputes noise reduction and sharpening from the new exposure). The offered controls
    are those final ones, and they were checked the way the save checks them: with the
    spatial filters and, when a `detector` is given, with faces found again on the result.
    """
    if not isinstance(alert, str) or alert not in ALERT_TEXTS:
        raise ValueError(UNKNOWN_ALERT_TEXT)
    if alert in (ALERT_CLOSE_CROP, ALERT_READ_FAILURE) or linear is None:
        return None
    base = tone.normalize_controls(controls)
    linear = np.asarray(linear, dtype=np.float32)
    if face_result is None:
        face_result = detect_faces(tone.apply(linear, _plain(base)), detector=detector)
    state = _FixState(linear, base, face_result, alert, detector, finalize)

    if alert == ALERT_OFF_REFERENCE:  # set by the session, not measured: copy the reference
        if reference_controls is None:
            return None
        reference = tone.normalize_controls(reference_controls)
        candidate = {**base, **{key: reference.get(key, 0.0) for key in LIGHT_KEYS}}
        if candidate == base or state.try_(candidate) is None:
            return None
        checked = state.confirm(candidate, lambda after, before: True)
        if checked is None:
            return None
        return {"controls": checked[0], "antes": None, "depois": None, "resolve": True}

    if not state.present:
        return None
    if alert == ALERT_UNCERTAIN_COLOR:
        if reference_controls is None:
            return None
        reference = tone.normalize_controls(reference_controls)
        candidate = {**base, "temperature": reference["temperature"], "wb": reference["wb"]}
        got = None if candidate == base else state.try_(candidate)
        if got is None:
            return None
        after = got.get(alert, {}).get("medida")
        if after is None:
            after = _chroma_cast(state.render(candidate))
        options = [(candidate, after)] if after < state.before - 1e-4 else []
    elif alert == ALERT_DARK_FACE:
        options = _fix_dark_face(state, base)
    else:
        options = _fix_clipped_white(state, base)
    brighter = alert == ALERT_DARK_FACE
    for candidate, measure in options:  # best first; step back until it is safe as saved
        checked = state.confirm(
            candidate, lambda after, before: after > before if brighter else after < before
        )
        if checked is not None:
            return {
                "controls": checked[0],
                "antes": state.before,
                "depois": measure,
                "resolve": checked[1],
            }
    return None


def select_random_sample(member_ids, alerted_ids, ratio=0.10, minimum=5, seed=42):
    """Deterministic 10% (min 5) random sample of released (non-alerted) group photos."""
    if not 0.0 <= ratio <= 1.0 or minimum < 0:
        raise ValueError("Parâmetros de amostragem inválidos")
    blocked = set(alerted_ids)
    released = [member_id for member_id in member_ids if member_id not in blocked]
    if not released:
        return []
    target = min(len(released), max(int(minimum), math.ceil(len(released) * ratio)))
    rng = random.Random(seed)
    chosen = set(rng.sample(released, target))
    return [member_id for member_id in released if member_id in chosen]
