"""F58: acertar a luz pelo rosto (regra, medida e rota)."""

# ruff: noqa: F811 - fixtures imported from other test files

import math
import time

import numpy as np
import pytest
from PIL import Image
from test_f52_somar import NoFaces
from test_web import assert_plain_error, call, make_server  # noqa: F401

from fotolote import tone

# ------------------------------------------------------------------------------- the rule


@pytest.mark.parametrize(
    ("level", "rise", "limited"), [(0.06, 0.70, True), (0.18, 0.3685, False), (0.35, 0.0, False)]
)
def test_rise_by_level_has_a_ceiling_and_never_darkens(level, rise, limited):
    got = tone.face_light(level, 0.0, 0.0)
    assert got == {
        "exposure_ev": pytest.approx(rise, abs=1e-4),
        "mudou": rise > 0,
        "limitado": limited,
    }


def test_rise_counts_what_the_program_already_gave():
    got = tone.face_light(0.06, 1.0, 1.0)
    assert got["exposure_ev"] == pytest.approx(1.0 + 0.5 * math.log2(0.30 / 0.12), abs=1e-4)


def test_her_higher_exposure_stays():
    assert tone.face_light(0.06, 0.2, 1.5) == {
        "exposure_ev": 1.5,
        "mudou": False,
        "limitado": False,
    }
    assert tone.face_light(0.35, -0.5, 0.4)["exposure_ev"] == 0.4


@pytest.mark.parametrize(
    ("level", "current", "result"),
    [
        (0.35, -1.0, math.log2(0.30 / 0.35)),  # she darkened it: up to the target, no further
        (0.60, -2.0, -1.0),  # already on the target at her exposure or above
        (0.30, -0.5, 0.0),
        (0.60, -0.5, -0.5),
    ],
)
def test_a_light_face_never_passes_the_target(level, current, result):
    got = tone.face_light(level, 0.0, current)
    assert got["exposure_ev"] == pytest.approx(result, abs=1e-4)
    assert got["mudou"] is (result != current) and got["limitado"] is False
    again = tone.face_light(level, 0.0, got["exposure_ev"])
    assert again["exposure_ev"] == got["exposure_ev"] and again["mudou"] is False


def test_the_result_stays_within_the_manual_limit():
    assert tone.face_light(0.01, 2.8, 2.8)["exposure_ev"] == tone.MANUAL_EV_LIMIT


def test_second_click_does_not_add():
    first = tone.face_light(0.06, 0.3, 0.3)
    again = tone.face_light(0.06, 0.3, first["exposure_ev"])
    assert again["exposure_ev"] == first["exposure_ev"] and again["mudou"] is False


@pytest.mark.parametrize(
    ("level", "text"),
    [
        (0.0, "FACE_DARK"),
        (0.001, "FACE_DARK"),
        (0.99, "FACE_BLOWN"),
        (float("nan"), "FACE_DARK"),
    ],
)
def test_black_and_blown_are_refused(level, text):
    with pytest.raises(ValueError) as refused:
        tone.face_light(level, 0.0, 0.0)
    assert str(refused.value) == getattr(tone, text)


# ------------------------------------------------------------------------------- the route

FACE = 50  # sRGB of the backlit face
OTHER = 90  # a second, lighter face at the right
SKY = 235


def backlight_folder(tmp_path):
    """Bright background, two dark faces; a black and a blown block; a speck on the first."""
    source = tmp_path / "palco"
    source.mkdir()
    pixels = np.full((400, 600, 3), SKY, np.uint8)
    pixels[120:320, 100:220] = FACE
    pixels[120:320, 400:520] = OTHER
    pixels[215:226, 155:166] = 255  # catch light: the median of 4% does not see it
    pixels[0:80, 0:80] = 255
    pixels[320:, 0:80] = 0
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({34855: 400, 40961: 1, 36867: "2026:08:01 10:00:00"})
    Image.fromarray(pixels, "RGB").save(
        source / "A.jpg", "JPEG", exif=exif.tobytes(), quality=97, subsampling=0
    )
    return source


@pytest.fixture
def stage(make_server, tmp_path):
    server = make_server(detector=NoFaces())
    code, state = call(
        server,
        "/api/sessions",
        "POST",
        {"source_dir": str(backlight_folder(tmp_path)), "esperar": True},
    )
    assert code == 201
    sid, pid = state["session_id"], state["photos"][0]["id"]
    return server, sid, pid


def ask(stage, x, y):
    server, sid, pid = stage
    path = f"/api/sessions/{sid}/photos/{pid}/face-light"
    return call(server, path, "POST", {"x": x, "y": y})


def exposure(stage):
    server, sid, pid = stage
    return server.get_session(sid).get_source_for_preview(pid)["controls"]["exposure_ev"]


def save(stage, **changes):
    server, sid, pid = stage
    server.get_session(sid).autosave_controls(pid, changes)


def expected(level_srgb, automatic):
    level = ((level_srgb / 255 + 0.055) / 1.055) ** 2.4
    return automatic + min(max(0.5 * math.log2(0.30 / (level * 2**automatic)), 0.0), 0.70)


FIRST, SECOND, BRIGHT = (160 / 600, 220 / 400), (460 / 600, 220 / 400), (0.5, 0.1)


def test_click_on_a_backlit_face_raises_exposure_and_saves_nothing(stage):
    server, sid, pid = stage
    rev = server.get_session(sid)
    automatic, before = exposure(stage), rev.get_revision_history(pid)
    code, got = ask(stage, *FIRST)
    assert code == 200, got
    assert set(got) == {"exposure_ev", "mudou", "limitado"}
    assert got["mudou"] is True
    assert got["exposure_ev"] == pytest.approx(expected(FACE, automatic), abs=0.03)
    assert automatic < got["exposure_ev"] <= automatic + 0.70 + 1e-4
    assert rev.get_revision_history(pid) == before


def test_same_click_after_saving_gives_the_same_value(stage):
    _, first = ask(stage, *FIRST)
    assert ask(stage, *FIRST)[1] == first
    save(stage, exposure_ev=first["exposure_ev"])
    _, again = ask(stage, *FIRST)
    assert again["exposure_ev"] == first["exposure_ev"] and again["mudou"] is False


def test_the_measure_is_from_the_automatic_not_from_what_she_set(stage):
    automatic = exposure(stage)
    _, first = ask(stage, *FIRST)
    save(stage, exposure_ev=automatic - 1.0, shadows=0.8, whites=0.5)
    assert ask(stage, *FIRST)[1]["exposure_ev"] == first["exposure_ev"]
    save(stage, exposure_ev=2.9)
    _, above = ask(stage, *FIRST)
    assert above["exposure_ev"] == 2.9 and above["mudou"] is False


def test_bright_point_changes_nothing(stage):
    code, got = ask(stage, *BRIGHT)
    assert code == 200, got
    assert got == {"exposure_ev": exposure(stage), "mudou": False, "limitado": False}


def test_point_follows_crop_and_turn(stage):
    _, whole = ask(stage, *SECOND)
    assert whole["exposure_ev"] != ask(stage, *FIRST)[1]["exposure_ev"]
    save(stage, geometry={"rotate_deg": 2.0, "crop": [0.55, 0.0, 1.0, 1.0]})
    _, cropped = ask(stage, (460 / 600 - 0.55) / 0.45, 220 / 400)
    assert cropped["exposure_ev"] == pytest.approx(whole["exposure_ev"], abs=0.02)


@pytest.mark.parametrize(
    ("x", "y", "text"), [(0.05, 0.95, "FACE_DARK"), (0.05, 0.05, "FACE_BLOWN")]
)
def test_route_refuses_black_and_blown(stage, x, y, text):
    code, body = ask(stage, x, y)
    assert_plain_error(code, body)
    assert body["erro"] == getattr(tone, text)


@pytest.mark.parametrize(
    ("x", "y"), [(-0.1, 0.5), (0.5, 1.2), ("0.5", 0.5), (None, 0.5), (True, 0.5)]
)
def test_route_refuses_a_bad_point(stage, x, y):
    code, body = ask(stage, x, y)
    assert_plain_error(code, body)
    assert body["erro"] == tone.WHITE_POINT_BAD


def test_photo_changed_on_disk_is_refused(stage, tmp_path):
    Image.new("RGB", (600, 400), (10, 10, 10)).save(tmp_path / "palco" / "A.jpg", "JPEG")
    assert_plain_error(*ask(stage, *FIRST))


def test_after_a_restore_the_automatic_measured_again_is_used(stage):
    server, sid, _ = stage
    rev = server.get_session(sid)
    _, first = ask(stage, *FIRST)
    with rev._conn:  # what a restore leaves: no automatic revision
        rev._conn.execute("UPDATE recipe_revisions SET author = 'restaurada'")
    assert ask(stage, *FIRST)[1] == first
    server.learner.cancel()  # nothing may measure the base again during the test
    with rev._conn:
        rev._conn.execute("DELETE FROM learning_bases")
    code, body = ask(stage, *FIRST)
    assert_plain_error(code, body)
    assert "ajuste automático" in body["erro"]


def test_click_works_on_a_session_restored_by_the_route(stage, tmp_path):
    server, sid, _ = stage
    _, first = ask(stage, *FIRST)
    (tmp_path / "copia").mkdir()
    code, body = call(
        server, f"/api/sessions/{sid}/archive", "POST", {"pasta": str(tmp_path / "copia")}
    )
    assert code == 200, body
    copy = next((tmp_path / "copia").iterdir())
    code, body = call(
        server,
        "/api/archive/restore",
        "POST",
        {"arquivo": str(copy), "pasta": str(tmp_path / "palco")},
    )
    assert code in (200, 202), body
    status = wait_for(
        lambda: call(server, "/api/archive/restore")[1], lambda got: got["estado"] != "conferindo"
    )
    restored = status["sessao"]
    assert restored != sid
    pid = call(server, f"/api/sessions/{restored}")[1]["photos"][0]["id"]
    again = (server, restored, pid)
    code, got = wait_for(lambda: ask(again, *FIRST), lambda answer: answer[0] == 200)
    assert code == 200, got
    assert got == first


def wait_for(ask_again, done, seconds=30):
    limit = time.monotonic() + seconds
    while True:
        answer = ask_again()
        if done(answer) or time.monotonic() > limit:
            return answer
        time.sleep(0.1)
