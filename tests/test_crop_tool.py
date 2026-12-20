"""F26 crop and turn tool: free crop, turns up to 45 degrees, saved by gesture.

Synthetic pictures with coloured marks at known places; nothing here reads a real photo.
"""

import math

import numpy as np
import pytest
from PIL import Image
from test_export import NoFaces

from fotolote import export, geometry, preview, session

ANGLES = [-45, -33.3, -20, -10, -3, -0.1, 0, 0.1, 3, 10, 20, 33.3, 45]
SHAPES = {"3:2": (300, 200), "2:3": (200, 300), "1:1": (240, 240), "16:9": (320, 180)}


def inside_turned_frame(width, height, degrees, crop, slack=0.0):
    """Independent check: every corner of the crop lies inside the turned picture."""
    rad = math.radians(degrees)
    c, s = math.cos(rad), math.sin(rad)
    for u in (crop[0], crop[2]):
        for v in (crop[1], crop[3]):
            dx, dy = (u - 0.5) * width, (v - 0.5) * height
            qx, qy = c * dx + s * dy, -s * dx + c * dy
            if abs(qx) > width / 2 + slack or abs(qy) > height / 2 + slack:
                return False
    return True


# ----------------------------------------------------------------------------- normalize


def test_normalize_accepts_turns_up_to_45_and_a_free_crop():
    out = geometry.normalize({"rotate_deg": 45, "crop": [0.3, 0.3, 0.7, 0.7]})
    assert out == {"rotate_deg": 45.0, "crop": [0.3, 0.3, 0.7, 0.7], "origem": "manual"}
    assert geometry.normalize({"rotate_deg": -45})["rotate_deg"] == -45.0
    assert geometry.normalize({"rotate_deg": 12.3})["rotate_deg"] == 12.3


@pytest.mark.parametrize("bad", [45.01, -45.01, 46, 90, 400, 1e308])
def test_normalize_refuses_turns_beyond_45_with_a_plain_message(bad):
    with pytest.raises(geometry.GeometryError) as caught:
        geometry.normalize({"rotate_deg": bad})
    assert "45" in str(caught.value) and "/" not in str(caught.value)


def test_neutral_geometry_dict_means_whole_frame():
    assert geometry.normalize({"rotate_deg": 0, "crop": None}) is None
    assert geometry.normalize({"rotate_deg": 0.0, "crop": None, "origem": "manual"}) is None


@pytest.mark.parametrize(
    "bad",
    [
        {"rotate_deg": float("nan")},
        {"rotate_deg": float("-inf")},
        {"rotate_deg": 10**400},
        {"crop": [0.1, 0.1, float("nan"), 0.9]},
        {"crop": [0.1, 0.1, float("inf"), 0.9]},
        {"crop": [0, 0, 10**400, 1]},
        {"crop": [0.1, 0.1, 1e300, 0.9]},
        {"crop": [0.8, 0.1, 0.2, 0.9]},  # inverted
        {"crop": [0.1, 0.8, 0.9, 0.2]},  # inverted
        {"crop": [0.4, 0.4, 0.4, 0.9]},  # zero width
        {"crop": [0.1, 0.5, 0.9, 0.5]},  # zero height
        {"crop": [0.1, 0.1, 0.9, 0.9, 0.5]},
        {"crop": {"l": 0}},
        {"crop": "0.1,0.1,0.9,0.9"},
    ],
)
def test_hostile_values_are_refused_cleanly(bad):
    with pytest.raises(geometry.GeometryError) as caught:
        geometry.normalize(bad)
    text = str(caught.value)
    assert text and "Traceback" not in text and "/" not in text


def test_proposals_stay_within_ten_degrees():
    # the automatic suggestion keeps its old limit even though the tool turns further
    assert geometry.MAX_PROPOSAL_DEG == 10.0


# --------------------------------------------------------------------------- largest rect


@pytest.mark.parametrize("name", SHAPES)
@pytest.mark.parametrize("degrees", ANGLES)
def test_fit_crop_keeps_the_crop_inside_the_turned_picture(name, degrees):
    width, height = SHAPES[name]
    for want in (
        None,
        [0.0, 0.0, 1.0, 1.0],
        [0.0, 0.0, 0.5, 0.5],
        [0.5, 0.5, 1.0, 1.0],
        [0.2, 0.3, 0.9, 0.8],
    ):
        crop = geometry.fit_crop(width, height, degrees, want)
        assert inside_turned_frame(width, height, degrees, crop, slack=0.51), (want, crop)
        assert 0.0 <= crop[0] < crop[2] <= 1.0 and 0.0 <= crop[1] < crop[3] <= 1.0


@pytest.mark.parametrize("name", SHAPES)
@pytest.mark.parametrize("degrees", [-45, -17, 6, 30, 45])
def test_fit_crop_without_crop_is_the_biggest_centred_rectangle(name, degrees):
    width, height = SHAPES[name]
    crop = geometry.fit_crop(width, height, degrees, None)
    wide, high = (crop[2] - crop[0]) * width, (crop[3] - crop[1]) * height
    assert wide / high == pytest.approx(width / height, rel=1e-3)
    bigger = [0.5 - (0.5 - crop[0]) * 1.03, 0.5 - (0.5 - crop[1]) * 1.03]
    bigger += [1 - bigger[0], 1 - bigger[1]]
    assert not inside_turned_frame(width, height, degrees, bigger)


def test_fit_crop_moves_a_crop_before_shrinking_it():
    width, height = 300, 200
    wanted = [0.55, 0.55, 0.85, 0.85]  # a small rectangle near a corner
    crop = geometry.fit_crop(width, height, 12.0, wanted)
    assert (crop[2] - crop[0]) == pytest.approx(0.3, abs=1e-4)  # same size, only moved
    assert inside_turned_frame(width, height, 12.0, crop, slack=0.51)


# ------------------------------------------------------------------------------- pixels


def marked(width=300, height=200):
    """Grey picture with a red mark at the top left, blue at the bottom right, green centre."""
    image = np.full((height, width, 3), 0.4, dtype=np.float32)
    image[0:20, 0:30] = (1.0, 0.0, 0.0)
    image[height - 20 :, width - 30 :] = (0.0, 0.0, 1.0)
    image[height // 2 - 5 : height // 2 + 5, width // 2 - 5 : width // 2 + 5] = (0.0, 1.0, 0.0)
    return image


def test_free_crop_without_a_turn_is_the_exact_pixel_block():
    image = marked()
    out = geometry.apply(image, {"rotate_deg": 0, "crop": [0.0, 0.0, 0.5, 0.5]})
    assert out.shape == (100, 150, 3)
    assert np.array_equal(out, image[:100, :150])
    out = geometry.apply(image, {"crop": [0.5, 0.5, 1.0, 1.0]})
    assert out.shape == (100, 150, 3)
    assert out[-1, -1].tolist() == [0.0, 0.0, 1.0]  # the blue corner mark is at the end


@pytest.mark.parametrize("degrees", [-45, -20, 7, 33, 45])
def test_a_turned_crop_has_no_empty_corner(degrees):
    image = np.full((200, 300, 3), 0.8, dtype=np.float32)
    for want in (None, [0.0, 0.0, 1.0, 1.0], [0.4, 0.4, 0.9, 0.9], [0.0, 0.2, 0.6, 0.9]):
        out = geometry.apply(image, {"rotate_deg": degrees, "crop": want})
        assert out.size and float(out.min()) > 0.79, (degrees, want)


def test_turn_is_clockwise_and_about_the_centre():
    image = np.full((200, 300, 3), 0.1, dtype=np.float32)
    image[95:105, 245:255] = (1.0, 0.0, 0.0)  # 100 px right of the centre
    degrees = 30.0
    out = geometry.apply(image, {"rotate_deg": degrees, "crop": [0.4, 0.4, 0.9, 0.9]})
    red = np.argwhere(out[..., 0] > 0.8)
    assert len(red)
    top, left = 0.4 * 200, 0.4 * 300
    x = red[:, 1].mean() + left
    y = red[:, 0].mean() + top
    rad = math.radians(degrees)
    assert x == pytest.approx(150 + 100 * math.cos(rad), abs=2.5)
    assert y == pytest.approx(100 + 100 * math.sin(rad), abs=2.5)  # clockwise: it goes down


def test_the_centre_mark_stays_at_the_centre_of_a_centred_crop():
    for degrees in (-45, -12, 0.5, 29, 45):
        out = geometry.apply(marked(), {"rotate_deg": degrees, "crop": [0.4, 0.4, 0.6, 0.6]})
        h, w = out.shape[:2]
        assert out[h // 2, w // 2].tolist() == pytest.approx([0.0, 1.0, 0.0], abs=0.05)


def test_old_geometry_gives_the_same_pixels_as_before():
    image = marked()
    old = geometry.apply(image, {"rotate_deg": 2.0, "crop": None, "origem": "proposta"})
    box = geometry.fit_crop(300, 200, 2.0, None)
    assert old.shape[1] == round(box[2] * 300) - round(box[0] * 300)
    assert geometry.apply(image, None) is image
    assert geometry.apply(image, {"rotate_deg": 0, "crop": None}) is image


# ------------------------------------------------------------------- the whole way (session)

WIDE = (300, 200)


def write_marked(path, size=WIDE, orientation=None):
    width, height = size
    pixels = np.full((height, width, 3), 100, dtype=np.uint8)
    pixels[0:20, 0:30] = (255, 0, 0)
    pixels[height - 20 :, width - 30 :] = (0, 0, 255)
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    if orientation:
        exif[274] = orientation
    exif.get_ifd(34665).update({36867: "2026:06:15 18:00:00", 34855: 200, 40961: 1})
    Image.fromarray(pixels, "RGB").save(
        path, "JPEG", quality=95, subsampling=0, exif=exif.tobytes()
    )


@pytest.fixture
def opened(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    write_marked(source / "a.jpg")
    write_marked(source / "b.jpg")
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    yield rev, source, tmp_path
    rev.close()


def approve_if_needed(rev):
    """The export of today leaves out photos nobody approved; when that rule goes, no-op."""
    if hasattr(rev, "set_approval"):
        for photo in rev.get_state()["photos"]:
            if photo["readable"]:
                rev.set_approval(photo["id"], "approved")


def photo_of(state, name):
    return next(p for p in state["photos"] if p["filename"] == name)


def test_each_gesture_is_one_saved_step_and_undo_goes_back_one(opened):
    rev, _source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    first = {"rotate_deg": 0, "crop": [0.1, 0.1, 0.9, 0.9], "origem": "manual"}
    second = {"rotate_deg": 5.5, "crop": [0.2, 0.2, 0.8, 0.8], "origem": "manual"}
    one = rev.autosave_controls(pid, {"geometry": first}, key="corte-1")
    assert one["gravou"] is True
    assert photo_of(one["state"], "a.jpg")["geometria"]["crop"] == [0.1, 0.1, 0.9, 0.9]
    two = rev.autosave_controls(pid, {"geometry": second}, key="corte-2")
    assert two["gravou"] is True and two["fundiu"] is False
    assert photo_of(two["state"], "a.jpg")["geometria"]["rotate_deg"] == 5.5
    undone = rev.undo()
    assert photo_of(undone, "a.jpg")["geometria"]["crop"] == [0.1, 0.1, 0.9, 0.9]
    undone = rev.undo()
    assert photo_of(undone, "a.jpg")["geometria"] is None
    # the other photo never changed
    assert photo_of(undone, "b.jpg")["geometria"] is None


def test_a_neutral_geometry_sends_the_photo_back_to_the_whole_frame(opened):
    rev, _source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    rev.autosave_controls(pid, {"geometry": {"rotate_deg": 3, "crop": None}}, key="corte-1")
    cleared = rev.autosave_controls(
        pid, {"geometry": {"rotate_deg": 0, "crop": None}}, key="corte-2"
    )
    assert cleared["gravou"] is True
    assert photo_of(cleared["state"], "a.jpg")["geometria"] is None
    again = rev.autosave_controls(pid, {"geometry": {"rotate_deg": 0, "crop": None}}, key="c3")
    assert again["gravou"] is False  # nothing to write


def test_a_light_change_keeps_the_saved_crop(opened):
    rev, _source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    rev.autosave_controls(pid, {"geometry": {"rotate_deg": 0, "crop": [0.1, 0.1, 0.6, 0.7]}})
    out = rev.autosave_controls(pid, {"exposure_ev": 0.3}, key="exposure_ev")
    saved = photo_of(out["state"], "a.jpg")
    assert saved["geometria"]["crop"] == [0.1, 0.1, 0.6, 0.7]
    assert saved["controls"]["exposure_ev"] == 0.3


def test_hostile_geometry_is_refused_and_nothing_is_written(opened):
    rev, _source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    before = rev.get_state()
    for bad in (
        {"rotate_deg": float("nan")},
        {"rotate_deg": 80},
        {"crop": [0.5, 0.5, 0.5, 0.5]},
        {"crop": [0.9, 0.9, 0.1, 0.1]},
    ):
        with pytest.raises(session.ReviewRefused):
            rev.autosave_controls(pid, {"geometry": bad}, key="corte-x")
    after = rev.get_state()
    assert (
        photo_of(after, "a.jpg")["recipe_revision_id"]
        == photo_of(before, "a.jpg")["recipe_revision_id"]
    )


def test_full_frame_draft_ignores_the_saved_crop_for_the_tool_view(opened):
    rev, _source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    rev.autosave_controls(pid, {"geometry": {"rotate_deg": 0, "crop": [0.0, 0.0, 0.5, 0.5]}})
    saved = rev.get_source_for_preview(pid)
    whole = rev.get_source_for_preview(
        pid, draft_controls={"geometry": {"rotate_deg": 0, "crop": None}}
    )
    assert saved["controls"]["geometry"]["crop"] == [0.0, 0.0, 0.5, 0.5]
    assert "geometry" not in whole["controls"]


def size_of_jpeg(data):
    import io

    with Image.open(io.BytesIO(data)) as image:
        return image.size


def test_preview_thumbnail_and_export_show_the_same_crop(opened):
    rev, source, tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    geo = {"rotate_deg": 0, "crop": [0.0, 0.0, 0.5, 0.5]}
    rev.autosave_controls(pid, {"geometry": geo}, key="corte-1")
    info = rev.get_source_for_preview(pid)
    cache = preview.ProxyCache(tmp / "cache", source_dir=source)
    shown = cache.get_preview(
        info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"]
    )
    with Image.open(shown) as image:
        assert image.size[0] / image.size[1] == pytest.approx(1.5, abs=0.03)
        assert image.getpixel((2, 2))[0] > 200  # the red mark of the top left corner
    _tag, data = cache.read_thumbnail(
        info["source_dir"], info["rel_path"], info["kind"], info["sha256"], info["controls"]
    )
    wide, high = size_of_jpeg(data)
    assert wide / high == pytest.approx(1.5, abs=0.03)
    full = export.render_linear(source / "a.jpg", "jpeg", info["controls"])
    assert full.shape[:2] == (100, 150)


def test_exported_file_has_exactly_the_crop_seen_on_screen(opened):
    rev, _source, tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    rev.autosave_controls(
        pid, {"geometry": {"rotate_deg": 0, "crop": [0.5, 0.5, 1.0, 1.0]}}, key="corte-1"
    )
    approve_if_needed(rev)
    dest = tmp / "saida"
    dest.mkdir()
    export.run_export(rev, dest)
    with Image.open(dest / "a.jpg") as image:
        assert image.size == (150, 100)
        blue = image.getpixel((148, 98))
        assert blue[2] > 200 and blue[0] < 60  # the blue mark of the bottom right corner
    with Image.open(dest / "b.jpg") as image:
        assert image.size == WIDE  # the other photo keeps the whole frame


def test_a_standing_photo_is_cropped_in_the_standing_frame(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    write_marked(source / "p.jpg", orientation=6)  # stored 300x200, shown 200x300
    rev = session.create_session(tmp_path / "db" / "s.sqlite", source, detector=NoFaces())
    try:
        pid = rev.get_state()["photos"][0]["id"]
        rev.autosave_controls(
            pid, {"geometry": {"rotate_deg": 0, "crop": [0.0, 0.0, 1.0, 0.5]}}, key="corte-1"
        )
        approve_if_needed(rev)
        dest = tmp_path / "saida"
        dest.mkdir()
        export.run_export(rev, dest)
        with Image.open(dest / "p.jpg") as image:
            assert image.size == (200, 150)  # upright 200x300, upper half kept
    finally:
        rev.close()


def test_a_recipe_without_geometry_renders_byte_for_byte_as_before(opened):
    rev, source, _tmp = opened
    pid = photo_of(rev.get_state(), "a.jpg")["id"]
    info = rev.get_source_for_preview(pid)
    assert "geometry" not in info["controls"]
    plain = export.render_linear(source / "a.jpg", "jpeg", info["controls"])
    neutral = {**info["controls"], "geometry": {"rotate_deg": 0, "crop": None}}
    same = export.render_linear(source / "a.jpg", "jpeg", neutral)
    assert np.array_equal(plain, same) and plain.shape[:2] == (200, 300)
