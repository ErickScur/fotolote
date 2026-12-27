"""F81/F82/F84 on the server: routes of C9, the fast picture of the screen, memory and turns."""

import io
import json
import os
import socket
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PIL import Image
from test_preview import make_synthetic_jpeg
from test_web import _open_big, request, running_server  # noqa: F401  (fixture)

from fotolote import develop, export, preview, tone, web
from fotolote.develop import encode

# ---------------------------------------------------------------- routes (C9)


def opened(running_server):  # noqa: F811
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    return server, f"{server.base_url}/api/sessions/{sid}", pid


def fetch(url, token, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    req.add_header("X-Fotolote-Token", token)
    req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=20) as got:
        return got.headers, got.read()


def size_of(data):
    with Image.open(io.BytesIO(data)) as image:
        return image.size


TURNED = {"rotate_deg": 3.0, "crop": [0.1, 0.1, 0.9, 0.8]}


@pytest.mark.parametrize("asked", [None, "detalhe"])
def test_base_route_gives_the_linear_picture_already_cut_and_turned(running_server, asked):  # noqa: F811
    server, url, pid = opened(running_server)
    before = set(server.cache_dir.glob("*"))
    body = {"controls": {"geometry": TURNED, "exposure_ev": 1.0}}
    if asked:
        body["tamanho"] = asked
    headers, data = fetch(f"{url}/base/{pid}", server.token, body)
    meta = json.loads(headers["X-Fotolote-Base"])
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["Cache-Control"] == "no-store"
    assert (meta["v"], meta["formato"], meta["ganhos"]) == (1, "rgb16f", [1.0, 1.0, 1.0])
    width, height = meta["largura"], meta["altura"]
    assert len(data) == width * height * 6
    got = np.frombuffer(data, "<f2").reshape(height, width, 3)
    rev = server.get_session(url.rsplit("/", 1)[-1])
    info = rev.get_source_for_preview(pid)
    linear = server.cache._linear_base(
        info["source_dir"] / info["rel_path"],
        "jpeg",
        info["sha256"],
        preview.DETAIL_SIZE if asked else None,
    )
    expected = preview.geometry.apply(linear, TURNED)
    assert np.array_equal(got, expected.astype("<f2"))  # exposure does not enter the base
    assert set(server.cache_dir.glob("*")) == before


@pytest.mark.parametrize(
    "body", [{"tamanho": "grande"}, {"controls": 3}, {"controls": {"geometry": 7}}]
)
def test_base_route_refuses_bad_requests_in_plain_words(running_server, body):  # noqa: F811
    server, url, pid = opened(running_server)
    code, _, data = request(f"{url}/base/{pid}", "POST", server.token, body)
    assert code == 400 and "\\" not in json.loads(data)["erro"]


def test_new_routes_ask_for_the_token(running_server):  # noqa: F811
    server, url, pid = opened(running_server)
    assert request(f"{url}/base/{pid}", "POST", None, {"controls": {}})[0] == 403
    assert request(f"{url}/photos/{pid}/tamanho")[0] == 403
    assert server.cache._bases == {}


@pytest.mark.parametrize("light", [True, False])
def test_preview_post_takes_the_zoom_size(running_server, light):  # noqa: F811
    server, url, pid = opened(running_server)
    body = {"controls": {"exposure_ev": 0.4}, "tamanho": "detalhe"}
    if light:
        body["ultimo_vale"] = True
    code, _, data = request(f"{url}/preview/{pid}", "POST", server.token, body)
    assert code == 200 and max(size_of(data)) == preview.DETAIL_SIZE
    body.pop("tamanho")
    code, _, data = request(f"{url}/preview/{pid}", "POST", server.token, body)
    assert code == 200 and max(size_of(data)) <= 1024
    body["tamanho"] = 2400
    assert request(f"{url}/preview/{pid}", "POST", server.token, body)[0] == 400


def test_size_route_is_the_size_that_will_be_recorded(running_server):  # noqa: F811
    server, url, pid = opened(running_server)
    rev = server.get_session(url.rsplit("/", 1)[-1])

    def asked():
        code, _, data = request(f"{url}/photos/{pid}/tamanho", token=server.token)
        assert code == 200
        return json.loads(data)

    info = rev.get_source_for_preview(pid)
    path = info["source_dir"] / info["rel_path"]
    with Image.open(path) as image:
        width, height = image.size
    assert asked() == {"largura": width, "altura": height}
    assert request(f"{url}/photos/{pid}/controls", "POST", server.token,
                   {"controls": {"geometry": TURNED}})[0] == 200  # fmt: skip
    geo = rev.get_source_for_preview(pid)["controls"]["geometry"]
    shape = preview.geometry.apply(np.zeros((height, width, 3), np.float32), geo).shape
    assert asked() == {"largura": shape[1], "altura": shape[0]}


def test_server_uses_the_listening_socket_it_is_given(tmp_path):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    server = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "c", listener=listener)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert server.server_port == port and server.socket is listener
        assert request(f"{server.base_url}/api/queue", token=server.token)[0] == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
    assert listener.fileno() == -1


def test_server_refuses_a_listener_outside_this_computer(tmp_path):
    with socket.socket() as listener:
        listener.bind(("0.0.0.0", 0))
        listener.listen()
        with pytest.raises(ValueError):
            web.create_server(tmp_path / "s.sqlite", tmp_path / "c", listener=listener)


# ---------------------------------------------------------------- fast picture of the screen


def photo(tmp_path, name="a.jpg", width=800, height=600, level=110):
    source = tmp_path / "origem"
    source.mkdir(exist_ok=True)
    return source, make_synthetic_jpeg(source / name, width, height, rgb=(level, 95, 80))


def spy(monkeypatch, module, name):
    calls, real = [], getattr(module, name)

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


def test_screen_pictures_are_drawn_by_the_fast_calculation(tmp_path, monkeypatch):
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = spy(monkeypatch, preview.rapido, "render")
    args = (source, "a.jpg", "jpeg", sha)
    cache.read_preview(*args, draft=True)
    cache.read_preview(*args)
    cache.read_preview(*args, size=preview.DETAIL_SIZE)
    cache.native_crop(*args, None, 0.5, 0.5, 200, 100)
    assert len(calls) == 4
    cache.point_colour(*args, None, 0.5, 0.5)
    cache.point_light(*args, None, 0.5, 0.5)
    cache.get_thumbnail(*args)
    assert len(calls) == 4  # colour of a point and the stored thumbnail stay exact


def test_a_preview_kept_by_the_exact_calculation_is_never_taken(tmp_path):
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    effective = tone.without_detail(tone.normalize_controls(tone.neutral()))
    parts = [sha, "after", 1024, effective, preview.CALC_VERSION["jpeg"]]
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    old = "fotolote-" + preview.hashlib.sha256(payload).hexdigest()[:32] + ".jpg"
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / old).write_bytes(b"antiga")
    path = cache.get_preview(source, "a.jpg", "jpeg", sha)
    assert path.name != old and (tmp_path / "cache" / old).read_bytes() == b"antiga"


def test_turned_picture_is_kept_until_the_geometry_changes(tmp_path, monkeypatch):
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = spy(monkeypatch, preview.geometry, "apply")

    def draft(geo, ev):
        controls = {**tone.neutral(), "exposure_ev": ev, "geometry": geo}
        data = cache.read_preview(source, "a.jpg", "jpeg", sha, controls=controls, draft=True)[1]
        return size_of(data)

    first = draft(TURNED, 0.1)
    assert draft(TURNED, 0.2) == first and len(calls) == 1
    other = draft({"rotate_deg": 0.0, "crop": [0.0, 0.0, 0.5, 0.5]}, 0.2)
    assert other == (200, 150) != first and len(calls) == 2
    assert len(cache._bases) == 2  # the untouched one and one turned: the older turn left
    assert draft(None, 0.2) == (400, 300) and len(calls) == 2


ADOBE = {"rotate_deg": 0.0, "crop": [0.11, 0.07, 0.83, 0.91]}


def adobe_jpeg(path):
    """8-bit JPEG declared Adobe RGB, lying on its side."""
    rng = np.random.default_rng(4)
    exif = Image.Exif()
    exif[271], exif[272], exif[274] = "NIKON", "D750", 6
    exif[34665] = {34855: 400, 40961: 65535, 40965: {1: "R03", 2: b"0100"}}
    pixels = rng.integers(0, 256, (90, 130, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path, "JPEG", exif=exif, quality=95, subsampling=0)
    return preview.digest(path)


@pytest.mark.parametrize("kind_of", [make_synthetic_jpeg, adobe_jpeg])
@pytest.mark.parametrize("geo", [None, ADOBE])
def test_100_percent_of_a_jpeg_keeps_8_bits_with_the_recorded_numbers(
    tmp_path, monkeypatch, kind_of, geo
):
    source = tmp_path / "origem"
    source.mkdir()
    kind_of(source / "a.jpg")
    sha = preview.digest(source / "a.jpg")
    expected = preview.geometry.apply(export.load_full_linear(source / "a.jpg", "jpeg"), geo)
    calls = spy(monkeypatch, export, "load_full_linear")
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = {**tone.neutral(), "geometry": geo}
    _image, box = cache.native_crop(source, "a.jpg", "jpeg", sha, controls, 0.5, 0.5, 4000, 4000)
    held = cache._native[1]
    assert held.dtype == np.uint8 and not held.flags.writeable and calls == []
    assert np.array_equal(preview.features.linearize8(held), expected)
    assert (box["foto_altura"], box["foto_largura"]) == expected.shape[:2]


def test_100_percent_of_a_turned_photo_is_still_the_recorded_picture(tmp_path):
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = tone.normalize_controls({**tone.neutral(), "exposure_ev": 0.7, "geometry": TURNED})
    image, _box = cache.native_crop(source, "a.jpg", "jpeg", sha, controls, 0.5, 0.5, 4000, 4000)
    whole = export.render_linear(source / "a.jpg", "jpeg", controls)
    assert np.abs(np.asarray(image, int) - np.asarray(encode(whole), int)).max() <= 1
    assert cache._native[1].dtype == np.uint16


# ---------------------------------------------------------------- cold photo


@pytest.mark.parametrize("native", [False, True])
def test_reduced_picture_made_in_bands_is_bit_for_bit_the_same(tmp_path, monkeypatch, native):
    source = tmp_path / "a.jpg"
    rng = np.random.default_rng(1)
    exif = Image.Exif()
    exif[274] = 6
    exif.get_ifd(34665)[40961] = 1
    pixels = rng.integers(0, 256, (1203, 1807, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(source, "JPEG", exif=exif, quality=95)
    side = 1000 if native else 400  # no halving for the first, 4 x 4 blocks for the second
    if native:
        with Image.open(source) as img:
            linear = develop.reduce(img, True, max(img.size), draft=side)
        expected = preview._fit_long_side(linear, side)
    else:
        expected = develop.load_linear(source, "jpeg", side)
    made = []
    real = preview._BANDS.map
    monkeypatch.setattr(preview._BANDS, "map", lambda f, items: made.append(1) or real(f, items))
    got = preview._load_proxy_linear(source, "jpeg", side, native=native)
    assert made and got.dtype == expected.dtype and np.array_equal(got, expected)


# ---------------------------------------------------------------- thumbnails


def test_six_thumbnails_at_a_time_give_the_same_bytes(tmp_path):
    assert preview.THUMB_WORKERS == min(6, os.cpu_count() or 1)
    source = tmp_path / "origem"
    source.mkdir()
    names = [f"f{i}.jpg" for i in range(8)]
    shas = {n: make_synthetic_jpeg(source / n, rgb=(60 + 12 * i, 95, 80))
            for i, n in enumerate(names)}  # fmt: skip
    one, many = preview.ProxyCache(tmp_path / "um"), preview.ProxyCache(tmp_path / "varios")

    def thumb(cache, name):
        return cache.read_thumbnail(source, name, "jpeg", shas[name])

    with ThreadPoolExecutor(8) as pool:
        together = list(pool.map(lambda n: thumb(many, n), names))
    assert together == [thumb(one, n) for n in names]


# ---------------------------------------------------------------- the screen goes first


def test_only_images_and_adjustments_mark_the_screen_as_busy(running_server, monkeypatch):  # noqa: F811
    server, url, pid = opened(running_server)
    marks = spy(monkeypatch, web.vez, "marcar")
    token, base = server.token, server.base_url
    for quiet in (
        url,
        f"{url}/progress",
        f"{url}/overview",
        f"{url}/stacks",
        f"{url}/export",
        f"{url}/photos/{pid}/tamanho",
        f"{base}/api/sessions/latest",
        f"{base}/api/open-jobs/atual",
        f"{base}/api/queue",
        f"{base}/api/presenca",
        f"{base}/api/library",
    ):
        request(quiet, token=token)
    request(f"{base}/api/selection", "POST", token, {"source_dir": "nao_existe"})
    assert marks == []
    for count, (address, method, body) in enumerate(
        (
            (f"{url}/preview/{pid}", "GET", None),
            (f"{url}/preview/{pid}", "POST", {"controls": {}, "ultimo_vale": True}),
            (f"{url}/base/{pid}", "POST", {"controls": {}}),
            (f"{url}/photos/{pid}/recorte", "POST",
             {"x": 0.5, "y": 0.5, "largura": 64, "altura": 64}),
            (f"{url}/photos/{pid}/controls", "POST", {"controls": {"exposure_ev": 0.1}}),
            (f"{url}/photos/{pid}/de-perto", "POST",
             {"x": 0.5, "y": 0.5, "largura": 64, "altura": 64, "referencia": pid}),
        ),
        start=1,
    ):  # fmt: skip
        assert request(address, method, token, body)[0] == 200
        assert len(marks) == count, address


# ---------------------------------------------------------------- memory

GB = 1024**3


@pytest.mark.parametrize(
    "measured, ceiling",
    [
        (None, 192 * 1024**2),
        ((7.8 * GB, 6 * GB), 192 * 1024**2),
        ((16 * GB, 1 * GB), 192 * 1024**2),
        ((16 * GB, 8 * GB), 512 * 1024**2),
        ((64 * GB, 50 * GB), 512 * 1024**2),
    ],
)
def test_ceiling_of_the_pictures_in_memory_follows_the_free_memory(
    tmp_path, monkeypatch, measured, ceiling
):
    monkeypatch.setattr(preview, "_memory", lambda: measured)
    assert preview.ProxyCache(tmp_path / "cache").base_bytes == ceiling


def test_memory_of_this_computer_is_measured_or_unknown():
    got = preview._memory()
    assert got is None or 0 <= got[1] <= got[0]
    assert (got is not None) == (os.name == "nt")


def test_low_free_memory_brings_back_the_usual_limits(tmp_path, monkeypatch):
    free = [8 * GB]
    monkeypatch.setattr(preview, "_memory", lambda: (16 * GB, free[0]))
    monkeypatch.setattr(preview, "MEMORY_SECONDS", 0)
    monkeypatch.setattr(preview, "BASE_MAX_BYTES", 2 * 400 * 300 * 12)  # two screen pictures
    cache = preview.ProxyCache(tmp_path / "cache")
    shas = {}
    for level, n in enumerate(("a.jpg", "b.jpg", "c.jpg")):
        source, shas[n] = photo(tmp_path, n, level=60 + 30 * level)
        cache.get_preview(source, n, "jpeg", shas[n])
    cache.native_crop(source, "a.jpg", "jpeg", shas["a.jpg"], None, 0.5, 0.5, 64, 64)
    assert len(cache._bases) == 3
    files = sorted((tmp_path / "cache").iterdir())
    free[0] = 1 * GB
    source, sha = photo(tmp_path, "d.jpg", level=200)
    cache.read_preview(source, "d.jpg", "jpeg", sha, draft=True)
    assert [key[0] for key in cache._bases] == [shas["c.jpg"], sha]
    assert cache._native is not None
    assert sorted((tmp_path / "cache").iterdir()) == files


def test_zoom_pictures_leave_before_the_screen_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_memory", lambda: None)
    cache = preview.ProxyCache(tmp_path / "cache")
    cache.base_bytes = 3 * 800 * 600 * 12 + 2 * 1600 * 1200 * 12
    shas = []
    for n in range(3):  # the open photo and its neighbours, then the zoom on each
        source, sha = photo(tmp_path, f"{n}.jpg", 1600, 1200, level=60 + 30 * n)
        cache.max_size = 800
        cache.read_preview(source, f"{n}.jpg", "jpeg", sha, draft=True)
        shas.append(sha)
    for n, sha in enumerate(shas):
        cache.read_preview(source, f"{n}.jpg", "jpeg", sha, size=2400, draft=True)
    screen = [key[0] for key in cache._bases if not key[3]]
    detail = [key[0] for key in cache._bases if key[3]]
    assert screen == shas and detail == shas[1:]


def test_neighbour_with_a_preview_on_disk_gets_its_base_when_the_screen_is_quiet(
    tmp_path, monkeypatch
):
    source, sha = photo(tmp_path)
    preview.ProxyCache(tmp_path / "cache").get_preview(source, "a.jpg", "jpeg", sha)
    busy, done = threading.Event(), threading.Event()
    busy.set()

    def quiet(parar, segundos=1.0, teto=None):
        while busy.is_set() and not parar():
            done.wait(0.01)

    monkeypatch.setattr(preview.vez, "esperar", quiet)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = spy(monkeypatch, preview, "_load_proxy_linear")
    try:
        cache.read_preview(source, "a.jpg", "jpeg", sha, prepare=True)
        done.wait(0.2)
        assert calls == [] and cache._bases == {}
        busy.clear()
        for _ in range(300):
            if cache._bases:
                break
            done.wait(0.01)
        assert len(cache._bases) == 1 and len(calls) == 1
    finally:
        cache.close()


def test_little_free_memory_still_decodes_each_size_of_the_open_photo_once(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_memory", lambda: (16 * GB, 1.5 * GB))
    source, sha = photo(tmp_path, width=3000, height=2000)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = spy(monkeypatch, preview, "_load_proxy_linear")
    args = (source, "a.jpg", "jpeg", sha)
    cache.read_preview(*args)  # open
    cache.read_preview(*args, size=preview.DETAIL_SIZE)  # zoom
    for ev in (0.1, 0.2, 0.3):
        for size in (None, preview.DETAIL_SIZE):
            cache.read_preview(*args, controls={"exposure_ev": ev}, size=size, draft=True)
    assert [call[2] for call in calls] == [1024, preview.DETAIL_SIZE]


def test_pictures_of_other_photos_leave_before_those_of_the_open_one(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_memory", lambda: None)
    cache = preview.ProxyCache(tmp_path / "cache")
    cache.max_size = 800
    screen, turned, zoom = 800 * 600 * 12, 400 * 300 * 12, 1600 * 1200 * 12
    cache.base_bytes = screen + turned + zoom + screen // 2
    shas = []
    for n in range(3):
        source, sha = photo(tmp_path, f"{n}.jpg", 1600, 1200, level=60 + 30 * n)
        shas.append(sha)
    half = {**tone.neutral(), "geometry": {"crop": [0.0, 0.0, 0.5, 0.5]}}
    open_one = (source, "0.jpg", "jpeg", shas[0])
    cache.read_preview(*open_one, draft=True)
    cache.read_preview(*open_one, controls=half, draft=True)
    cache.read_preview(*open_one, size=2400, draft=True)
    for n in (1, 2):  # the neighbours asked ahead by the screen
        cache.read_preview(source, f"{n}.jpg", "jpeg", shas[n])
    kept = [(key[0] == shas[0], key[3]) for key in cache._bases]
    assert kept.count((True, False)) == 2 and kept.count((True, True)) == 1


def test_free_memory_is_not_measured_at_every_draft(tmp_path, monkeypatch):
    reads = []
    monkeypatch.setattr(preview, "_memory", lambda: reads.append(1) or (16 * GB, 8 * GB))
    source, sha = photo(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    for n in range(5):
        controls = {"geometry": {"rotate_deg": float(n), "crop": [0.1, 0.1, 0.9, 0.9]}}
        cache.read_preview(source, "a.jpg", "jpeg", sha, controls=controls, draft=True)
    assert len(reads) == 1


# ---------------------------------------------------------------- after review


def replaced_original(running_server):  # noqa: F811
    """A photo with its base already in memory, and another file put in its place."""
    server, url, pid = opened(running_server)
    assert request(f"{url}/base/{pid}", "POST", server.token, {"controls": {}})[0] == 200
    info = server.get_session(url.rsplit("/", 1)[-1]).get_source_for_preview(pid)
    path = info["source_dir"] / info["rel_path"]
    return server, url, pid, path


def test_base_of_a_replaced_original_is_refused(running_server):  # noqa: F811
    server, url, pid, path = replaced_original(running_server)
    make_synthetic_jpeg(path, 640, 480, rgb=(10, 200, 30))
    code, _, data = request(f"{url}/base/{pid}", "POST", server.token, {"controls": {}})
    assert code == 400 and json.loads(data)["erro"] == preview.CHANGED_TEXT


def test_size_of_a_replaced_original_is_refused(running_server):  # noqa: F811
    server, url, pid, path = replaced_original(running_server)
    make_synthetic_jpeg(path, 640, 480, rgb=(10, 200, 30))
    code, _, data = request(f"{url}/photos/{pid}/tamanho", token=server.token)
    assert code == 400 and json.loads(data)["erro"] == preview.CHANGED_TEXT


def test_closing_the_server_stops_the_bases_waiting_to_be_made(tmp_path, monkeypatch):
    source, sha = photo(tmp_path)
    server = web.create_server(tmp_path / "db" / "s.sqlite", tmp_path / "cache")
    calls = spy(monkeypatch, preview, "_load_proxy_linear")
    web.vez.marcar()  # the screen is busy: the base waits
    server.cache._prepare(source / "a.jpg", "jpeg", sha, None)
    waiting = server.cache._preparer
    server.server_close()
    waiting.join(5)
    assert not waiting.is_alive() and calls == []


def test_turned_copies_count_in_the_limit_of_pictures(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "_memory", lambda: (16 * GB, 1 * GB))
    cache = preview.ProxyCache(tmp_path / "cache")
    for n in range(9):
        source, sha = photo(tmp_path, f"{n}.jpg", level=40 + 12 * n)
        controls = {"geometry": TURNED}
        cache.read_preview(source, f"{n}.jpg", "jpeg", sha, controls=controls, draft=True)
    assert len(cache._bases) <= preview.BASE_ENTRIES
