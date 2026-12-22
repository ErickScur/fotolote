"""F09 learning core: synthetic photographers only, fixed development seeds."""

import dataclasses
import json
import math

import learning_sequences as ls
import numpy as np
import pytest

from fotolote import learning, tone

X = np.array([-2.0, 0.05, 0.05, 0.5, 0.0, 0.0])
ZERO6 = np.zeros(6)


def fitted(records):
    return learning.fit(learning.examples(records))


def one(model, x=X, camera="camera-a"):
    return model.predict([ls.measures(x)], [camera])[0]


def steady(sessions, photos, change, *, x=X, start=0, seed=1, **extra):
    """Sessions where she makes the same change on similar photos."""
    rng = np.random.default_rng(seed)
    return [
        ls.record(s, i, x + rng.normal(0, 0.1, 6) * ls.SPREAD, change, **extra)
        for s in range(start, start + sessions)
        for i in range(photos)
    ]


# --- contract basics ---------------------------------------------------------------------------


def test_clean_measures_is_a_closed_numeric_list_and_idempotent():
    raw = {
        "subject": 0.2,
        "chroma": [0.1, -0.2],
        "iso": 800,
        "subsec": "12",
        "subject_kind": "rosto",
        "name": "Maria",
        "dark": float("nan"),
        "flash": True,
    }
    clean = learning.clean_measures(raw)
    assert clean == {"subject": 0.2, "iso": 800.0, "chroma_r": 0.1, "chroma_b": -0.2}
    assert learning.clean_measures(clean) == clean


def test_controls6_gives_the_six_controls():
    out = learning.controls6({"exposure_ev": 0.5, "sharpen": 0.3, "bw": True})
    assert out == {**dict.fromkeys(learning.CONTROLS, 0.0), "exposure_ev": 0.5}


def test_engine_id_follows_what_the_engine_does(monkeypatch):
    first = learning.engine_id()
    assert len(first) == 16 and first == learning.engine_id()
    monkeypatch.setattr(tone, "SUBJECT_TARGET", 0.5)
    learning.engine_id.cache_clear()
    try:
        assert learning.engine_id() != first
    finally:
        monkeypatch.undo()
        learning.engine_id.cache_clear()
    assert learning.engine_id() == first


# --- no evidence -------------------------------------------------------------------------------


def test_without_evidence_the_prediction_is_exactly_zero():
    empty = learning.fit([])
    assert not one(empty).any()
    model = fitted(steady(5, 20, ls.delta(exp=0.4)))
    unlike = np.array([0.0, 0.9, 0.9, 6.0, 2.0, 2.0])
    assert not one(model, unlike).any()
    assert not model.predict([{}], ["camera-a"]).any()
    assert model.predict([], []).shape == (0, 6)


def test_a_consistent_habit_is_learned_and_limited():
    out = one(fitted(steady(8, 20, ls.delta(exp=0.4, temp=0.2))))
    assert 0.3 < out[0] <= 0.45 and 0.1 < out[5] <= 0.22
    huge = one(fitted(steady(12, 30, ls.delta(exp=2.5, hl=0.9, temp=0.9))))
    assert huge[0] == pytest.approx(0.75) and huge[1] == pytest.approx(0.40)
    assert huge[5] == pytest.approx(0.25)


def test_warmth_is_halved_on_stage_or_strong_colour():
    for x in (np.array([-3.3, 0.7, 0.0, 3.0, 0.0, 0.0]), np.array([-2, 0, 0, 1, -0.8, 0.9])):
        model = fitted(steady(12, 30, ls.delta(temp=0.9), x=x))
        assert one(model, x)[5] == pytest.approx(0.125)


def test_tiny_changes_become_zero():
    out = one(fitted(steady(8, 20, ls.delta(exp=0.02, sh=0.015))))
    assert not out.any()


# --- what teaches how much ---------------------------------------------------------------------


def test_one_accidental_correction_is_not_a_style():
    calm = steady(5, 20, ZERO6)
    accident = ls.record(5, 0, X, ls.delta(exp=1.5, temp=0.8))
    assert not one(fitted([*calm, accident])).any()
    assert not one(fitted([accident])).any()


def test_a_copy_to_the_group_is_one_decision():
    records = steady(1, 30, ls.delta(exp=0.4), origin="copia", group="g0")
    assert learning.examples(records)[0].w.sum() == pytest.approx(1.0)
    restored = steady(1, 30, ls.delta(exp=0.4), origin="restaurada", group="g0")
    assert learning.examples(restored)[0].w.sum() == pytest.approx(0.1)


def test_a_burst_counts_once():
    records = [ls.record(0, i, X, ZERO6, capture=10.0 + 2.0 * i) for i in range(10)]
    assert learning.examples(records)[0].w.sum() == pytest.approx(1.0)
    mixed = [dataclasses.replace(records[0], origin="vista"), *records[1:]]
    assert learning.examples(mixed)[0].w.sum() == pytest.approx(1.0)
    two = [*records[:5], *(dataclasses.replace(r, camera="b") for r in records[5:])]
    assert learning.examples(two)[0].w.sum() == pytest.approx(2.0)


def test_each_origin_has_its_weight_and_unknown_ones_are_ignored():
    for origin, weight in (("individual", 1.0), ("correcao", 0.3), ("vista", 0.35)):
        block = learning.examples([ls.record(0, 0, X, ZERO6, origin=origin)])[0]
        assert block.w.sum() == pytest.approx(weight)
    assert learning.examples([ls.record(0, 0, X, ZERO6, origin="modelo")]) == []
    assert learning.examples([ls.record(0, 0, X, ZERO6, measures={})]) == []


def test_the_same_content_counts_once_by_priority_then_recency():
    seen = ls.record(0, 0, X, ZERO6, origin="vista", sha="same")
    acted = ls.record(1, 0, X, ls.delta(exp=0.4), sha="same")
    later = ls.record(2, 0, X, ls.delta(exp=0.2), sha="same")
    blocks = learning.examples([seen, acted, later])
    assert [b.session for b in blocks] == ["s002"]
    assert learning.examples([acted, seen])[0].session == "s001"


def test_each_session_has_a_limited_weight():
    assert learning.examples(steady(1, 500, ZERO6))[0].w.sum() == pytest.approx(40.0)


def test_passive_photos_teach_exactly_what_was_applied():
    applied = ls.delta(exp=0.3)
    seen = ls.record(0, 0, X, ls.delta(exp=0.9), origin="vista", applied=applied)
    assert learning.examples([seen])[0].y[0] == pytest.approx(applied)
    wild = ls.record(0, 0, X, ls.delta(exp=2.9))
    assert learning.examples([wild])[0].y[0][0] == pytest.approx(1.5)


def test_inputs_come_only_from_the_measures():
    records = ls.flat(ls.sequence("style", 11, sessions=3))
    other = [
        dataclasses.replace(r, final=ls.controls(ZERO6), applied=ls.controls(ls.delta(exp=0.7)))
        for r in records
    ]
    for a, b in zip(learning.examples(records), learning.examples(other), strict=True):
        assert np.array_equal(a.x, b.x)


def test_later_sessions_never_change_the_training_of_an_earlier_one():
    seq = ls.sequence("style", 12, sessions=8)
    past = learning.examples(ls.flat(seq[:5]))
    whole = learning.examples(ls.flat(seq))
    assert learning.fit(past).to_dict() == learning.fit(whole[:5]).to_dict()
    poisoned = [
        *ls.flat(seq[:5]),
        *(dataclasses.replace(r, final=ls.controls(ls.delta(exp=2))) for r in ls.flat(seq[5:])),
    ]
    a = learning.evaluate(whole[:5])
    b = learning.evaluate(learning.examples(poisoned)[:5])
    assert a == b


def test_the_first_fold_error_does_not_see_its_own_session():
    records = [*steady(2, 10, ZERO6), *steady(1, 10, ls.delta(exp=0.6), start=2)]
    metrics = learning.evaluate(learning.examples(records))
    assert metrics["ensaios"] == 1
    assert metrics["candidato"] == pytest.approx(metrics["puro"]) == pytest.approx(0.6)


# --- the synthetic photographers ----------------------------------------------------------------


def curve(case, seed, sizes):
    seq = ls.sequence(case, seed, sessions=18)
    target = ls.flat(seq[14:])
    zero = ls.error(np.zeros((len(target), 6)), target)
    return zero, [ls.error(ls.predict(fitted(ls.flat(seq[:n])), target), target) for n in sizes]


def test_a_clear_style_is_learned_and_improves_with_more_sessions():
    zeros, errors = zip(*(curve("style", seed, (2, 6, 14)) for seed in (101, 102, 103)))
    pure, (few, some, many) = np.mean(zeros), np.mean(errors, axis=0)
    assert many < some < few < pure
    assert many < 0.7 * pure
    metrics = learning.evaluate(learning.examples(ls.flat(ls.sequence("style", 101))))
    assert learning.decide(metrics) == "promover"


def sequential_decisions(case, seed, sessions=16, **extra):
    """What `decide` would say after each session, with the folds computed only once."""
    blocks = learning.examples(ls.flat(ls.sequence(case, seed, sessions, **extra)))
    folds = [learning._fold(blocks, i) for i in range(2, len(blocks))]
    return [learning.decide(learning._metrics(folds[:n])) for n in range(1, len(folds) + 1)]


def test_without_any_pattern_nothing_is_ever_activated():
    activated = sum("promover" in sequential_decisions("none", seed) for seed in range(200, 260))
    assert activated <= 1  # at most 2% of 60 photographers, over every training moment


def test_a_changing_taste_is_followed():
    for seed in (301, 302):
        seq = ls.sequence("drift", seed, sessions=20)
        last = seq[19][0]
        recent = ls.error(ls.predict(fitted(ls.flat(seq[:19])), last), last)
        stale = ls.error(ls.predict(fitted(ls.flat(seq[:8])), last), last)
        pure = ls.error(np.zeros((len(last), 6)), last)
        assert recent < stale and recent < 0.8 * pure


def test_a_rare_opposite_situation_is_not_made_worse():
    pure, mine = [], []
    for seed in (401, 402, 403, 404):
        seq = ls.sequence("rare", seed, sessions=20)
        for n in (12, 19):  # sessions with the rare scene, seen once or twice before
            records, names = seq[n]
            rare = [r for r, name in zip(records, names, strict=True) if name == "neon"]
            assert rare
            model = fitted(ls.flat(seq[:n]))
            mine.append(ls.error(ls.predict(model, rare), rare))
            pure.append(ls.error(np.zeros((len(rare), 6)), rare))
    assert np.mean(mine) <= np.mean(pure) * 1.08 + 0.02


def test_one_huge_opposite_session_does_not_dominate():
    for seed in (501, 502):
        seq = ls.sequence("huge", seed, sessions=15)
        target = ls.flat(seq[11:])
        model = fitted(ls.flat(seq[:11]))
        pure = ls.error(np.zeros((len(target), 6)), target)
        assert ls.error(ls.predict(model, target), target) < 0.8 * pure
    small = steady(10, 20, ls.delta(exp=0.3))
    big = steady(1, 500, ls.delta(exp=-0.3), start=10)
    assert one(fitted([*small, *big]))[0] > 0.05


def test_accepting_everything_never_grows_the_adjustment():
    records = steady(6, 20, ls.delta(exp=0.4, sh=0.2, temp=0.15))
    previous = first = one(fitted(records))
    assert first[0] > 0.2
    for session in range(6, 16):
        records += steady(1, 20, previous, start=session, origin="vista", applied=previous)
        current = one(fitted(records))
        assert np.all(np.abs(current) <= np.abs(previous) + 1e-9)
        previous = current


def test_two_cameras_can_have_different_habits():
    a = steady(6, 20, ls.delta(exp=0.4), camera="A")
    b = [
        dataclasses.replace(r, camera="B", sha=r.sha + "b", final=ls.controls(ls.delta(exp=-0.4)))
        for r in a
    ]
    model = fitted([*a, *b])
    assert one(model, camera="A")[0] > 0.15 and one(model, camera="B")[0] < -0.15


# --- groups, proof and decision ----------------------------------------------------------------


def test_coherent_keeps_a_group_together():
    deltas = np.zeros((4, 6))
    deltas[:, 0] = (0.2, 0.2, 0.3, 0.75)
    out = learning.coherent(deltas)
    assert out[:, 0] == pytest.approx([0.225, 0.225, 0.275, 0.40])
    assert learning.coherent(np.zeros((0, 6))).shape == (0, 6)


def metrics(**changes):
    base = {
        "ensaios": 6,
        "puro": 0.40,
        "candidato": 0.30,
        "ganho": 0.10,
        "ganho_ep": 5.0,
        "fracao": 1.0,
        "situacoes": {"geral": {"ensaios": 6, "puro": 0.4, "candidato": 0.3}},
        "ativo": None,
    }
    return {**base, **changes}


def active_metrics(**changes):
    base = {"ensaios": 3, "erro": 0.35, "puro": 0.40, "candidato": 0.30, "piores": 0}
    return {**base, **changes}


@pytest.mark.parametrize(
    "changes",
    [
        {"ensaios": 3},
        {"ganho": 0.031},
        {"puro": 0.1, "ganho": 0.0149},
        {"fracao": 0.69},
        {"ganho_ep": 2.19},
        {"situacoes": {"palco": {"ensaios": 2, "puro": 0.2, "candidato": 0.237}}},
        {"ativo": active_metrics(erro=0.29)},
    ],
)
def test_each_rule_alone_blocks_the_promotion(changes):
    assert learning.decide(metrics()) == "promover"
    assert learning.decide(metrics(**changes)) == "manter"


def test_a_situation_seen_once_does_not_veto():
    rare = {"palco": {"ensaios": 1, "puro": 0.2, "candidato": 0.9}}
    assert learning.decide(metrics(situacoes=rare)) == "promover"


def test_a_failing_active_profile_goes_back():
    bad = active_metrics(ensaios=3, erro=0.45, piores=2)
    assert learning.decide(metrics(ganho=0.0, ativo=bad)) == "voltar"
    for change in ({"ensaios": 1, "piores": 1}, {"erro": 0.41}, {"piores": 1}):
        other = {**bad, **change}
        assert learning.decide(metrics(ganho=0.0, ativo=other)) == "manter"


def test_evaluate_compares_the_active_profile_after_its_cutoff():
    blocks = learning.examples(ls.flat(ls.sequence("style", 21, sessions=10)))
    wrong = fitted(steady(8, 20, ls.delta(exp=-0.6), x=np.array([-2.0, 0.2, 0.1, 1, 0, 0])))
    result = learning.evaluate(blocks, wrong, cutoff=blocks[5].order)
    assert result["ativo"]["ensaios"] == 4
    assert result["ativo"]["erro"] > result["ativo"]["puro"]
    assert learning.evaluate(blocks, wrong, cutoff=blocks[-1].order)["ativo"] is None


def test_the_proof_uses_only_numbers_and_neutral_names():
    records = ls.flat(ls.sequence("style", 22, sessions=8))
    records = [
        dataclasses.replace(r, camera="Canon de Maria" if i % 2 else "Nikon")
        for i, r in enumerate(records)
    ]
    result = learning.evaluate(learning.examples(records))
    text = json.dumps(result, allow_nan=False)
    assert "Maria" not in text and "sha-" not in text and "s001" not in text
    assert {"geral", "camera 1", "camera 2"} <= set(result["situacoes"])
    assert set(result["situacoes"]) <= {
        "geral", "palco", "contraluz", "iso alto", "cor forte", "camera 1", "camera 2",
    }  # fmt: skip
    assert learning.decide(learning.evaluate([])) == "manter"


def test_training_can_be_cancelled():
    blocks = learning.examples(ls.flat(ls.sequence("style", 23, sessions=5)))
    with pytest.raises(learning.Cancelled):
        learning.fit(blocks, cancel=lambda: True)
    with pytest.raises(learning.Cancelled):
        learning.evaluate(blocks, cancel=lambda: True)


# --- the stored model --------------------------------------------------------------------------


def stored():
    return fitted(ls.flat(ls.sequence("style", 31, sessions=6)))


def test_the_model_round_trips_as_plain_json_without_identifiers():
    model = stored()
    text = json.dumps(model.to_dict(), allow_nan=False)
    for secret in ("sha-", "p0-", "s000", "camera-a", "2026-"):
        assert secret not in text
    again = learning.Model.from_dict(json.loads(text))
    probe = ls.flat(ls.sequence("style", 32, sessions=2))
    assert np.array_equal(ls.predict(model, probe), ls.predict(again, probe))
    empty = learning.fit([])
    assert not one(learning.Model.from_dict(empty.to_dict())).any()


def damage(raw, key, value):
    return {**raw, key: value}


@pytest.mark.parametrize(
    "broken",
    [
        lambda r: None,
        lambda r: [],
        lambda r: {},
        lambda r: damage(r, "formato", 2),
        lambda r: damage(r, "formato", True),
        lambda r: damage(r, "extra", 1),
        lambda r: damage(r, "habito", r["habito"][:5]),
        lambda r: damage(r, "habito", ["a"] * 6),
        lambda r: damage(r, "habito", [math.nan] * 6),
        lambda r: damage(r, "regressao", [[math.inf] * 6 for _ in r["regressao"]]),
        lambda r: damage(r, "regressao", r["regressao"][1:]),
        lambda r: damage(r, "x", r["x"][1:]),
        lambda r: damage(r, "y", [row[:3] for row in r["y"]]),
        lambda r: damage(r, "peso", [-1.0] * len(r["peso"])),
        lambda r: damage(r, "ensaio", [-1] * len(r["peso"])),
        lambda r: damage(r, "ensaio", [0.5] * len(r["peso"])),
        lambda r: damage(r, "ensaio", [10**9] * len(r["peso"])),
        lambda r: damage(r, "camera", [7] * len(r["peso"])),
        lambda r: damage(r, "cameras", "abc"),
        lambda r: damage(r, "cameras", [1]),
        lambda r: {
            **r,
            **{key: r[key][:1] * 4001 for key in ("x", "y", "peso", "ensaio", "camera")},
        },
    ],
)
def test_a_damaged_model_is_refused(broken):
    with pytest.raises(ValueError):
        learning.Model.from_dict(broken(stored().to_dict()))


def test_the_model_is_bounded():
    rng = np.random.default_rng(3)
    records = [ls.record(s, i, rng.normal(0, 3, 6), ZERO6) for s in range(30) for i in range(200)]
    model = fitted(records)
    assert 0 < len(model.to_dict()["peso"]) <= 4000


# --- applying ----------------------------------------------------------------------------------


def grey(level=0.1):
    return np.full((32, 32, 3), level, dtype=np.float32)


def proposal(ev=0.5):
    return {**tone.neutral(), "exposure_ev": ev, "shadows": 0.2, "denoise": 0.0, "sharpen": 0.3}


def test_personalize_without_delta_changes_nothing():
    controls = proposal()
    out, applied = learning.personalize(grey(), controls, np.zeros(6), 6400)
    assert out == controls and out is not controls
    assert applied == dict.fromkeys(learning.CONTROLS, 0.0)


def test_personalize_adds_the_delta_and_redoes_noise():
    controls = proposal()
    out, applied = learning.personalize(grey(), controls, ls.delta(exp=0.5, temp=0.1), 3200)
    assert out["exposure_ev"] == 1.0 and out["temperature"] == 0.1
    assert (out["denoise"], out["sharpen"]) == tone.noise(3200, 1.0)
    assert applied["exposure_ev"] == 0.5 and applied["temperature"] == 0.1
    assert controls == proposal()
    flat_change, _ = learning.personalize(grey(), controls, ls.delta(sh=0.1), 3200)
    assert flat_change["denoise"] == controls["denoise"]


def test_personalize_backs_off_when_highlights_would_hit_the_limit(monkeypatch):
    def fake(linear, prop, iso, **_):
        over = prop["controls"]["exposure_ev"] > 0.5 + limit
        return {**prop, "review": [tone.REVIEW_FIT_LIMIT] if over else []}

    monkeypatch.setattr(learning.tone, "fit", fake)
    for limit, expected in ((1.0, 1.3), (0.5, 0.9), (0.2, 0.7), (0.05, 0.5)):
        out, applied = learning.personalize(grey(), proposal(), ls.delta(exp=0.8), 100)
        assert out["exposure_ev"] == pytest.approx(expected)
        assert applied["exposure_ev"] == pytest.approx(out["exposure_ev"] - 0.5)
    had = (tone.REVIEW_FIT_LIMIT,)
    out, _ = learning.personalize(grey(), proposal(), ls.delta(exp=0.8), 100, review=had)
    assert out["exposure_ev"] == pytest.approx(1.3)


def test_personalize_respects_the_real_highlight_protection():
    thumb = grey(0.55)
    base = tone.fit(thumb, {"controls": proposal(0.0), "review": []}, 100)["controls"]
    out, applied = learning.personalize(thumb, base, ls.delta(exp=0.75), 100)
    assert not tone.clipped(tone.apply(thumb, out)) > 0.0
    assert applied["exposure_ev"] <= 0.75


# --- the open session --------------------------------------------------------------------------


def adaptation(records, probe=(X,), applied=None):
    applied = [None] * len(probe) if applied is None else applied
    return learning.session_adaptation(
        records, [ls.measures(x) for x in probe], ["camera-a"] * len(probe), applied
    )


def test_the_open_session_needs_four_independent_decisions():
    records = steady(1, 3, ls.delta(exp=0.4))
    assert adaptation(records) is None
    assert adaptation(steady(1, 20, ls.delta(exp=0.4), origin="copia", group="g0")) is None
    assert adaptation(steady(1, 20, ls.delta(exp=0.4), origin="vista")) is None
    burst = [ls.record(0, i, X, ls.delta(exp=0.4), capture=float(i)) for i in range(20)]
    assert adaptation(burst) is None


def test_the_open_session_changes_only_what_agrees():
    rng = np.random.default_rng(5)
    records = [
        ls.record(0, i, X, ls.delta(exp=0.4, sh=rng.choice([-0.3, 0.3]), bl=0.01)) for i in range(8)
    ]
    far = np.array([0.0, 0.9, 0.9, 6.0, 2.0, 2.0])
    out = adaptation(records, (X, far))
    assert 0.3 < out[0, 0] <= 0.45
    assert not out[0, 1:].any() and not out[1].any()
    scattered = [ls.record(0, i, X, ls.delta(exp=0.4 * (-1) ** i)) for i in range(8)]
    assert adaptation(scattered) is None


def test_the_open_session_returns_the_total_on_top_of_what_was_applied():
    applied = ls.delta(exp=0.2, temp=0.1)
    records = steady(1, 8, ls.delta(exp=0.5, temp=0.1), applied=applied)
    far = np.array([0.0, 0.9, 0.9, 6.0, 2.0, 2.0])
    out = adaptation(records, (X, far), [ls.controls(applied)] * 2)
    assert 0.4 < out[0, 0] <= 0.5 and out[0, 5] == pytest.approx(0.1)
    assert out[1] == pytest.approx(applied)
    capped = adaptation(steady(1, 8, ls.delta(exp=2.0)))
    assert capped[0, 0] == pytest.approx(0.75)


def test_corrections_per_hundred_by_session_in_time_order():
    later = [*steady(1, 3, ls.delta(exp=0.4), start=2), ls.record(2, 9, X, ZERO6, origin="vista")]
    earlier = steady(1, 2, ZERO6, start=1, origin="entregue")
    applied = ls.delta(exp=0.3)
    kept = ls.record(3, 0, X, applied, applied=applied)
    rows = learning.corrections_by_session([*later, *earlier, kept])
    assert rows == [("2026-00001", 0.0, 2), ("2026-00002", 75.0, 4), ("2026-00003", 0.0, 1)]
    assert learning.corrections_by_session([]) == []
