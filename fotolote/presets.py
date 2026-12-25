"""Ready-made editing models (presets): pure validation, resolution and import/export; no I/O."""

import json
import math
import re

from . import tone

OPS = ("manter", "definir", "somar", "adaptar")
SCHEMA = "fotolote-modelo"
VERSION = 1
MAX_DOCUMENT_BYTES = 16 * 1024
MAX_NAME = 60
MAX_SCENE = 60
MAX_CAMERA = 40

CONTROLS = (
    "exposure_ev",
    "shadows",
    "highlights",
    "whites",
    "blacks",
    "temperature",
    "contrast",
    "tint",
    "vibrance",
    "bw",
    "denoise",
    "sharpen",
    "detail_sharpen",
    "detail_luma",
    "detail_color",
)
LABELS = {
    "exposure_ev": "Exposição",
    "shadows": "Sombras",
    "highlights": "Realces",
    "whites": "Brancos",
    "blacks": "Pretos",
    "temperature": "Temperatura",
    "contrast": "Contraste",
    "tint": "Matiz",
    "vibrance": "Vibração",
    "bw": "Preto e Branco",
    "denoise": "Redução de ruído",
    "sharpen": "Nitidez",
    "detail_sharpen": "Nitidez detalhada",
    "detail_luma": "Granulado",
    "detail_color": "Pontos de cor",
}
# DETALHE: model control -> family of the recipe's `detail` block (manter, definir, adaptar)
DETAIL = {f"detail_{family}": family for family in tone.DETAIL_DEFAULTS}
DETAIL_VERSION = 2  # of a model file that mentions any of them; the others stay VERSION
COLOR_VERSION = 3  # F56: of a model file that mentions Contraste, Matiz or Vibração
# Allowed value range of "definir" per control, the same ones tone.normalize_controls clamps to.
SET_RANGE = {
    "exposure_ev": (-tone.MANUAL_EV_LIMIT, tone.MANUAL_EV_LIMIT),
    "shadows": (-1.0, 1.0),
    "highlights": (-1.0, 1.0),
    "whites": (-1.0, 1.0),
    "blacks": (-1.0, 1.0),
    "temperature": (-1.0, 1.0),
    **dict.fromkeys(tone.OPTIONAL, (-1.0, 1.0)),
    "denoise": (0.0, tone.DENOISE_MAX),
    "sharpen": (0.0, 1.0),
}
# "somar" is a delta, so it may go either way up to the full span of the control.
ADD_RANGE = {
    **SET_RANGE,
    "denoise": (-tone.DENOISE_MAX, tone.DENOISE_MAX),
    "sharpen": (-1.0, 1.0),
}
ADAPTIVE = ("denoise", "sharpen")
# half a step of the screen's control: a smaller difference is only its rounding
HALF_STEP = {"exposure_ev": 0.025}  # the others: 0.005
MODEL_KEYS = {"id", "nome", "cena", "favorito", "de_fabrica", "revisao", "controles", "sugestao"}
IMPORT_KEYS = {"nome", "cena", "controles", "sugestao"}
SUGGESTION_KEYS = {"camera", "iso_min", "iso_max"}
UNREADABLE = "Este arquivo de modelo não pôde ser lido. Confira se é um modelo salvo pelo Fotolote."
OTHER_VERSION = "Este modelo foi salvo por outra versão do programa."


class PresetError(ValueError):
    """A model or model file was refused; the text is plain Portuguese for the screen."""


class PresetNotFound(PresetError):
    """No model with that id."""


def _number(value, low, high, label):
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise PresetError(f"O valor de {label} está fora do permitido.")
    return float(value)


def _text(value, limit, label, *, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise PresetError(f"{label} precisa ser um texto.")
    text = value.strip()
    if required and not text:
        raise PresetError(f"{label} não pode ficar vazio.")
    if len(text) > limit:
        raise PresetError(f"{label} pode ter no máximo {limit} caracteres.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise PresetError(f"{label} contém caracteres que não são aceitos.")
    return text


def _iso(value, label):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PresetError(f"{label} precisa ser um número inteiro maior que zero.")
    return value


def _control(name, spec):
    label = LABELS[name]
    if type(spec) is not dict or set(spec) - {"op", "valor"}:
        raise PresetError(f"O ajuste de {label} está incompleto.")
    op = spec.get("op")
    if op not in OPS:
        raise PresetError(f"A operação escolhida para {label} não existe.")
    if op == "manter":
        return {"op": "manter"}
    if name in DETAIL:
        return _detail_control(name, op, spec.get("valor"))
    if name == "bw":
        if op not in ("definir",) or type(spec.get("valor")) is not bool:
            raise PresetError("Preto e Branco só pode ser mantido, ligado ou desligado.")
        return {"op": "definir", "valor": spec["valor"]}
    if op == "adaptar" and name in ADAPTIVE:
        value = spec.get("valor", 0.0)
        return {"op": "adaptar", "valor": _number(value, *SET_RANGE[name], label)}
    if "valor" not in spec:
        raise PresetError(f"Falta o valor de {label}.")
    low, high = ADD_RANGE[name] if op == "somar" else SET_RANGE[name]
    return {
        "op": "somar" if op == "somar" else "definir",
        "valor": _number(spec["valor"], low, high, label),
    }


# DETALHE-BEGIN
def _detail_control(name, op, value):
    """ "definir" carries the whole family; "adaptar" gives it back to the automatic."""
    label = LABELS[name]
    if op == "adaptar":
        return {"op": "adaptar"}
    if op != "definir" or type(value) is not dict:
        raise PresetError(f"O ajuste de {label} está incompleto.")
    for key, number in value.items():
        if key not in tone.DETAIL_DEFAULTS[DETAIL[name]]:
            raise PresetError(f"O ajuste de {label} tem campos que o programa não conhece.")
        _number(number, *tone.DETAIL_LIMITS[key], label)
    return {"op": "definir", "valor": tone.normalize_detail_family(DETAIL[name], value)}


def _resolve_detail(base, spec, strength):
    """Base block with the model's families: between two manual values the intensity
    interpolates; from automatic (or back to it) the change happens from half way."""
    block = dict(base.get("detail") or {})
    for name, family in DETAIL.items():
        item = spec.get(name)
        if item is None or item["op"] == "manter":
            continue
        if item["op"] == "definir" and family in block:
            block[family] = {
                key: value + (item["valor"][key] - value) * strength
                for key, value in block[family].items()
            }
        elif strength >= 0.5:
            if item["op"] == "definir":
                block[family] = dict(item["valor"])
            else:
                block.pop(family, None)
    block.pop("v", None)
    return block or None


# DETALHE-END


def _suggestion(raw):
    if raw is None:
        return None
    if type(raw) is not dict or set(raw) - SUGGESTION_KEYS:
        raise PresetError("A sugestão por câmera ou ISO está incompleta.")
    camera = _text(raw.get("camera"), MAX_CAMERA, "A câmera da sugestão")
    iso_min = _iso(raw.get("iso_min"), "O ISO mínimo")
    iso_max = _iso(raw.get("iso_max"), "O ISO máximo")
    if iso_min is not None and iso_max is not None and iso_min > iso_max:
        raise PresetError("O ISO mínimo não pode ser maior que o máximo.")
    if not camera and iso_min is None and iso_max is None:
        return None
    return {"camera": camera or None, "iso_min": iso_min, "iso_max": iso_max}


def validate(model):
    """Return a normalized copy of the model or raise PresetError; the input is not mutated."""
    if type(model) is not dict:
        raise PresetError("O modelo é inválido.")
    if set(model) - MODEL_KEYS:
        raise PresetError("O modelo tem campos que o programa não conhece.")
    controls = model.get("controles", {})
    if type(controls) is not dict:
        raise PresetError("Os ajustes do modelo são inválidos.")
    unknown = set(controls) - set(CONTROLS)
    if unknown:
        raise PresetError("O modelo tem ajustes que o programa não conhece.")
    out = {
        "nome": _text(model.get("nome"), MAX_NAME, "O nome", required=True),
        "cena": _text(model.get("cena"), MAX_SCENE, "A cena"),
        "favorito": model.get("favorito", False),
        "de_fabrica": model.get("de_fabrica", False),
        "revisao": model.get("revisao", 1),
        "controles": {
            name: _control(name, controls[name]) for name in CONTROLS if name in controls
        },
        "sugestao": _suggestion(model.get("sugestao")),
    }
    if type(out["favorito"]) is not bool or type(out["de_fabrica"]) is not bool:
        raise PresetError("O modelo é inválido.")
    if type(out["revisao"]) is not int or out["revisao"] < 1:
        raise PresetError("O modelo é inválido.")
    if "id" in model:
        ident = model["id"]
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,40}", ident):
            raise PresetError("O modelo é inválido.")
        out["id"] = ident
    return out


def check_intensity(intensity):
    if (
        isinstance(intensity, bool)
        or not isinstance(intensity, int | float)
        or not math.isfinite(intensity)
        or not 0.0 <= intensity <= 1.0
    ):
        raise PresetError("A intensidade precisa estar entre 0 e 1.")
    return float(intensity)


def resolve(base_controls, model, intensity, iso):
    """Controls of one photo after the model; always computed from the given base."""
    strength = check_intensity(intensity)
    base = {**dict.fromkeys(tone.OPTIONAL, 0.0), **tone.normalize_controls(base_controls)}
    spec = model.get("controles", {})
    out = dict(base)
    # Exposure first: the adaptive noise controls depend on the final gain.
    for name in CONTROLS:
        item = spec.get(name)
        if item is None or item["op"] == "manter" or name in ADAPTIVE or name in DETAIL:
            continue
        if name == "bw":
            if strength >= 0.5:
                out["bw"] = bool(item["valor"])
        elif item["op"] == "somar":
            out[name] = base[name] + item["valor"] * strength
        else:
            out[name] = base[name] + (item["valor"] - base[name]) * strength
    for name in ADAPTIVE:
        item = spec.get(name)
        if item is None or item["op"] == "manter":
            continue
        if item["op"] == "somar":
            out[name] = base[name] + item["valor"] * strength
        else:
            if item["op"] == "adaptar":
                ev = tone.normalize_controls(out)["exposure_ev"]
                target = tone.noise(iso, ev)[ADAPTIVE.index(name)]
            else:
                target = item["valor"]
            out[name] = base[name] + (target - base[name]) * strength
    out["detail"] = _resolve_detail(base, spec, strength)
    return tone.normalize_controls(out)


def from_controls(nome, cena, controles):
    """Build a model from the control values currently shown on screen."""
    if type(controles) is not dict:
        raise PresetError("Os ajustes do modelo são inválidos.")
    present = {k: v for k, v in controles.items() if k in CONTROLS or k == "detail"}
    try:
        values = tone.normalize_controls(present)
    except ValueError:
        raise PresetError("Algum ajuste atual tem um valor inválido.") from None
    spec = {}
    manual = values.get("detail") or {}
    for name in CONTROLS:
        if name in DETAIL:
            if DETAIL[name] in manual:
                spec[name] = {"op": "definir", "valor": manual[DETAIL[name]]}
        elif name == "bw":
            if values["bw"]:
                spec["bw"] = {"op": "definir", "valor": True}
        elif name in present and name in values:  # F56: a neutral optional one is absent
            spec[name] = {"op": "definir", "valor": values[name]}
        elif name in ADAPTIVE:
            spec[name] = {"op": "adaptar", "valor": 0.0}
    return validate({"nome": nome, "cena": cena, "controles": spec})


def from_changes(nome, cena, automatic, current, iso=None):
    """F76: a model with only what differs from the photo's automatic edit. Exposure is kept as
    the difference, so that it adds to the automatic of each photo; crop and turn never.
    Noise and sharpening the program redid from `iso` and the exposure are not hers: with an
    exposure difference they stay adapting to each photo."""
    if type(current) is not dict:
        raise PresetError("Os ajustes do modelo são inválidos.")
    present = {k: v for k, v in current.items() if k in CONTROLS or k == "detail"}
    try:
        values = tone.normalize_controls(present)
    except ValueError:
        raise PresetError("Algum ajuste atual tem um valor inválido.") from None
    before = tone.normalize_controls(automatic)

    def same(name, one, other):
        return abs(one - other) <= HALF_STEP.get(name, 0.005) + 1e-9

    redone = {}
    if iso is not None and iso > 0:
        ev = values["exposure_ev"] if "exposure_ev" in present else before["exposure_ev"]
        redone = dict(zip(ADAPTIVE, tone.noise(iso, ev), strict=True))
    spec = {}
    for name in CONTROLS:
        if name in DETAIL:
            family = DETAIL[name]
            manual = (values.get("detail") or {}).get(family)
            if manual is not None and manual != (before.get("detail") or {}).get(family):
                spec[name] = {"op": "definir", "valor": manual}
        elif name not in present:
            continue
        elif name == "bw":
            if values["bw"] and not before["bw"]:
                spec[name] = {"op": "definir", "valor": True}
        elif not same(name, values.get(name, 0.0), before.get(name, 0.0)):
            if name in redone and same(name, values[name], redone[name]):
                continue
            if name == "exposure_ev":
                delta = round(values[name] - before[name], 4)
                low, high = ADD_RANGE[name]
                spec[name] = {"op": "somar", "valor": min(high, max(low, delta))}
            else:
                spec[name] = {"op": "definir", "valor": values.get(name, 0.0)}
    if not spec:
        raise PresetError("Você ainda não mudou nada nesta foto. Ajuste algo antes de salvar.")
    if "exposure_ev" in spec:
        for name in ADAPTIVE:
            spec.setdefault(name, {"op": "adaptar", "valor": 0.0})
    return validate({"nome": nome, "cena": cena, "controles": spec})


def _fmt(value, signed=False):
    text = f"{value + 0.0:+.2f}" if signed else f"{value + 0.0:.2f}"
    return text.replace(".", ",")


def describe(model, intensity):
    """Plain-Portuguese lines for the controls that would change."""
    strength = check_intensity(intensity)
    lines = []
    if strength == 0.0:
        return lines
    for name in CONTROLS:
        item = model.get("controles", {}).get(name)
        if item is None or item["op"] == "manter":
            continue
        if name == "bw":
            if strength >= 0.5:
                lines.append(
                    {"controle": LABELS[name], "texto": "liga" if item["valor"] else "desliga"}
                )
            continue
        if name in DETAIL:
            if item["op"] == "definir" and strength >= 0.5:
                text = "passa a valer o ajuste manual do modelo"
            elif item["op"] == "definir":
                text = "aproxima quem já tem ajuste manual do ajuste do modelo"
            elif strength >= 0.5:
                text = "volta ao automático"
            else:
                continue
        elif item["op"] == "somar":
            text = f"soma {_fmt(item['valor'] * strength, signed=True)}"
        elif item["op"] == "adaptar" and name in ADAPTIVE:
            text = "ajusta pelo ISO de cada foto"
        elif strength < 1.0:
            text = f"leva {round(strength * 100)}% do caminho até {_fmt(item['valor'])}"
        else:
            text = f"leva para {_fmt(item['valor'])}"
        lines.append({"controle": LABELS[name], "texto": text})
    return lines


def _median(values):
    ordered = sorted(values)
    n = len(ordered)
    return (ordered[(n - 1) // 2] + ordered[n // 2]) / 2


def suggest(models, camera_label, isos):
    """Id of the model whose camera/ISO rules best match a group; None when none match."""
    known = [i for i in isos if isinstance(i, int | float) and i > 0]
    iso = _median(known) if known else None
    label = (camera_label or "").casefold()
    best, best_key = None, None
    for order, item in enumerate(models):
        rule = item.get("sugestao")
        if not rule:
            continue
        score = 0
        if rule.get("camera"):
            if rule["camera"].casefold() not in label:
                continue
            score += 1
        if rule.get("iso_min") is not None or rule.get("iso_max") is not None:
            if iso is None:
                continue
            if rule.get("iso_min") is not None and iso < rule["iso_min"]:
                continue
            if rule.get("iso_max") is not None and iso > rule["iso_max"]:
                continue
            score += 1
        if score == 0:
            continue
        key = (score, bool(item.get("favorito")), -order)
        if best_key is None or key > best_key:
            best, best_key = item["id"], key
    return best


def export_document(model):
    """The shareable document: never carries id, favorite flag or factory marker."""
    clean = validate(model)
    return {
        "esquema": SCHEMA,
        "versao": _document_version(clean["controles"]),
        "modelo": {key: clean[key] for key in ("nome", "cena", "controles", "sugestao")},
    }


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from _strings(key)
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _document_version(controls):
    if set(controls) & set(tone.OPTIONAL):
        return COLOR_VERSION
    return DETAIL_VERSION if set(controls) & set(DETAIL) else VERSION


def import_document(doc):
    """Validate a model file coming from outside; returns a model without id or flags."""
    try:
        if type(doc) is not dict or set(doc) != {"esquema", "versao", "modelo"}:
            raise PresetError(UNREADABLE)
        if len(json.dumps(doc, ensure_ascii=False).encode("utf-8")) > MAX_DOCUMENT_BYTES:
            raise PresetError(UNREADABLE)
        if doc["esquema"] != SCHEMA:
            raise PresetError(UNREADABLE)
        version = doc["versao"]
        if type(version) is not int:
            raise PresetError(UNREADABLE)
        if version not in (VERSION, DETAIL_VERSION, COLOR_VERSION):
            raise PresetError(OTHER_VERSION)
        raw = doc["modelo"]
        if type(raw) is not dict or set(raw) - IMPORT_KEYS:
            raise PresetError(UNREADABLE)
        controls = raw.get("controles")
        if version == VERSION and type(controls) is dict and set(controls) & set(DETAIL):
            raise PresetError(UNREADABLE)
        older = version < COLOR_VERSION and type(controls) is dict
        if older and set(controls) & set(tone.OPTIONAL):
            raise PresetError(UNREADABLE)
        for text in _strings(raw):
            if "/" in text or "\\" in text or "://" in text:
                raise PresetError(UNREADABLE)
        return validate(raw)
    except PresetError as exc:
        if str(exc) in (UNREADABLE, OTHER_VERSION):
            raise
        raise PresetError(UNREADABLE) from None
    except (TypeError, ValueError):
        raise PresetError(UNREADABLE) from None


def _factory(ident, nome, cena, controles, sugestao, revisao=1):
    model = validate(
        {
            "id": ident,
            "nome": nome,
            "cena": cena,
            "controles": controles,
            "sugestao": sugestao,
            "de_fabrica": True,
            "revisao": revisao,
        }
    )
    return model


# Factory models. The numbers are moderate STARTING VALUES to be calibrated with real photos
# and with the photographer; they are not validated looks.
BUILTIN = (
    _factory(
        "palco",
        "Palco",
        "Palco",
        {
            "exposure_ev": {"op": "somar", "valor": 0.3},
            "shadows": {"op": "definir", "valor": 0.25},
            "denoise": {"op": "adaptar", "valor": 0.0},
        },
        {"camera": None, "iso_min": 1600, "iso_max": None},
        revisao=2,  # F76: stopped touching the highlights
    ),
    _factory(
        "quadra",
        "Esporte em quadra",
        "Esporte em quadra",
        {
            "exposure_ev": {"op": "somar", "valor": 0.2},
            "shadows": {"op": "definir", "valor": 0.15},
            "sharpen": {"op": "adaptar", "valor": 0.0},
        },
        {"camera": None, "iso_min": 800, "iso_max": 6400},
    ),
    _factory(
        "contraluz",
        "Festa em contraluz",
        "Festa em contraluz",
        {
            "exposure_ev": {"op": "somar", "valor": 0.4},
            "shadows": {"op": "definir", "valor": 0.5},
        },
        None,
        revisao=2,
    ),
)
