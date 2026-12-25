"""F49: block sharpness net of noise, and no suggestion when the programme cannot tell."""

import itertools

import numpy as np
import pytest
from PIL import Image
from test_session import open_stack_session, two_fake_stacks

from fotolote import stacks

SHARP_ONLY = {"nitidez": True, "exposicao": False, "olhos": False}
ALL = {"nitidez": True, "exposicao": True, "olhos": False}
SIZE = (400, 600)  # large enough for noise statistics, small enough to be quick


def scene(seed=1, size=SIZE):
    """Luminance with flat areas and textured patches, like a subject on a plain wall."""
    rng = np.random.default_rng(seed)
    h, w = size
    out = np.full(size, 0.18)
    for _ in range(14):
        y, x = rng.integers(0, h - 80), rng.integers(0, w - 80)
        cells = rng.uniform(0.05, 0.6, size=(16, 16))
        out[y : y + 80, x : x + 80] = np.kron(cells, np.ones((5, 5)))
    return out


def blur(mono, sigma=1.5):
    radius = int(3 * sigma) + 1
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    kernel /= kernel.sum()
    out = mono
    for axis in (0, 1):
        padded = np.pad(out, [(radius, radius) if a == axis else (0, 0) for a in (0, 1)], "edge")
        out = sum(
            k * np.take(padded, np.arange(i, i + mono.shape[axis]), axis=axis)
            for i, k in enumerate(kernel)
        )
    return out


def shot(mono, seed=0, noise=0.0):
    """A linear RGB frame; `noise` is the grain in the square-root (roughly stabilized) domain."""
    rng = np.random.default_rng(seed)
    grain = rng.normal(0, noise, mono.shape)
    noisy = np.clip(np.sqrt(mono) + grain, 0, 1) ** 2
    return np.repeat(noisy[:, :, None], 3, axis=2).astype(np.float32)


def photo(pid, thumb):
    return {
        "id": pid,
        "group_id": "g",
        "camera": "A",
        "capture_epoch": 1000.0,
        **stacks.measure(thumb),
    }


def suggested(photos, criteria=ALL):
    (stack,) = stacks.build(photos, criteria)
    return [m["id"] for m in stack["members"] if m["sugerida"]]


def test_a_blur_of_one_and_a_half_pixels_scores_under_sixty_percent():
    base = scene()
    ratio = stacks.sharpness(shot(blur(base), 2)) / stacks.sharpness(shot(base, 1))
    assert ratio < 0.6


def test_noise_is_not_counted_as_detail():
    base = scene()
    for grain in (0.01, 0.02, 0.04):
        sharp = stacks.sharpness(shot(base, 1))
        soft_noisy = stacks.sharpness(shot(blur(base), 2, grain))
        assert soft_noisy < 0.6 * sharp, grain
        pick = [photo("soft", shot(blur(base), 2, grain)), photo("sharp", shot(base, 1))]
        assert suggested(pick) == ["sharp"], grain


def test_one_stop_of_brightening_does_not_change_the_order():
    base = scene() * 0.7
    sharp, soft = shot(base, 1, 0.005), shot(blur(base), 2, 0.02)
    assert stacks.sharpness(np.clip(soft * 2, 0, 1)) < stacks.sharpness(sharp)
    assert stacks.sharpness(np.clip(sharp * 2, 0, 1)) > stacks.sharpness(soft)


def test_pure_noise_on_a_blank_wall_has_no_sharpness_and_no_suggestion():
    wall = np.full(SIZE, 0.2)
    frames = [photo(f"p{i}", shot(wall, i, grain)) for i, grain in enumerate((0.01, 0.02, 0.03))]
    assert [p["sharpness"] for p in frames] == [0.0, 0.0, 0.0]
    flat = stacks.signature(np.full((64, 64, 3), 0.2, np.float32))  # grain alone would not stack
    assert suggested([{**p, "signature": flat} for p in frames]) == []


def test_equivalent_frames_have_no_suggestion_and_say_why():
    base = scene()
    frames = [photo(f"p{i}", shot(base, i, 0.01)) for i in range(4)]
    (stack,) = stacks.build(frames, ALL)
    assert not any(m["sugerida"] for m in stack["members"])
    assert {m["motivo"] for m in stack["members"]} == {stacks.REASON_TIE}
    assert stacks.REASON_TIE == "Não dá para dizer qual está mais nítida. Compare."


def test_focus_in_different_places_has_no_suggestion_even_when_one_scores_higher():
    base = scene(3)
    soft = blur(base, 2.5)
    left, right = soft.copy(), soft.copy()
    left[:, :300], right[:, 300:] = base[:, :300], base[:, 300:]
    a, b = photo("a", shot(left, 1)), photo("b", shot(right, 2))
    for winner in (a, b):  # whatever the overall notes say, the regions disagree
        boosted = [{**p, "sharpness": 10.0 if p is winner else 1.0} for p in (a, b)]
        assert suggested(boosted) == []
    assert suggested([a, b]) == []


def test_a_clear_winner_is_still_suggested_next_to_two_equivalent_losers():
    base = scene()
    frames = [
        photo("soft1", shot(blur(base), 1, 0.01)),
        photo("sharp", shot(base, 2, 0.01)),
        photo("soft2", shot(blur(base), 3, 0.01)),
    ]
    assert suggested(frames) == ["sharp"]


def test_the_suggestion_does_not_depend_on_the_order_of_the_frames():
    base = scene()
    clear = [
        photo("a", shot(blur(base), 1)),
        photo("b", shot(base, 2)),
        photo("c", shot(blur(base, 1.0), 3)),
    ]
    tie = [photo("a", shot(base, 1)), photo("b", shot(base, 2)), photo("c", shot(blur(base), 3))]
    for frames, expected in ((clear, ["b"]), (tie, [])):
        for order in itertools.permutations(frames):
            assert suggested(list(order), SHARP_ONLY) == expected


def test_sequences_names_the_frames_worth_reading_again():
    base = scene()
    a, b = photo("a", shot(base, 1)), photo("b", shot(base, 2))
    lone = {**photo("c", shot(base, 3)), "capture_epoch": 2000.0}
    assert stacks.sequences([a, b, lone]) == [["a", "b"]]


def test_focus_replaces_only_the_sharpness_fields_of_a_measure():
    base = scene()
    measured = stacks.measure(shot(base, 1))
    again = stacks.focus(shot(base, 1))
    assert sorted(again) == ["blocks", "sharpness"]
    assert again["sharpness"] == measured["sharpness"]
    assert np.array_equal(again["blocks"], measured["blocks"])
    assert stacks.focus(np.zeros((2, 2, 3), np.float32))["sharpness"] == 0.0


def test_a_stack_without_a_suggestion_is_stored_and_read_back_by_the_session(tmp_path):
    rev, _ = open_stack_session(tmp_path)
    result, _ids = two_fake_stacks(rev)
    for stack in result:
        for member in stack["members"]:
            member.update(sugerida=False, motivo=stacks.REASON_TIE)
    rev.replace_stacks(result, ALL)
    fotos = [f for pile in rev.get_stacks()["pilhas"] for f in pile["fotos"]]
    assert len(fotos) == 5
    assert not any(f["sugerida"] or f["escolhida"] for f in fotos)
    assert {f["motivo"] for f in fotos} == {stacks.REASON_TIE}
    rev.close()


TEXTURES = {
    "forte": ((2, 4, 16, 64), (14, 14, 18, 22)),
    "suave": ((3, 8, 32, 128), (6, 10, 20, 30)),
}


def textured(seed, texture, w=1504, h=1000):
    """Detail all over the frame: no block is plain, so the plainest ones are texture too."""
    rng = np.random.default_rng(seed)
    out = np.full((h, w), 115.0, np.float32)
    for step, amplitude in zip(*TEXTURES[texture]):
        cells = rng.standard_normal((h // step + 2, w // step + 2)).astype(np.float32) * amplitude
        out += np.asarray(Image.fromarray(cells).resize((w, h), Image.BICUBIC))
    return (np.clip(out, 0, 255) / 255) ** 2.2


@pytest.mark.parametrize("texture", sorted(TEXTURES))
@pytest.mark.parametrize("share", (0.12, 0.25, 0.4))
@pytest.mark.parametrize("where", ("miolo", "borda"))
def test_a_frame_never_wins_because_part_of_it_is_blurred(texture, share, where):
    for seed in range(4):
        base = textured(seed, texture)
        h, w = (int(n * share**0.5) for n in base.shape)
        top, left = (base.shape[0] - h) // 2, (base.shape[1] - w) // 2
        patch = (slice(top, top + h), slice(left, left + w))
        soft = blur(base, 2.0)
        if where == "miolo":
            part = base.copy()
            part[patch] = soft[patch]
        else:  # the symmetric swap: only the patch stays sharp
            part = soft.copy()
            part[patch] = base[patch]
        frames = [photo("part", shot(part)), photo("whole", shot(base))]
        flat = frames[0]["signature"]
        frames = [{**p, "signature": flat} for p in frames]
        assert suggested(frames) in ([], ["whole"]), seed
