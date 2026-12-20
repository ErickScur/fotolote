import numpy as np
import pytest

from fotolote import stacks

ALL = {"nitidez": True, "exposicao": True, "olhos": False}


def scene(seed, h=96, w=128):
    """Blocky synthetic scene with real edges, linear values in a sensible range."""
    rng = np.random.default_rng(seed)
    field = rng.uniform(0.05, 0.7, size=(8, 8))
    base = np.kron(field, np.ones((h // 8, w // 8)))
    gradient = np.linspace(0.0, 0.1, w)[None, :]
    mono = (base + gradient).astype(np.float32)
    return np.stack([mono, mono * 0.95, mono * 0.9], axis=2)


def jitter(thumb, seed, dx=1, dy=1, noise=0.004):
    rng = np.random.default_rng(seed)
    moved = np.roll(thumb, (dy, dx), axis=(0, 1))
    return (moved + rng.normal(0, noise, moved.shape)).clip(0, 1).astype(np.float32)


def blur(thumb, passes=3):
    out = thumb
    for _ in range(passes):
        padded = np.pad(out, ((1, 1), (1, 1), (0, 0)), mode="edge")
        out = (
            sum(
                padded[dy : dy + out.shape[0], dx : dx + out.shape[1]]
                for dy in range(3)
                for dx in range(3)
            )
            / 9
        )
    return out.astype(np.float32)


def photo(pid, thumb, t, *, group="g1", camera="A", box=None, eyes="indisponivel"):
    m = stacks.measure(thumb, box)
    return {
        "id": pid,
        "group_id": group,
        "camera": camera,
        "capture_epoch": t,
        "eyes": eyes,
        **m,
    }


def burst(base_seed=1, count=4, start=1000, step=1):
    base = scene(base_seed)
    return [
        photo(f"p{i}", jitter(base, 10 + i, dx=i % 3, dy=(i + 1) % 2), start + i * step)
        for i in range(count)
    ]


def ids(result):
    return [[m["id"] for m in s["members"]] for s in result]


def test_constants_are_named_as_in_the_contract():
    assert stacks.BURST_SECONDS == 3
    assert stacks.BREAK_SECONDS == 10
    assert stacks.MAX_STACK == 30
    assert 0 < stacks.SIMILARITY_MIN < 1
    assert stacks.SIGNATURE_SIZE == 16


def test_burst_with_small_shifts_and_noise_stacks():
    result = stacks.build(burst(count=4), ALL)
    assert ids(result) == [["p0", "p1", "p2", "p3"]]
    assert result[0]["group_id"] == "g1"
    members = result[0]["members"]
    assert sum(m["sugerida"] for m in members) == 1
    assert all(0 <= m["nitidez"] <= 100 for m in members)
    assert max(m["nitidez"] for m in members) == 100
    assert all(m["olhos"] == "indisponivel" for m in members)


def test_different_scene_in_the_same_second_does_not_stack():
    a = photo("a", jitter(scene(1), 1), 1000)
    b = photo("b", jitter(scene(2), 2), 1000)
    assert stacks.build([a, b], ALL) == []


def test_same_scene_twelve_seconds_apart_does_not_stack():
    base = scene(1)
    a, b = photo("a", jitter(base, 1), 1000), photo("b", jitter(base, 2), 1012)
    assert stacks.build([a, b], ALL) == []


def test_five_seconds_apart_does_not_stack_even_when_identical():
    base = scene(1)
    a, b = photo("a", jitter(base, 1), 1000), photo("b", jitter(base, 2), 1005)
    assert stacks.build([a, b], ALL) == []


def test_three_seconds_apart_stacks():
    base = scene(1)
    a, b = photo("a", jitter(base, 1), 1000), photo("b", jitter(base, 2), 1003)
    assert ids(stacks.build([a, b], ALL)) == [["a", "b"]]


def test_long_chain_never_spans_more_than_the_break_interval():
    base = scene(1)
    chain = [photo(f"p{i}", jitter(base, i), 1000 + i * 3) for i in range(6)]  # 0..15 s
    for stack in stacks.build(chain, ALL):
        epochs = [int(m["id"][1:]) * 3 for m in stack["members"]]
        assert max(epochs) - min(epochs) <= stacks.BREAK_SECONDS
    assert len(stacks.build(chain, ALL)) == 2


def test_different_cameras_and_groups_do_not_stack():
    base = scene(1)
    a = photo("a", jitter(base, 1), 1000, camera="A")
    b = photo("b", jitter(base, 2), 1001, camera="B")
    assert stacks.build([a, b], ALL) == []
    c = photo("c", jitter(base, 3), 1001, group="g2")
    assert stacks.build([a, c], ALL) == []
    ungrouped = photo("u", jitter(base, 4), 1001, group=None)
    ungrouped0 = photo("u0", jitter(base, 5), 1000, group=None)
    assert stacks.build([ungrouped0, ungrouped], ALL) == []


def test_photo_without_reliable_time_never_stacks():
    base = scene(1)
    a = photo("a", jitter(base, 1), None)
    b = photo("b", jitter(base, 2), None)
    c = photo("c", jitter(base, 3), 1000)
    assert stacks.build([a, b, c], ALL) == []
    d = photo("d", jitter(base, 4), 1001)
    assert ids(stacks.build([c, d], ALL)) == [["c", "d"]]


def test_out_of_order_times_do_not_stack():
    base = scene(1)
    a, b = photo("a", jitter(base, 1), 1005), photo("b", jitter(base, 2), 1004)
    assert stacks.build([a, b], ALL) == []


def test_signature_is_robust_to_one_stop_of_exposure():
    base = scene(3)
    for factor in (0.5, 2.0):
        other = (base * factor).clip(0, 1).astype(np.float32)
        assert stacks.similarity(stacks.signature(base), stacks.signature(other)) > 0.95


def test_similarity_range_and_identity_and_flat_frames():
    sig = stacks.signature(scene(1))
    assert stacks.similarity(sig, sig) == pytest.approx(1.0, abs=1e-5)
    assert -1.0 <= stacks.similarity(sig, stacks.signature(scene(9))) <= 1.0
    flat = stacks.signature(np.full((64, 64, 3), 0.3, dtype=np.float32))
    assert stacks.similarity(flat, flat) == 1.0
    assert stacks.similarity(flat, sig) == 0.0
    assert sig.shape == (stacks.SIGNATURE_SIZE * stacks.SIGNATURE_SIZE,)


def test_signature_handles_tiny_thumbnails():
    tiny = np.random.default_rng(0).uniform(0.1, 0.9, (5, 7, 3)).astype(np.float32)
    assert stacks.signature(tiny).shape == (256,)


def test_blurred_version_scores_lower_and_is_not_suggested():
    base = scene(1)
    sharp = photo("sharp", jitter(base, 1, noise=0.0), 1001)
    soft = photo("soft", blur(jitter(base, 2, noise=0.0)), 1000)
    assert sharp["sharpness"] > soft["sharpness"]
    (stack,) = stacks.build([soft, sharp], ALL)
    by_id = {m["id"]: m for m in stack["members"]}
    assert by_id["sharp"]["nitidez"] == 100 and by_id["soft"]["nitidez"] < 100
    assert by_id["sharp"]["sugerida"] and not by_id["soft"]["sugerida"]
    assert by_id["sharp"]["motivo"] == "A mais nítida da sequência."


def test_brighter_version_does_not_gain_sharpness_by_being_brighter():
    base = scene(1)
    dim = stacks.sharpness(base)
    bright = stacks.sharpness((base * 1.4).astype(np.float32))
    assert bright == pytest.approx(dim, rel=1e-3)


def test_sharpness_inside_a_box_follows_the_box():
    base = scene(1)
    mixed = base.copy()
    mixed[:, 64:] = blur(base)[:, 64:]  # right half blurred
    left = {"x": 0.0, "y": 0.0, "w": 0.45, "h": 1.0}
    right = {"x": 0.55, "y": 0.0, "w": 0.45, "h": 1.0}
    assert stacks.sharpness(mixed, left) > stacks.sharpness(mixed, right)
    degenerate = {"x": 0.5, "y": 0.5, "w": 0.0, "h": 0.0}
    assert stacks.sharpness(mixed, degenerate) == stacks.sharpness(mixed)


def test_blown_out_frame_is_clara_and_loses_when_sharpness_is_similar():
    base = scene(1)
    a = photo("a", jitter(base, 1), 1000)
    b = photo("b", jitter(base, 2), 1001)
    c = photo("c", jitter(base, 3), 1002)
    b["clipped"] = 0.4
    b["sharpness"] = a["sharpness"] * 1.05  # a touch sharper but blown out
    a["sharpness"] = a["sharpness"]
    c["sharpness"] = a["sharpness"] * 0.5
    (stack,) = stacks.build([a, b, c], ALL)
    by_id = {m["id"]: m for m in stack["members"]}
    assert by_id["b"]["exposicao"] == "clara"
    assert by_id["a"]["exposicao"] == "boa"
    assert by_id["a"]["sugerida"] and not by_id["b"]["sugerida"]
    assert by_id["a"]["motivo"] == "Nitidez parecida; esta tem a luz mais equilibrada."


def test_exposure_note_by_area_and_distance_from_median():
    base = scene(1)
    level = stacks.level_of(base)
    assert stacks.exposure_note(base, level) == "boa"
    assert stacks.exposure_note((base * 2.2).clip(0, 1).astype(np.float32), level) == "clara"
    assert stacks.exposure_note((base * 0.3).astype(np.float32), level) == "escura"
    blown = base.copy()
    blown[:30, :] = 1.0
    assert stacks.exposure_note(blown, stacks.level_of(blown)) == "clara"


def test_criteria_change_the_suggestion_and_all_off_means_no_suggestion():
    base = scene(1)
    a = photo("a", jitter(base, 1), 1000)
    b = photo("b", jitter(base, 2), 1001)
    a["sharpness"], b["sharpness"] = 100.0, 96.0
    a["clipped"] = 0.3  # blown out, slightly sharper
    (both,) = stacks.build([a, b], ALL)
    assert [m["id"] for m in both["members"] if m["sugerida"]] == ["b"]
    (sharp_only,) = stacks.build([a, b], {"nitidez": True, "exposicao": False, "olhos": False})
    assert [m["id"] for m in sharp_only["members"] if m["sugerida"]] == ["a"]
    (expo_only,) = stacks.build([a, b], {"nitidez": False, "exposicao": True, "olhos": False})
    picked = [m for m in expo_only["members"] if m["sugerida"]]
    assert [m["id"] for m in picked] == ["b"]
    assert picked[0]["motivo"] == "Esta tem a luz mais equilibrada da sequência."
    (off,) = stacks.build([a, b], {"nitidez": False, "exposicao": False, "olhos": False})
    assert not any(m["sugerida"] for m in off["members"])
    assert all(m["motivo"] == "" for m in off["members"])
    assert len(off["members"]) == 2  # the stack itself stays


def test_tie_goes_to_the_first_in_capture_order():
    base = scene(1)
    a, b, c = (photo(n, jitter(base, i), 1000 + i) for i, n in enumerate("abc"))
    for p in (a, b, c):
        p["sharpness"], p["level"], p["clipped"] = 50.0, 0.3, 0.0
    (stack,) = stacks.build([a, b, c], ALL)
    assert [m["id"] for m in stack["members"] if m["sugerida"]] == ["a"]
    assert stack["members"][0]["motivo"] == "A primeira da sequência; as notas são iguais."
    assert all(m["nitidez"] == 100 for m in stack["members"])


def test_partial_tie_at_the_top_picks_the_first_of_them():
    base = scene(1)
    a, b, c = (photo(n, jitter(base, i), 1000 + i) for i, n in enumerate("abc"))
    for p in (a, b, c):
        p["level"], p["clipped"] = 0.3, 0.0
    a["sharpness"], b["sharpness"], c["sharpness"] = 40.0, 80.0, 80.0
    (stack,) = stacks.build([a, b, c], ALL)
    assert [m["id"] for m in stack["members"] if m["sugerida"]] == ["b"]


def test_zero_sharpness_everywhere_does_not_divide_by_zero():
    base = scene(1)
    a, b = photo("a", jitter(base, 1), 1000), photo("b", jitter(base, 2), 1001)
    a["sharpness"] = b["sharpness"] = 0.0
    (stack,) = stacks.build([a, b], ALL)
    assert [m["nitidez"] for m in stack["members"]] == [100, 100]


def test_eyes_only_count_when_available_and_enabled():
    base = scene(1)
    a = photo("a", jitter(base, 1), 1000, eyes="fechados")
    b = photo("b", jitter(base, 2), 1001, eyes="abertos")
    a["sharpness"], b["sharpness"] = 100.0, 95.0
    on = {"nitidez": True, "exposicao": True, "olhos": True}
    (with_eyes,) = stacks.build([a, b], on)
    assert [m["id"] for m in with_eyes["members"] if m["sugerida"]] == ["b"]
    (without,) = stacks.build([a, b], ALL)
    assert [m["id"] for m in without["members"] if m["sugerida"]] == ["a"]
    (eyes_only,) = stacks.build([a, b], {"nitidez": False, "exposicao": False, "olhos": True})
    assert next(m for m in eyes_only["members"] if m["sugerida"])["motivo"] == (
        "Esta tem os olhos abertos."
    )


def test_default_eyes_are_unavailable_and_never_invented():
    stack = stacks.build(burst(count=3), {"nitidez": True, "exposicao": True, "olhos": True})[0]
    assert {m["olhos"] for m in stack["members"]} == {"indisponivel"}
    for p in burst(count=3):
        p.pop("eyes")
    bare = burst(count=3)
    for p in bare:
        p.pop("eyes")
    assert {m["olhos"] for m in stacks.build(bare, ALL)[0]["members"]} == {"indisponivel"}


def test_stack_limit_is_thirty_and_the_next_opens_another():
    base = scene(1)
    frames = [photo(f"p{i:02d}", jitter(base, i), 1000 + i // 10) for i in range(33)]
    result = stacks.build(frames, ALL)
    assert [len(s["members"]) for s in result] == [30, 3]
    assert result[1]["members"][0]["id"] == "p30"


def test_a_lone_photo_between_two_bursts_is_left_alone():
    base1, base2 = scene(1), scene(2)
    frames = [
        photo("a1", jitter(base1, 1), 1000),
        photo("a2", jitter(base1, 2), 1001),
        photo("x", jitter(scene(5), 3), 1002),
        photo("b1", jitter(base2, 4), 1003),
        photo("b2", jitter(base2, 5), 1004),
    ]
    assert ids(stacks.build(frames, ALL)) == [["a1", "a2"], ["b1", "b2"]]


def test_build_is_deterministic_and_does_not_touch_inputs():
    frames = burst(count=5)
    before = [(p["id"], p["sharpness"], p["level"]) for p in frames]
    first, second = stacks.build(frames, ALL), stacks.build(frames, ALL)
    assert first == second
    assert [(p["id"], p["sharpness"], p["level"]) for p in frames] == before


def test_decoration_without_a_face_box_works_the_same():
    base = scene(1)
    with_none = [photo("a", jitter(base, 1), 1000), photo("b", jitter(base, 2), 1001)]
    with_box = [
        photo("a", jitter(base, 1), 1000, box={"x": 0.2, "y": 0.2, "w": 0.5, "h": 0.5}),
        photo("b", jitter(base, 2), 1001, box={"x": 0.2, "y": 0.2, "w": 0.5, "h": 0.5}),
    ]
    assert len(stacks.build(with_none, ALL)) == len(stacks.build(with_box, ALL)) == 1
    assert stacks.build([], ALL) == [] and stacks.build(with_none[:1], ALL) == []
    assert len(stacks.build(with_none, None)[0]["members"]) == 2
