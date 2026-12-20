import copy
import json

import pytest

from fotolote import presets, tone


def model(controles=None, **extra):
    return presets.validate(
        {"nome": "Meu modelo", "cena": "Teste", "controles": controles or {}, **extra}
    )


def base_controls(**over):
    return {**tone.neutral(), "exposure_ev": 0.5, "shadows": 0.1, **over}


def test_builtin_models_are_valid_and_complete():
    assert [m["id"] for m in presets.BUILTIN] == ["palco", "quadra", "contraluz"]
    assert [m["nome"] for m in presets.BUILTIN] == [
        "Palco",
        "Esporte em quadra",
        "Festa em contraluz",
    ]
    for m in presets.BUILTIN:
        assert m["de_fabrica"] is True
        assert presets.validate(m)["nome"] == m["nome"]
    assert presets.BUILTIN[2]["sugestao"] is None


def test_somar_scales_with_intensity_and_clamps_through_normalize():
    m = model({"exposure_ev": {"op": "somar", "valor": 0.3}})
    assert presets.resolve(base_controls(), m, 1.0, None)["exposure_ev"] == 0.8
    assert presets.resolve(base_controls(), m, 0.5, None)["exposure_ev"] == 0.65
    big = model({"exposure_ev": {"op": "somar", "valor": 3.0}})
    assert presets.resolve(base_controls(exposure_ev=2.5), big, 1.0, None)["exposure_ev"] == 3.0


def test_definir_interpolates_from_base_to_value():
    m = model({"shadows": {"op": "definir", "valor": 0.5}})
    assert presets.resolve(base_controls(), m, 1.0, None)["shadows"] == 0.5
    assert presets.resolve(base_controls(), m, 0.5, None)["shadows"] == 0.3


def test_manter_and_absent_controls_do_not_change_anything():
    m = model({"shadows": {"op": "manter"}})
    base = base_controls(highlights=0.2)
    assert presets.resolve(base, m, 1.0, 800) == tone.normalize_controls(base)


def test_intensity_zero_returns_normalized_base_and_keeps_wb():
    wb = {"mode": "manual", "gains": [1.2, 1.0, 0.8]}
    base = base_controls(wb=wb)
    m = model(
        {
            "exposure_ev": {"op": "somar", "valor": 1.0},
            "shadows": {"op": "definir", "valor": 0.9},
            "bw": {"op": "definir", "valor": True},
            "denoise": {"op": "adaptar", "valor": 0.0},
        }
    )
    out = presets.resolve(base, m, 0.0, 3200)
    assert out == tone.normalize_controls(base)
    assert presets.resolve(base, m, 1.0, 3200)["wb"] == wb


def test_adaptar_uses_iso_and_final_exposure_and_falls_back_without_iso():
    m = model(
        {
            "exposure_ev": {"op": "somar", "valor": 0.5},
            "denoise": {"op": "adaptar", "valor": 0.0},
            "sharpen": {"op": "adaptar", "valor": 0.0},
        }
    )
    out = presets.resolve(base_controls(), m, 1.0, 3200)
    expected = tone.noise(3200, 1.0)
    assert (out["denoise"], out["sharpen"]) == expected
    none = presets.resolve(base_controls(), m, 1.0, None)
    assert (none["denoise"], none["sharpen"]) == tone.noise(None, 1.0)
    half = presets.resolve(base_controls(denoise=0.0, sharpen=0.0), m, 0.5, 3200)
    assert half["denoise"] == round(tone.noise(3200, 0.75)[0] / 2, 4)


def test_adaptar_on_other_controls_behaves_like_definir():
    m = model({"shadows": {"op": "adaptar", "valor": 0.4}})
    assert presets.resolve(base_controls(), m, 1.0, 100)["shadows"] == 0.4


def test_bw_changes_only_from_half_intensity():
    on = model({"bw": {"op": "definir", "valor": True}})
    assert presets.resolve(base_controls(), on, 0.4, None)["bw"] is False
    assert presets.resolve(base_controls(), on, 0.5, None)["bw"] is True
    off = model({"bw": {"op": "definir", "valor": False}})
    assert presets.resolve(base_controls(bw=True), off, 1.0, None)["bw"] is False


def test_resolve_is_repeatable_and_does_not_mutate():
    base = base_controls()
    m = model({"exposure_ev": {"op": "somar", "valor": 0.3}, "denoise": {"op": "adaptar"}})
    base_copy, model_copy = copy.deepcopy(base), copy.deepcopy(m)
    first = presets.resolve(base, m, 0.7, 1600)
    second = presets.resolve(base, m, 0.7, 1600)
    assert first == second
    assert base == base_copy and m == model_copy


@pytest.mark.parametrize("bad", [-0.1, 1.1, float("nan"), True, "1", None])
def test_resolve_rejects_intensity_outside_range(bad):
    with pytest.raises(ValueError):
        presets.resolve(base_controls(), model(), bad, None)


@pytest.mark.parametrize(
    "payload",
    [
        {"nome": "", "cena": "", "controles": {}},
        {"nome": "x" * 61, "cena": "", "controles": {}},
        {"nome": "a", "cena": "c" * 61, "controles": {}},
        {"nome": "a", "cena": "", "controles": {"wb": {"op": "definir", "valor": 1}}},
        {"nome": "a", "cena": "", "controles": {"shadows": {"op": "dobrar", "valor": 1}}},
        {"nome": "a", "cena": "", "controles": {"bw": {"op": "somar", "valor": 1}}},
        {"nome": "a", "cena": "", "controles": {"shadows": {"op": "definir", "valor": 1.5}}},
        {"nome": "a", "cena": "", "controles": {"exposure_ev": {"op": "somar", "valor": 3.5}}},
        {"nome": "a", "cena": "", "controles": {"exposure_ev": {"op": "definir", "valor": 3.5}}},
        {
            "nome": "a",
            "cena": "",
            "controles": {"shadows": {"op": "definir", "valor": float("inf")}},
        },
        {"nome": "a", "cena": "", "controles": {"shadows": {"op": "definir", "valor": True}}},
        {"nome": "a", "cena": "", "controles": {"shadows": {"op": "definir"}}},
        {"nome": "a", "cena": "", "controles": {"shadows": {"op": "definir", "valor": 0, "x": 1}}},
        {"nome": "a", "cena": "", "controles": {"bw": {"op": "definir", "valor": 1}}},
        {"nome": "a", "cena": "", "controles": {"denoise": {"op": "definir", "valor": 0.9}}},
        {"nome": "a", "cena": "", "controles": {}, "extra": 1},
        {
            "nome": "a",
            "cena": "",
            "controles": [],
        },
        {"nome": "a\nb", "cena": "", "controles": {}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": {"camera": "c" * 41}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": {"iso_min": 0}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": {"iso_min": 800.5}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": {"iso_min": 3200, "iso_max": 800}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": {"cam": "x"}},
        {"nome": "a", "cena": "", "controles": {}, "sugestao": "D750"},
        {"nome": "a", "cena": "", "controles": {}, "favorito": "sim"},
    ],
)
def test_validate_refuses_bad_models_with_plain_text(payload):
    with pytest.raises(presets.PresetError) as err:
        presets.validate(payload)
    assert "Traceback" not in str(err.value) and "/" not in str(err.value)


def test_validate_refuses_non_dict_and_accepts_exposure_somar_range():
    with pytest.raises(presets.PresetError):
        presets.validate("modelo")
    ok = model({"exposure_ev": {"op": "somar", "valor": -3}})
    assert ok["controles"]["exposure_ev"] == {"op": "somar", "valor": -3.0}
    assert ok["favorito"] is False and ok["de_fabrica"] is False and ok["revisao"] == 1


def test_from_controls_builds_definir_and_adapts_missing_noise():
    m = presets.from_controls(
        "Meu palco", "Palco", {"exposure_ev": 0.4, "shadows": 0.2, "bw": True, "wb": {"mode": "x"}}
    )
    assert m["controles"]["exposure_ev"] == {"op": "definir", "valor": 0.4}
    assert m["controles"]["shadows"] == {"op": "definir", "valor": 0.2}
    assert m["controles"]["bw"] == {"op": "definir", "valor": True}
    assert m["controles"]["denoise"]["op"] == "adaptar"
    assert m["controles"]["sharpen"]["op"] == "adaptar"
    assert "highlights" not in m["controles"] and "wb" not in m["controles"]
    kept = presets.from_controls("n", "", {"denoise": 0.2, "sharpen": 0.1})
    assert kept["controles"]["denoise"] == {"op": "definir", "valor": 0.2}
    assert presets.from_controls("n", "", {"bw": False})["controles"].get("bw") is None
    with pytest.raises(presets.PresetError):
        presets.from_controls("", "", {})
    with pytest.raises(presets.PresetError):
        presets.from_controls("n", "", {"exposure_ev": "alto"})


def test_describe_lists_only_changing_controls_in_simple_portuguese():
    m = model(
        {
            "exposure_ev": {"op": "somar", "valor": 0.3},
            "shadows": {"op": "definir", "valor": 0.25},
            "highlights": {"op": "manter"},
            "bw": {"op": "definir", "valor": True},
            "denoise": {"op": "adaptar"},
        }
    )
    got = presets.describe(m, 1.0)
    assert {"controle": "Exposição", "texto": "soma +0,30"} in got
    assert {"controle": "Sombras", "texto": "leva para 0,25"} in got
    assert {"controle": "Preto e Branco", "texto": "liga"} in got
    assert {"controle": "Redução de ruído", "texto": "ajusta pelo ISO de cada foto"} in got
    assert all(g["controle"] != "Realces" for g in got)
    assert presets.describe(m, 0.0) == []
    half = presets.describe(m, 0.4)
    assert {"controle": "Exposição", "texto": "soma +0,12"} in half
    assert all(g["controle"] != "Preto e Branco" for g in half)
    off = model({"bw": {"op": "definir", "valor": False}})
    assert presets.describe(off, 1.0) == [{"controle": "Preto e Branco", "texto": "desliga"}]


def sug(nome, camera=None, iso_min=None, iso_max=None, favorito=False, ident=None):
    return {
        "id": ident or nome,
        "favorito": favorito,
        "sugestao": {"camera": camera, "iso_min": iso_min, "iso_max": iso_max},
    }


def test_suggest_matches_camera_and_median_iso():
    models = [
        sug("d7000", camera="D7000", iso_min=1600),
        sug("d750", camera="D750", iso_min=400, iso_max=3200),
        {"id": "sem", "favorito": False, "sugestao": None},
    ]
    assert presets.suggest(models, "NIKON D7000", [3200, 6400, 3200]) == "d7000"
    assert presets.suggest(models, "nikon d7000", [100, 200]) is None
    assert presets.suggest(models, "NIKON D750", [800]) == "d750"
    assert presets.suggest(models, "NIKON D750", [6400]) is None
    assert presets.suggest(models, "NIKON D750", []) is None


def test_suggest_prefers_more_rules_then_favorite_then_order():
    models = [
        sug("iso", iso_min=1000),
        sug("cam_iso", camera="D750", iso_min=1000),
        sug("cam", camera="D750"),
    ]
    assert presets.suggest(models, "NIKON D750", [2000]) == "cam_iso"
    assert presets.suggest(models, "NIKON D750", []) == "cam"
    tie = [sug("a", iso_min=1000), sug("b", iso_min=1000, favorito=True)]
    assert presets.suggest(tie, "X", [2000]) == "b"
    tie2 = [sug("a", iso_min=1000), sug("b", iso_min=1000)]
    assert presets.suggest(tie2, "X", [2000]) == "a"
    assert presets.suggest([sug("so_iso", iso_min=1000)], "X", [None, 0]) is None


def test_builtin_suggestions_follow_iso():
    assert presets.suggest(presets.BUILTIN, "NIKON D750", [6400]) == "palco"
    assert presets.suggest(presets.BUILTIN, "NIKON D750", [900]) == "quadra"
    assert presets.suggest(presets.BUILTIN, "NIKON D750", [100]) is None


def test_export_import_round_trip_and_never_accepts_outside_identity():
    original = model({"shadows": {"op": "definir", "valor": 0.3}}, sugestao={"camera": "D750"})
    doc = presets.export_document({**original, "id": "m_1", "favorito": True})
    assert doc["esquema"] == "fotolote-modelo" and doc["versao"] == 1
    assert set(doc["modelo"]) == {"nome", "cena", "controles", "sugestao"}
    restored = presets.import_document(json.loads(json.dumps(doc)))
    assert restored["controles"] == original["controles"]
    assert restored["sugestao"]["camera"] == "D750"
    assert restored["favorito"] is False and restored["de_fabrica"] is False


def hostile(**changes):
    doc = presets.export_document(model({"shadows": {"op": "definir", "valor": 0.3}}))
    for key, value in changes.items():
        doc["modelo"][key] = value
    return doc


@pytest.mark.parametrize(
    "doc",
    [
        "texto",
        None,
        {"esquema": "outro", "versao": 1, "modelo": {}},
        {"esquema": "fotolote-modelo", "versao": 1},
        {"esquema": "fotolote-modelo", "versao": 1, "modelo": {}, "extra": 1},
        hostile(id="palco"),
        hostile(favorito=True),
        hostile(de_fabrica=True),
        hostile(nome="../etc/passwd"),
        hostile(nome="C:\\Users\\x"),
        hostile(cena="http://exemplo.com"),
        hostile(sugestao={"camera": "a/b"}),
        hostile(nome="ab\x00c"),
        hostile(nome="x" * 61),
        hostile(controles={"shadows": {"op": "definir", "valor": 7}}),
        hostile(cena="a" * 20000),
    ],
)
def test_import_refuses_hostile_documents(doc):
    with pytest.raises(presets.PresetError):
        presets.import_document(doc)


def test_import_refuses_other_version_with_specific_text():
    doc = hostile()
    doc["versao"] = 2
    with pytest.raises(presets.PresetError, match="outra versão do programa"):
        presets.import_document(doc)
    doc["versao"] = True
    with pytest.raises(presets.PresetError):
        presets.import_document(doc)


def test_resolve_keeps_the_geometry_of_the_base_and_never_adds_one():
    geo = {"rotate_deg": 1.5, "crop": None, "origem": "proposta"}
    m = model({"exposure_ev": {"op": "somar", "valor": 0.3}})
    with_geo = presets.resolve(base_controls(geometry=geo), m, 1.0, None)
    assert with_geo["geometry"] == geo and with_geo["exposure_ev"] == 0.8
    assert "geometry" not in presets.resolve(base_controls(), m, 1.0, None)
    assert presets.from_controls("Meu", "Teste", base_controls(geometry=geo))
    saved = presets.from_controls("Meu", "Teste", base_controls(geometry=geo))
    assert "geometry" not in json.dumps(saved)
