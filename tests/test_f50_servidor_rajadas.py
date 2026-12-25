"""F50: a blown out frame in the middle does not split its burst, and her choices survive."""

import numpy as np
import pytest
from PIL import Image
from test_f49_parecidas_ligada import chosen, closed, fake, open_burst_session  # noqa: F401

from fotolote import stacks

CRITERIA = {"nitidez": True, "exposicao": True, "olhos": True}


def scene(seed):
    small = np.random.default_rng(seed).integers(20, 200, (6, 8), dtype=np.uint8)
    big = Image.fromarray(small).resize((128, 96), Image.BILINEAR)
    linear = (np.asarray(big, dtype=np.float32) / 255) ** 2.2
    return np.dstack([linear] * 3).astype(np.float32)


def frame(index, thumb, seconds=None):
    return {
        "id": index,
        "group_id": "g",
        "camera": "c",
        "capture_epoch": float(index if seconds is None else seconds),
        **stacks.measure(thumb),
        "eyes": None,
    }


def members(photos):
    return [[m["id"] for m in s["members"]] for s in stacks.build(photos, CRITERIA)]


def blown(thumb):
    return np.clip(thumb * 12, 0, 1)


def test_the_blown_frame_really_looks_different():
    base = scene(1)
    assert stacks.similarity(stacks.signature(base), stacks.signature(blown(base))) < 0.85


def test_a_blown_frame_in_the_middle_stays_in_the_burst():
    base = scene(1)
    frames = [base, base, blown(base), base, base]
    assert members([frame(i, t) for i, t in enumerate(frames)]) == [[0, 1, 2, 3, 4]]


@pytest.mark.parametrize(
    "frames",
    [
        [scene(1), scene(1), blown(scene(1)), scene(2), scene(2)],  # the scene changed
        [scene(1), scene(1), scene(3), scene(1), scene(1)],  # not blown out: another picture
    ],
)
def test_it_bridges_nothing_else(frames):
    assert members([frame(i, t) for i, t in enumerate(frames)]) == [[0, 1], [3, 4]]


def test_a_late_neighbour_is_not_bridged():
    base = scene(1)
    photos = [frame(0, base), frame(1, base), frame(2, blown(base)), frame(9, base)]
    assert members(photos) == [[0, 1]]


def test_what_she_chose_survives_the_two_halves_becoming_one(tmp_path):
    rev, _ = open_burst_session(tmp_path)
    halves = [["R1_0.jpg", "R1_1.jpg"], ["R1_2.jpg", "R1_3.jpg"]]
    rev.replace_stacks(fake(rev, halves), None)
    first, second = rev.get_stacks()["pilhas"]
    rev.choose_in_stack(first["id"], first["fotos"][1]["id"])
    rev.choose_in_stack(second["id"], second["fotos"][0]["id"])
    rev.replace_stacks(fake(rev, [halves[0] + halves[1]]), None)
    assert chosen(rev) == [["R1_1.jpg", "R1_2.jpg"]]
