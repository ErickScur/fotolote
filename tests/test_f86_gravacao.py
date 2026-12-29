"""F86: gravar mais rápido com os mesmos bytes, e a tela tem a vez."""

import errno
import threading
import time

import numpy as np
import pytest
from PIL import Image
from test_export import NoFaces, _close_sessions, build, listing  # noqa: F401

from fotolote import detail, develop, export, tone, vez

ADOBE = np.array([[0.7152, 0.2848, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0412, 0.9588]], dtype=np.float32)


@pytest.fixture(autouse=True)
def quiet_screen(monkeypatch):
    monkeypatch.setattr(vez, "_last", None)


# ------------------------------------------------------ cópia congelada das contas de antes


def old_linear(path):
    with Image.open(path) as image:
        x = np.asarray(image.convert("RGB"), dtype=np.float32) / np.float32(255)
    low, high = x / 12.92, ((x + 0.055) / 1.055) ** 2.4
    return np.where(x <= 0.04045, low, high).astype(np.float32)


def old_render(path, kind, controls):
    linear = export.geometry.apply(old_linear(path), controls.get("geometry"))
    return tone.apply(linear, controls)


def old_to_image(linear, color_space):
    x = np.clip(np.asarray(linear, dtype=np.float32), 0.0, 1.0)
    if color_space == "srgb":
        x = np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)
        icc = export.srgb_profile()
    else:
        x = np.clip(x @ ADOBE.T, 0.0, 1.0) ** (1 / (563 / 256))
        icc = export.adobe_rgb_profile()
    return Image.fromarray(np.rint(x * 255).astype(np.uint8), "RGB"), icc


def manual(family, **values):
    return tone.normalize_detail_family(family, values)


def recipe(**changes):
    return {**tone.neutral(), "exposure_ev": 0.4, **changes}


CASES = {
    "auto": recipe(denoise=0.3, sharpen=0.6, shadows=0.2),
    "ruido": recipe(denoise=0.8),
    "nitidez": recipe(sharpen=1.2),
    "sem_filtro": recipe(),
    "vibracao": recipe(sharpen=0.5, vibrance=0.6),
    "pb": recipe(denoise=0.5, bw=True),
    "detalhe": recipe(denoise=0.5, vibrance=0.4, detail={"sharpen": manual("sharpen", amount=0.5)}),
    "detalhe_vib_neg": recipe(vibrance=-0.5, detail={"sharpen": manual("sharpen", amount=0.5)}),
    "detalhe_pb": recipe(bw=True, detail={"luma": manual("luma", amount=0.5)}),
    "corte": recipe(sharpen=0.6, geometry={"rotate_deg": 0, "crop": [0.1, 0.2, 0.8, 0.9]}),
    "giro": recipe(denoise=0.4, geometry={"rotate_deg": 3.0, "crop": None}),
}


def noisy(path, width=160, height=701):
    rng = np.random.default_rng(height)
    ys, xs = np.mgrid[0:height, 0:width]
    base = 60 + ((xs // 3 + ys // 2) % 2) * 110 + (ys % 7) * 5
    pixels = np.stack([base, base[::-1], base[:, ::-1]], axis=-1)
    pixels = np.clip(pixels + rng.integers(-30, 31, pixels.shape), 0, 255).astype(np.uint8)
    exif = Image.Exif()
    exif.get_ifd(34665).update({40961: 1})
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=95, subsampling=0)
    return path


@pytest.fixture
def big_paths(monkeypatch):
    """A foto pequena do teste percorre os caminhos da foto grande."""
    monkeypatch.setattr(export, "STRIP_MIN_PIXELS", 1)
    monkeypatch.setattr(develop, "ENCODE_MIN_PIXELS", 1)


# ------------------------------------------------------------------------------ mesmos bytes


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("color_space", export.COLOR_SPACES)
def test_bytes_are_those_of_the_frozen_old_calculation(
    tmp_path, monkeypatch, big_paths, name, color_space
):
    path = noisy(tmp_path / "a.jpg")
    new = export.encode_jpeg(
        export.render_linear(path, "jpeg", CASES[name]), "pen_drive", color_space, None, "", ""
    )
    monkeypatch.setattr(export, "_to_image", old_to_image)
    old = export.encode_jpeg(
        old_render(path, "jpeg", CASES[name]), "pen_drive", color_space, None, "", ""
    )
    assert new == old


@pytest.mark.parametrize("color_space", export.COLOR_SPACES)
def test_eight_bits_at_every_step_of_the_curve(color_space):
    steps = np.arange(256, dtype=np.float32) / 255
    if color_space == "srgb":
        near = np.where(steps <= 0.04045, steps / 12.92, ((steps + 0.055) / 1.055) ** 2.4)
    else:
        near = steps ** np.float32(563 / 256)
    half = (np.arange(255) + 0.5) / 255
    near = np.concatenate([near, half ** (563 / 256)]).astype(np.float32)
    values = np.concatenate(
        [np.nextafter(near, -1), near, np.nextafter(near, 2), [-1.0, -0.0, 2.0, np.nan]]
    ).astype(np.float32)
    rng = np.random.default_rng(1)
    values = np.concatenate([values, rng.random(3 * 300 * 40 - values.size, np.float32)])
    grey = np.repeat(values[: 3 * 100 * 40].reshape(-1, 1), 3, axis=1).reshape(-1, 40, 3)
    for picture in (values.reshape(-1, 40, 3), grey):
        with np.errstate(invalid="ignore"):
            expected = np.asarray(old_to_image(picture, color_space)[0])
        assert np.array_equal(np.asarray(export._to_image(picture, color_space)[0]), expected)


def test_linearizing_goes_through_one_table_call(tmp_path, monkeypatch):
    path = noisy(tmp_path / "a.jpg")
    calls = []
    real = export.cv2.LUT
    monkeypatch.setattr(export.cv2, "LUT", lambda *a: calls.append(1) or real(*a))
    linear = export.load_full_linear(path, "jpeg")
    assert calls and linear.dtype == np.float32
    assert np.array_equal(linear, old_linear(path))


# ------------------------------------------------------------------------------------ faixas


def reach(controls):
    """Farthest row that one changed pixel moves in `tone.apply`: what the filters really do."""
    rng = np.random.default_rng(7)
    picture = (0.3 + 0.01 * rng.random((81, 21, 3))).astype(np.float32)
    touched = picture.copy()
    touched[40, 10] = (0.55, 0.3, 0.3)
    changed = tone.apply(touched, controls) != tone.apply(picture, controls)
    rows = np.nonzero(changed.any(axis=(1, 2)))[0]
    return int(max(40 - rows.min(), rows.max() - 40))


@pytest.mark.parametrize("denoise,sharpen", [(0.8, 0), (0, 1.2), (0.8, 1.2), (0, 0)])
def test_the_margin_is_exactly_the_reach_of_the_filters(denoise, sharpen):
    # one filter after the other adds up; both at once, the far tail is below float32
    each = [recipe(denoise=denoise), recipe(sharpen=sharpen)]
    assert export._margin(recipe(denoise=denoise, sharpen=sharpen)) == sum(map(reach, each))


def spy_rows(monkeypatch, name):
    rows = []
    real = getattr(tone, name)

    def spy(linear, controls):
        rows.append(linear.shape[0])
        return real(linear, controls)

    monkeypatch.setattr(tone, name, spy)
    return rows


def test_strips_carry_only_the_margin_of_the_filters(tmp_path, monkeypatch):
    path = noisy(tmp_path / "a.jpg")
    rows = spy_rows(monkeypatch, "apply")
    export.render_linear(path, "jpeg", recipe(sharpen=1.0))
    assert max(rows) <= export.STRIP_ROWS + 2 * detail.AUTO_SHARPEN_REACH


def test_the_writing_runs_up_to_six_strips():
    assert export.STRIPS == max(1, min(6, export.os.cpu_count() or 1))


def test_manual_detail_tones_in_strips(tmp_path, monkeypatch, big_paths):
    path = noisy(tmp_path / "a.jpg")
    rows = spy_rows(monkeypatch, "_toned")
    export.render_linear(path, "jpeg", CASES["detalhe"])
    assert len(rows) > 1 and max(rows) <= export.STRIP_ROWS
    assert detail.WORKERS == max(1, min(4, export.os.cpu_count() or 1))


def test_eight_bits_use_the_queue_of_the_writing(tmp_path, monkeypatch, big_paths):
    pools = []
    real = develop.encode

    def spy(linear, pool=None):
        pools.append(pool)
        return real(linear, pool=pool)

    monkeypatch.setattr(develop, "encode", spy)
    export._to_image(np.zeros((600, 8, 3), np.float32), "srgb")
    assert pools and pools[0] is not None and pools[0] is not develop._ENCODE_POOL


# ------------------------------------------------------------------------ caminho real e 8 bits


def lines(tmp_path, *entries):
    return [
        {"dest": tmp_path / name, "profile": profile, "color_space": space}
        for name, profile, space in entries
    ]


TWO = (("pen", "pen_drive", "srgb"), ("banlek", "banlek", "srgb"))


def files(tmp_path, names):
    return {
        f"{folder}/{name}": (tmp_path / folder / name).read_bytes()
        for folder in names
        for name in listing(tmp_path / folder)
    }


def test_two_destinations_of_one_space_share_the_eight_bits(tmp_path, monkeypatch):
    rev, _source, _dest = build(tmp_path, names=("a.jpg", "b.jpg"))
    calls = []
    real = develop.encode
    monkeypatch.setattr(develop, "encode", lambda x, pool=None: calls.append(1) or real(x, pool))
    result = export.run_export_multi(rev, lines(tmp_path, *TWO))
    assert result["state"] == "concluida" and len(calls) == 2


def test_real_path_writes_the_bytes_of_before(tmp_path, monkeypatch, big_paths):
    """Prova, two spaces and two destinations: nothing shared may leak between them."""
    everything = (*TWO, ("prova", "prova", "srgb"), ("adobe", "pen_drive", "adobe_rgb"))
    names = [entry[0] for entry in everything]
    new_root, old_root = tmp_path / "novo", tmp_path / "velho"
    for root, render in ((new_root, None), (old_root, old_render)):
        rev, _source, _dest = build(root, names=("a.jpg", "b.jpg"))
        if render:
            monkeypatch.setattr(export, "_to_image", old_to_image)
        entries = list(everything)
        result = export.run_export_multi(rev, lines(root, *entries), creator="Ana", render=render)
        assert result["state"] == "concluida"
    assert files(new_root, names) == files(old_root, names)


@pytest.mark.parametrize("broken", ["queda", "disco"])
def test_interrupted_run_resumes_without_loss_or_leftover(tmp_path, monkeypatch, broken):
    rev, _source, _dest = build(tmp_path)
    real = export._write_temp
    seen = []

    def fail(path, data):
        seen.append(1)
        if len(seen) == 3:
            if broken == "queda":
                raise KeyboardInterrupt
            raise OSError(errno.ENOSPC, "cheio")
        return real(path, data)

    monkeypatch.setattr(export, "_write_temp", fail)
    destinations = lines(tmp_path, *TWO)
    if broken == "queda":
        with pytest.raises(KeyboardInterrupt):
            export.run_export_multi(rev, destinations)
        export.run_export_multi(rev, destinations)
    else:
        assert export.run_export_multi(rev, destinations)["state"] == "pausada"
        export.run_export_multi(rev, destinations)
    for folder in ("pen", "banlek"):
        assert listing(tmp_path / folder) == ["a.jpg", "b.jpg", "c.jpg"]


# --------------------------------------------------------------------------- a tela tem a vez


class Busy:
    """The screen never stops asking; counts the strips of the writing running side by side."""

    def __init__(self, monkeypatch, budget):
        monkeypatch.setattr(vez, "ativa", lambda segundos=1.0: True)
        monkeypatch.setattr(export, "SCREEN_WAIT_SECONDS", budget)
        self.now = self.most = 0
        self.lock = threading.Lock()
        self.first = None
        real = tone.apply

        def apply(linear, controls):
            with self.lock:
                self.first = self.first or time.monotonic()
                self.now += 1
                self.most = max(self.most, self.now)
            time.sleep(0.02)
            try:
                return real(linear, controls)
            finally:
                with self.lock:
                    self.now -= 1

        monkeypatch.setattr(tone, "apply", apply)


def tall(tmp_path, count=1):
    rev, source, dest = build(tmp_path, names=[f"{i}.jpg" for i in range(count)], size=(64, 1600))
    return rev, source, dest


def test_screen_in_use_waits_once_per_photo_then_goes_with_two_strips(tmp_path, monkeypatch):
    rev, _source, _dest = tall(tmp_path, 2)
    busy = Busy(monkeypatch, 0.4)
    began = time.monotonic()
    result = export.run_export_multi(rev, lines(tmp_path, *TWO))
    spent = time.monotonic() - began
    assert result["state"] == "concluida" and listing(tmp_path / "pen") == ["0.jpg", "1.jpg"]
    assert busy.first - began >= 0.4  # nothing is filtered before the screen's turn
    assert busy.most == 2
    assert 0.8 <= spent < 6  # once per photo, not once per strip


def test_manual_detail_runs_two_tiles_while_the_screen_is_in_use(monkeypatch, big_paths):
    Busy(monkeypatch, 0)
    lock, now, most = threading.Lock(), [0], [0]
    real = detail._sharpen

    def sharpen(*args):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
        time.sleep(0.02)
        try:
            return real(*args)
        finally:
            with lock:
                now[0] -= 1

    monkeypatch.setattr(detail, "_sharpen", sharpen)
    picture = np.full((1600, 64, 3), 0.3, np.float32)
    with export._photo_turn(None):
        export._apply_strips(picture, CASES["detalhe"])
    assert most[0] == min(2, detail.WORKERS)


def test_quiet_screen_costs_no_wait(tmp_path, monkeypatch):
    rev, _source, _dest = tall(tmp_path)
    monkeypatch.setattr(export, "SCREEN_WAIT_SECONDS", 30)
    began = time.monotonic()
    export.run_export(rev, tmp_path / "destino")
    assert time.monotonic() - began < 10


@pytest.mark.parametrize("request_stop", ["pause", "cancel"])
@pytest.mark.parametrize("runner", ["multi", "single"])
def test_pause_and_cancel_are_heard_during_the_wait(tmp_path, monkeypatch, request_stop, runner):
    rev, _source, _dest = tall(tmp_path, 2)
    Busy(monkeypatch, 30)
    control = export.ExportControl()
    real, asked = vez.esperar, []

    def waiting(*args, **kwargs):  # the request comes during the wait, however slow the machine
        if not asked:
            asked.append(threading.Timer(0.2, getattr(control, request_stop)))
            asked[0].start()
        return real(*args, **kwargs)

    monkeypatch.setattr(vez, "esperar", waiting)
    began = time.monotonic()
    if runner == "multi":
        result = export.run_export_multi(rev, lines(tmp_path, *TWO), control=control)
        folder = tmp_path / "pen"
    else:
        folder = tmp_path / "destino"
        result = export.run_export(rev, folder, control=control)
    assert time.monotonic() - began < 8
    assert result["state"] == {"pause": "pausada", "cancel": "cancelada"}[request_stop]
    assert listing(folder) == ["0.jpg"]  # the photo in flight is finished, as before
