import hashlib
import os
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from fotolote import preview, tone
from photoqa.core import inspect as qa_inspect


def make_synthetic_jpeg(path, width=800, height=600, rgb=(110, 95, 80)):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "D750"
    sub = exif.get_ifd(34665)
    sub.update({36867: "2026:05:10 14:20:00", 34855: 400, 40961: 1})
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    pixels[:] = rgb
    pixels[:, width // 2 :] = np.clip(np.asarray(rgb) + 40, 0, 255)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94, subsampling=0)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_proxy_cache_refuses_cache_inside_source_or_symlinks(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    digest = make_synthetic_jpeg(source / "foto1.jpg", width=160, height=120)

    # Cache inside source_dir
    with pytest.raises(ValueError):
        preview.ProxyCache(source / "cache_interno", source_dir=source)

    inside_cache = preview.ProxyCache(source / "subcache")
    with pytest.raises(ValueError):
        inside_cache.get_preview(source, "foto1.jpg", "jpeg", digest, variant="before")

    # Symlinked cache directory
    real_cache = tmp_path / "real_cache"
    real_cache.mkdir()
    link_cache = tmp_path / "link_cache"
    link_cache.symlink_to(real_cache)
    with pytest.raises(ValueError):
        preview.ProxyCache(link_cache, source_dir=source)

    # Symlinked source directory
    link_source = tmp_path / "link_origem"
    link_source.symlink_to(source)
    valid_cache = preview.ProxyCache(tmp_path / "cache_ok")
    with pytest.raises(ValueError):
        valid_cache.get_preview(link_source, "foto1.jpg", "jpeg", digest, variant="before")


def test_proxy_cache_renders_half_res_srgb_icc_and_keeps_source_hash_intact(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    photo = source / "cena.jpg"
    original_sha = make_synthetic_jpeg(photo, width=800, height=600, rgb=(140, 100, 70))
    original_mtime = photo.stat().st_mtime_ns

    cache = preview.ProxyCache(tmp_path / "proxies", max_size=1024)
    before_path = cache.get_preview(source, "cena.jpg", "jpeg", original_sha, variant="before")
    after_controls = {
        **tone.neutral(),
        "exposure_ev": 0.6,
        "temperature": 0.5,
        "whites": 0.2,
        "blacks": -0.1,
    }
    after_path = cache.get_preview(
        source, "cena.jpg", "jpeg", original_sha, controls=after_controls, variant="after"
    )
    bw_path = cache.get_preview(
        source,
        "cena.jpg",
        "jpeg",
        original_sha,
        controls={**after_controls, "bw": True},
        variant="after",
    )

    assert before_path != after_path != bw_path
    for rendered in (before_path, after_path, bw_path):
        info = qa_inspect(rendered)
        assert info["icc_valid"] is True
        assert info["orientation_applied"] is True
        assert info["mode"] == "RGB"
        # Half resolution of 800x600 -> 400x300 (<= 1024)
        assert (info["width"], info["height"]) == (400, 300)

    with Image.open(bw_path) as bw_img:
        arr = np.asarray(bw_img)
        assert np.allclose(arr[..., 0], arr[..., 1], atol=2)
        assert np.allclose(arr[..., 1], arr[..., 2], atol=2)

    # Original source file untouched
    assert hashlib.sha256(photo.read_bytes()).hexdigest() == original_sha
    assert photo.stat().st_mtime_ns == original_mtime


def test_proxy_cache_hit_reuses_file_without_recomputing(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "foto.jpg", width=320, height=240)

    cache = preview.ProxyCache(tmp_path / "proxies")
    controls = {**tone.neutral(), "exposure_ev": 0.4}
    first = cache.get_preview(source, "foto.jpg", "jpeg", sha, controls=controls, variant="after")
    assert cache.stats()["misses"] == 1
    assert cache.stats()["hits"] == 0

    def fail_if_recomputed(*args, **kwargs):
        raise AssertionError("Não deveria decodificar novamente em cache hit")

    monkeypatch.setattr(preview, "load_linear", fail_if_recomputed, raising=False)
    monkeypatch.setattr("fotolote.develop.load_linear", fail_if_recomputed)

    second = cache.get_preview(source, "foto.jpg", "jpeg", sha, controls=controls, variant="after")
    assert second == first
    assert cache.stats()["hits"] == 1
    assert cache.stats()["misses"] == 1


def test_proxy_cache_enforces_max_bytes_with_lru_eviction(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    shas = {}
    for idx in range(6):
        name = f"img_{idx}.jpg"
        shas[name] = make_synthetic_jpeg(
            source / name, width=600, height=400, rgb=(40 + idx * 30, 80, 120)
        )

    probe_cache = preview.ProxyCache(tmp_path / "probe")
    one_file = probe_cache.get_preview(source, "img_0.jpg", "jpeg", shas["img_0.jpg"])
    single_size = one_file.stat().st_size
    budget = single_size * 3 + 256

    cache = preview.ProxyCache(tmp_path / "bounded", max_bytes=budget)
    paths = []
    for idx in range(6):
        name = f"img_{idx}.jpg"
        p = cache.get_preview(
            source,
            name,
            "jpeg",
            shas[name],
            controls={**tone.neutral(), "exposure_ev": idx * 0.1},
            variant="after",
        )
        paths.append(p)
        # Touch img_1 on iteration 2 so it becomes more recent than img_2
        if idx == 2:
            cache.get_preview(
                source,
                "img_1.jpg",
                "jpeg",
                shas["img_1.jpg"],
                controls={**tone.neutral(), "exposure_ev": 0.1},
                variant="after",
            )
        total_disk = sum(f.stat().st_size for f in (tmp_path / "bounded").glob("*.jpg"))
        assert total_disk <= budget

    assert cache.stats()["bytes"] <= budget
    assert not paths[0].exists()
    assert paths[-1].exists()

    # Reopening ProxyCache on existing folder seeds existing entries and stats
    reopened = preview.ProxyCache(tmp_path / "bounded", max_bytes=budget)
    assert reopened.stats()["entries"] >= 1


def test_proxy_cache_validation_and_source_tamper_guards(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    photo = source / "foto.jpg"
    sha = make_synthetic_jpeg(photo, width=160, height=120)

    with pytest.raises(ValueError):
        preview.ProxyCache(tmp_path / "c1", max_bytes=0)
    with pytest.raises(ValueError):
        preview.ProxyCache(tmp_path / "c2", max_size=16)

    cache = preview.ProxyCache(tmp_path / "c_ok")
    assert cache.stats() == {"hits": 0, "misses": 0, "bytes": 0, "entries": 0}
    with pytest.raises(ValueError):
        cache.get_preview(source, "foto.jpg", "jpeg", sha, variant="invalida")
    with pytest.raises(ValueError):
        cache.get_preview(source, "../fora.jpg", "jpeg", sha, variant="before")

    # Tampered source hash refused
    with pytest.raises(ValueError):
        cache.get_preview(source, "foto.jpg", "jpeg", "00" * 32, variant="before")


def test_proxy_cache_nef_opens_rawpy_once_with_half_size(tmp_path, monkeypatch):
    source = tmp_path / "origem_nef"
    source.mkdir()
    nef_file = source / "DSC_0001.nef"
    nef_file.write_bytes(b"synthetic-nef-payload")
    nef_sha = hashlib.sha256(nef_file.read_bytes()).hexdigest()

    raw = MagicMock()
    raw.__enter__.return_value = raw
    raw.sizes.raw_height, raw.sizes.raw_width = 400, 600
    raw.postprocess.return_value = np.full((200, 300, 3), 30000, dtype=np.uint16)
    imread_mock = MagicMock(return_value=raw)
    monkeypatch.setattr("fotolote.preview.rawpy.imread", imread_mock)
    monkeypatch.setattr("fotolote.develop.rawpy.imread", imread_mock)

    cache = preview.ProxyCache(tmp_path / "cache_nef", max_size=1024)
    rendered = cache.get_preview(source, "DSC_0001.nef", "nef", nef_sha, variant="after")
    assert imread_mock.call_count == 1
    assert raw.postprocess.call_args.kwargs.get("half_size") is True
    assert qa_inspect(rendered)["icc_valid"] is True


def test_proxy_cache_tiny_budget_keeps_returned_file_symlink_target_and_exif_orientation(tmp_path):
    source = tmp_path / "origem_extra"
    source.mkdir()

    # EXIF Orientation=6 (200x100 encoded -> 100x200 upright, half-res -> 64x128 or 50x100 upright)
    rot_path = source / "vertical.jpg"
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON", "D750"
    exif[274] = 6
    exif.get_ifd(34665)[40961] = 1
    pixels = np.full((100, 200, 3), 125, dtype=np.uint8)
    pixels[:30, :] = (200, 120, 80)
    Image.fromarray(pixels, "RGB").save(rot_path, "JPEG", exif=exif, quality=94)
    rot_sha = hashlib.sha256(rot_path.read_bytes()).hexdigest()

    # Tiny budget (max_bytes=100) must NOT delete the just-rendered file before caller reads it
    tiny_cache = preview.ProxyCache(tmp_path / "tiny_cache", max_bytes=100)
    out = tiny_cache.get_preview(source, "vertical.jpg", "jpeg", rot_sha, variant="before")
    assert out.exists()
    info = qa_inspect(out)
    assert info["icc_valid"] is True
    assert info["orientation_applied"] is True
    assert info["height"] > info["width"]

    # Pre-existing symlink at target cache file must raise ValueError
    victim = tmp_path / "victim.jpg"
    victim.write_bytes(b"do-not-touch")
    sym_cache_dir = tmp_path / "sym_cache"
    sym_cache_dir.mkdir()
    sym_cache = preview.ProxyCache(sym_cache_dir)
    key = sym_cache._cache_key(rot_sha, "rapido1:before", tone.normalize_controls(tone.neutral()))
    (sym_cache_dir / f"{key}.jpg").symlink_to(victim)
    with pytest.raises(ValueError):
        sym_cache.get_preview(source, "vertical.jpg", "jpeg", rot_sha, variant="before")
    assert victim.read_bytes() == b"do-not-touch"


def test_proxy_cache_init_ignores_broken_symlink_in_cache_dir(tmp_path):
    cache_dir = tmp_path / "cache_com_link_quebrado"
    cache_dir.mkdir()
    broken = cache_dir / "quebrado.jpg"
    broken.symlink_to(tmp_path / "alvo_inexistente.jpg")

    cache = preview.ProxyCache(cache_dir)
    assert cache.stats()["entries"] == 0


def test_eviction_preserves_unrelated_jpegs_even_after_restart(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "foto.jpg", 160, 120)
    directory = tmp_path / "cache"
    directory.mkdir()
    unrelated = [directory / name for name in ("ensaio.jpg", "a" * 32 + ".jpg", "fotolote-x.jpg")]
    for photo in unrelated:
        make_synthetic_jpeg(photo, 80, 60)
    originals = {photo: photo.read_bytes() for photo in unrelated}

    cache = preview.ProxyCache(directory, max_bytes=1)
    first = cache.get_preview(source, "foto.jpg", "jpeg", sha, variant="before")
    restarted = preview.ProxyCache(directory, max_bytes=1)
    current = restarted.get_preview(source, "foto.jpg", "jpeg", sha, variant="after")

    assert all(photo.exists() and photo.read_bytes() == data for photo, data in originals.items())
    assert not first.exists()
    assert restarted.stats()["entries"] == 1
    assert restarted.stats()["bytes"] == current.stat().st_size


def test_validate_outside_source_compares_real_identity_on_case_insensitive_volumes(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    if not (tmp_path / "ORIGEM").exists():
        pytest.skip("volume sensível a caixa")
    with pytest.raises(ValueError):
        preview.validate_outside_source(tmp_path / "ORIGEM" / "saida", source)
    with pytest.raises(ValueError):
        preview.validate_outside_source(tmp_path / "ORIGEM", source)
    with pytest.raises(ValueError):
        preview.validate_outside_source(Path(str(tmp_path).upper()), source)
    other = tmp_path / "outra"
    other.mkdir()
    assert preview.validate_outside_source(tmp_path / "OUTRA" / "saida", source)


def _geo(rotate=3.0, crop=None):
    return {"rotate_deg": rotate, "crop": crop, "origem": "manual"}


def test_preview_with_geometry_has_the_crop_size_and_no_empty_border(tmp_path):
    from fotolote import geometry

    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "clara.jpg", width=800, height=600, rgb=(235, 235, 235))
    cache = preview.ProxyCache(tmp_path / "cache")
    plain = cache.get_preview(source, "clara.jpg", "jpeg", sha, controls=tone.neutral())
    with Image.open(plain) as image:
        full = image.size
    controls = {**tone.neutral(), "geometry": _geo(4.0)}
    path = cache.get_preview(source, "clara.jpg", "jpeg", sha, controls=controls)
    crop = geometry.fit_crop(full[0], full[1], 4.0, None)
    expected = (round(crop[2] * full[0]) - round(crop[0] * full[0]),
                round(crop[3] * full[1]) - round(crop[1] * full[1]))  # fmt: skip
    with Image.open(path) as image:
        assert abs(image.size[0] - expected[0]) <= 1 and abs(image.size[1] - expected[1]) <= 1
        assert image.size[0] < full[0] and image.size[1] < full[1]
        assert np.asarray(image).min() >= 200  # no black corner from the turn
    assert path != plain


def test_preview_before_variant_ignores_geometry_and_key_changes_with_it(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "c.jpg", width=800, height=600)
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = {**tone.neutral(), "geometry": _geo(2.0)}
    before_plain = cache.get_preview(source, "c.jpg", "jpeg", sha, variant="before")
    before_geo = cache.get_preview(
        source, "c.jpg", "jpeg", sha, controls=controls, variant="before"
    )
    assert before_plain == before_geo
    with Image.open(before_geo) as image:
        assert image.size == (400, 300)
    one = cache.get_preview(source, "c.jpg", "jpeg", sha, controls=controls)
    other = cache.get_preview(
        source, "c.jpg", "jpeg", sha, controls={**tone.neutral(), "geometry": _geo(2.5)}
    )
    assert one != other


def test_preview_without_geometry_is_the_same_file_as_before(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "c.jpg", width=800, height=600)
    cache = preview.ProxyCache(tmp_path / "cache")
    first = cache.get_preview(source, "c.jpg", "jpeg", sha, controls=tone.neutral())
    neutral_geo = {**tone.neutral(), "geometry": {"rotate_deg": 0, "crop": None}}
    second = cache.get_preview(source, "c.jpg", "jpeg", sha, controls=neutral_geo)
    assert first == second and cache.stats()["entries"] == 1


# ---------------------------------------------------------------- F25: small thumbnails


def _count_loads(monkeypatch):
    calls = []
    real = preview._load_proxy_linear

    def counting(path, kind, max_size):
        calls.append(max_size)
        return real(path, kind, max_size)

    monkeypatch.setattr(preview, "_load_proxy_linear", counting)
    return calls


def test_thumbnail_is_small_srgb_and_follows_the_controls(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg", width=1200, height=800)
    before = hashlib.sha256((source / "a.jpg").read_bytes()).hexdigest()
    cache = preview.ProxyCache(tmp_path / "cache")
    dark = cache.get_thumbnail(source, "a.jpg", "jpeg", sha, controls=tone.neutral())
    bright = cache.get_thumbnail(
        source, "a.jpg", "jpeg", sha, controls={**tone.neutral(), "exposure_ev": 1.0}
    )
    assert dark != bright and preview.RESERVED_NAME.fullmatch(dark.name)
    with Image.open(dark) as low, Image.open(bright) as high:
        assert low.format == "JPEG" and max(low.size) <= preview.THUMB_SIZE
        assert max(low.size) >= preview.THUMB_SIZE // 2
        assert low.size[0] > low.size[1]  # same shape as the photo
        assert np.asarray(high).mean() > np.asarray(low).mean() + 20
    assert qa_inspect(dark)["icc_valid"] is True
    assert hashlib.sha256((source / "a.jpg").read_bytes()).hexdigest() == before == sha


def test_thumbnail_reads_the_original_once_and_never_at_full_size(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg", width=1600, height=1200)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = _count_loads(monkeypatch)
    paths = set()
    for step in range(6):  # six revisions of the same photo
        controls = {**tone.neutral(), "exposure_ev": 0.1 * step}
        paths.add(cache.get_thumbnail(source, "a.jpg", "jpeg", sha, controls=controls))
    assert len(paths) == 6
    assert calls == [preview.THUMB_SIZE]  # one small read; revisions reuse the stored base
    again = cache.get_thumbnail(source, "a.jpg", "jpeg", sha, controls=tone.neutral())
    assert again in paths and calls == [preview.THUMB_SIZE]
    # noise and sharpening do not matter at this size: same file
    soft = cache.get_thumbnail(
        source, "a.jpg", "jpeg", sha, controls={**tone.neutral(), "sharpen": 0.5, "denoise": 0.3}
    )
    assert soft == again


def test_thumbnail_survives_a_restart_and_a_missing_source(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    first = preview.ProxyCache(tmp_path / "cache").get_thumbnail(
        source, "a.jpg", "jpeg", sha, controls=tone.neutral()
    )
    (source / "a.jpg").rename(tmp_path / "fora.jpg")  # the folder moved: stored base still serves
    cache = preview.ProxyCache(tmp_path / "cache")
    calls = _count_loads(monkeypatch)
    assert cache.get_thumbnail(source, "a.jpg", "jpeg", sha, controls=tone.neutral()) == first
    other = cache.get_thumbnail(
        source, "a.jpg", "jpeg", sha, controls={**tone.neutral(), "bw": True}
    )
    assert other.exists() and calls == []


def test_thumbnail_applies_the_photo_geometry(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg", width=1200, height=800)
    cache = preview.ProxyCache(tmp_path / "cache")
    crop = {"rotate_deg": 0.0, "crop": [0.0, 0.0, 0.4, 1.0]}
    path = cache.get_thumbnail(
        source, "a.jpg", "jpeg", sha, controls={**tone.neutral(), "geometry": crop}
    )
    with Image.open(path) as image:
        assert image.size[1] > image.size[0]  # the crop made it upright


def test_thumbnail_guards_and_cleanup(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    with pytest.raises(ValueError):
        cache.get_thumbnail(source, "../a.jpg", "jpeg", sha)
    with pytest.raises(ValueError):
        cache.get_thumbnail(source, "a.jpg", "jpeg", "0" * 64)  # the file changed
    with pytest.raises(ValueError):
        cache.get_thumbnail(source, "nao_existe.jpg", "jpeg", sha)
    with pytest.raises(ValueError):
        preview.ProxyCache(source / "dentro").get_thumbnail(source, "a.jpg", "jpeg", sha)
    path = cache.get_thumbnail(source, "a.jpg", "jpeg", sha)
    assert cache.stats()["entries"] == 2  # the stored base and the thumbnail
    assert cache.clear()["arquivos_removidos"] == 2 and not path.exists()
    # a symlink planted where the thumbnail goes is refused, never followed
    target = tmp_path / "alvo.jpg"
    target.write_bytes(b"x")
    path.symlink_to(target)
    with pytest.raises(ValueError):
        cache.get_thumbnail(source, "a.jpg", "jpeg", sha)
    assert target.read_bytes() == b"x"


def test_thumbnails_stay_inside_the_byte_budget(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=40_000)
    for step in range(preview.THUMB_EVICT_EVERY * 3):
        cache.get_thumbnail(
            source, "a.jpg", "jpeg", sha, controls={**tone.neutral(), "exposure_ev": 0.01 * step}
        )
    assert cache.stats()["bytes"] <= 40_000 + preview.THUMB_EVICT_EVERY * 20_000
    assert cache.stats()["entries"] < preview.THUMB_EVICT_EVERY * 3


@pytest.mark.parametrize("size", [0, 32, 4096, 2.5, True, "240"])
def test_thumbnail_refuses_an_unreasonable_size(tmp_path, size):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    with pytest.raises(ValueError):
        cache.get_thumbnail(source, "a.jpg", "jpeg", sha, size=size)
    assert not (tmp_path / "cache").exists() or cache.stats()["entries"] == 0


# ------------------------------------------- L05 repair: damaged files and parallel thumbnails


def _thumb_source(tmp_path, names=("a.jpg",)):
    source = tmp_path / "origem"
    source.mkdir()
    shas = {
        name: make_synthetic_jpeg(source / name, rgb=(90 + 10 * i, 95, 80))
        for i, name in enumerate(names)
    }
    return source, shas


@pytest.mark.parametrize("damage", [b"", b"\xff\xd8 cortado no meio", b"isto nao e jpeg"])
def test_damaged_thumbnail_file_is_deleted_and_made_again(tmp_path, damage):
    source, shas = _thumb_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    path = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    good = path.read_bytes()
    path.write_bytes(damage)
    again = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    assert again == path and path.read_bytes() == good
    with Image.open(path) as image:
        image.load()


@pytest.mark.parametrize("damage", [b"", b"\xff\xd8 base cortada \xff\xd9"])
def test_damaged_thumbnail_base_is_read_again_from_the_original(tmp_path, monkeypatch, damage):
    source, shas = _thumb_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    first = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    (base,) = [p for p in (tmp_path / "cache").iterdir() if p != first]
    base.write_bytes(damage)
    calls = _count_loads(monkeypatch)
    other = cache.get_thumbnail(
        source, "a.jpg", "jpeg", shas["a.jpg"], controls={**tone.neutral(), "bw": True}
    )
    assert calls == [preview.THUMB_SIZE]
    with Image.open(other) as image, Image.open(base) as stored:
        image.load()
        stored.load()


def test_read_thumbnail_gives_the_bytes_and_the_tag_known_beforehand(tmp_path):
    source, shas = _thumb_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = {**tone.neutral(), "exposure_ev": 0.4}
    tag = cache.thumbnail_tag(shas["a.jpg"], controls)
    assert not list((tmp_path / "cache").glob("*.jpg"))  # asking for the tag builds nothing
    got_tag, data = cache.read_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"], controls=controls)
    assert got_tag == tag and len(tag) == 32 and data[:2] == b"\xff\xd8"
    assert tag != cache.thumbnail_tag(shas["a.jpg"], tone.neutral())
    path = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"], controls=controls)
    assert path.read_bytes() == data and path.stem.endswith(tag)


def test_same_thumbnail_asked_twice_at_once_is_decoded_once(tmp_path, monkeypatch):
    import threading

    source, shas = _thumb_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    real = preview._load_proxy_linear
    started, release, calls = threading.Event(), threading.Event(), []

    def slow(path, kind, max_size):
        calls.append(path.name)
        started.set()
        assert release.wait(10)
        return real(path, kind, max_size)

    monkeypatch.setattr(preview, "_load_proxy_linear", slow)
    results = []

    def ask():
        results.append(cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"]))

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for thread in threads:
        thread.start()
    assert started.wait(10)
    release.set()
    for thread in threads:
        thread.join(10)
    assert calls == ["a.jpg"] and len(set(results)) == 1 and len(results) == 4
    stats = cache.stats()
    assert stats["misses"] == 1 and stats["hits"] == 3 and not cache._key_locks


def test_different_thumbnails_decode_side_by_side_up_to_the_worker_limit(tmp_path, monkeypatch):
    import threading
    import time

    names = [f"f{i}.jpg" for i in range(8)]
    source, shas = _thumb_source(tmp_path, names)
    cache = preview.ProxyCache(tmp_path / "cache")
    real = preview._load_proxy_linear
    guard, running, peak = threading.Lock(), [0], [0]

    def slow(path, kind, max_size):
        with guard:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.15)
        with guard:
            running[0] -= 1
        return real(path, kind, max_size)

    monkeypatch.setattr(preview, "_load_proxy_linear", slow)
    threads = [
        threading.Thread(target=cache.get_thumbnail, args=(source, n, "jpeg", shas[n]))
        for n in names
    ]
    began = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert 2 <= peak[0] <= preview.THUMB_WORKERS <= 6  # F84
    assert time.perf_counter() - began < 8 * 0.15  # not one at a time
    assert cache.stats()["entries"] == 16 and cache.stats()["misses"] == 8


def test_eviction_never_removes_a_thumbnail_that_is_being_served(tmp_path):
    source, shas = _thumb_source(tmp_path, ["a.jpg", "b.jpg"])
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=1)
    first = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    with cache._key_lock(first.name):
        cache._evict()
        assert first.exists()
    cache._evict()
    assert not first.exists()


def test_eviction_steps_aside_for_another_and_a_base_that_cannot_be_stored_is_refused(
    tmp_path, monkeypatch
):
    source, shas = _thumb_source(tmp_path, ["a.jpg", "b.jpg"])
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=1)
    first = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    with cache._evicting:  # somebody else is already making room
        cache._evict()
    assert first.exists()
    monkeypatch.setattr(cache, "_write_jpeg", lambda image, target, quality: None)
    with pytest.raises(ValueError, match="não pôde ser guardada"):
        cache.get_thumbnail(source, "b.jpg", "jpeg", shas["b.jpg"])
    assert not cache._key_locks  # nothing stays locked after a failure


# ---- F26 visor: detail level of the preview (DETAIL-PREVIEW-TESTS) ----
def _detail_source(tmp_path, width=3200, height=2000):
    source = tmp_path / "origem"
    source.mkdir(exist_ok=True)
    sha = make_synthetic_jpeg(source / "grande.jpg", width=width, height=height)
    return source, sha


def _size_of(path):
    with Image.open(path) as img:
        return img.size


def test_detail_preview_has_the_larger_long_side_and_never_enlarges_a_small_photo(tmp_path):
    source, sha = _detail_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    screen = cache.get_preview(source, "grande.jpg", "jpeg", sha, variant="before")
    detail = cache.get_preview(
        source, "grande.jpg", "jpeg", sha, variant="before", size=preview.DETAIL_SIZE
    )
    assert max(_size_of(screen)) <= preview.DEFAULT_MAX_SIZE
    assert max(_size_of(detail)) == preview.DETAIL_SIZE == 2400
    (tmp_path / "pequena").mkdir()
    small, small_sha = _detail_source(tmp_path / "pequena", width=1200, height=800)
    native = cache.get_preview(
        small, "grande.jpg", "jpeg", small_sha, variant="after", size=preview.DETAIL_SIZE
    )
    assert _size_of(native) == (1200, 800)


def test_detail_preview_of_the_adjusted_variant_is_cropped_from_the_detail_picture(tmp_path):
    source, sha = _detail_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    controls = {**tone.neutral(), "geometry": {"rotate_deg": 0, "crop": [0.0, 0.0, 0.5, 1.0]}}
    detail = cache.get_preview(
        source, "grande.jpg", "jpeg", sha, controls=controls, size=preview.DETAIL_SIZE
    )
    width, height = _size_of(detail)
    assert abs(width - 1200) <= 2 and height == 1500


def test_detail_cache_is_kept_apart_by_size_and_reused(tmp_path):
    source, sha = _detail_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    args = (source, "grande.jpg", "jpeg", sha)
    screen = cache.get_preview(*args, variant="before")
    detail = cache.get_preview(*args, variant="before", size=preview.DETAIL_SIZE)
    assert screen != detail and cache.stats()["entries"] == 2
    misses = cache.stats()["misses"]
    again = cache.get_preview(*args, variant="before", size=preview.DETAIL_SIZE)
    assert again == detail and cache.stats()["misses"] == misses
    assert cache.get_preview(*args, variant="before") == screen


def test_request_without_size_leaves_the_size_out_of_the_cache_name(tmp_path):
    source, sha = _detail_source(tmp_path, width=800, height=600)
    cache = preview.ProxyCache(tmp_path / "cache")
    path = cache.get_preview(source, "grande.jpg", "jpeg", sha, variant="before")
    effective = tone.normalize_controls(tone.neutral())
    import json as _json

    payload = _json.dumps(
        [sha, "rapido1:before", cache.max_size, effective, preview.CALC_VERSION["jpeg"]],  # F83
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    assert path.stem == "fotolote-" + hashlib.sha256(payload).hexdigest()[:32]


def test_detail_files_count_in_the_byte_budget_and_the_cleaning(tmp_path):
    source, sha = _detail_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=1)
    for variant in ("before", "after"):
        cache.get_preview(
            source, "grande.jpg", "jpeg", sha, variant=variant, size=preview.DETAIL_SIZE
        )
    assert cache.stats()["entries"] <= 1  # least recently used leaves, the last one stays
    roomy = preview.ProxyCache(tmp_path / "cache2")
    roomy.get_preview(source, "grande.jpg", "jpeg", sha, variant="before", size=2400)
    assert roomy.stats()["entries"] == 1
    assert roomy.clear()["arquivos_removidos"] == 1
    assert roomy.stats()["entries"] == 0


@pytest.mark.parametrize("bad", [0, 10, 63, 4097, 99999, True, "2400", 2400.5, [1]])
def test_invalid_detail_size_is_a_clean_error(tmp_path, bad):
    source, sha = _detail_source(tmp_path, width=400, height=300)
    cache = preview.ProxyCache(tmp_path / "cache")
    with pytest.raises(ValueError, match="Tamanho"):
        cache.get_preview(source, "grande.jpg", "jpeg", sha, size=bad)


def test_simultaneous_requests_of_the_same_detail_decode_once(tmp_path, monkeypatch):
    import threading

    source, sha = _detail_source(tmp_path, width=800, height=600)
    cache = preview.ProxyCache(tmp_path / "cache")
    real = preview._load_proxy_linear
    calls = []
    gate = threading.Event()

    def slow(*args, **kwargs):
        calls.append(1)
        gate.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(preview, "_load_proxy_linear", slow)
    results = []

    def one():
        results.append(
            cache.read_preview(source, "grande.jpg", "jpeg", sha, size=preview.DETAIL_SIZE)
        )

    threads = [threading.Thread(target=one) for _ in range(4)]
    for thread in threads:
        thread.start()
    gate.set()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1 and len(results) == 4
    assert len({data for _, data in results}) == 1 and results[0][1][:2] == b"\xff\xd8"


def test_detail_previews_have_their_own_ceiling_and_never_push_out_screen_previews(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(preview, "DETAIL_MIN_BYTES", 0)
    source, sha = _detail_source(tmp_path)
    probe = preview.ProxyCache(tmp_path / "probe")
    one_detail = (
        probe.get_preview(
            source, "grande.jpg", "jpeg", sha, variant="before", size=preview.DETAIL_SIZE
        )
        .stat()
        .st_size
    )
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=3 * one_detail)
    kept = [
        cache.get_preview(
            source, "grande.jpg", "jpeg", sha, controls={**tone.neutral(), "exposure_ev": i / 10}
        )
        for i in range(3)
    ]
    kept.append(cache.get_thumbnail(source, "grande.jpg", "jpeg", sha))
    for i in range(6):  # six big pictures: far more than the ceiling of the detail level
        cache.get_preview(
            source,
            "grande.jpg",
            "jpeg",
            sha,
            controls={**tone.neutral(), "exposure_ev": i / 10},
            size=preview.DETAIL_SIZE,
        )
    assert all(path.exists() for path in kept), "screen pictures and thumbnails stay"
    detail_files = [p for p in cache._managed_files() if p.name in cache._detail_names]
    assert 1 <= len(detail_files) <= 2
    assert sum(p.stat().st_size for p in detail_files) <= cache.detail_budget + one_detail


# ---- E1-IMAGEM-BEGIN: fast previews on Windows (D-P5, C5) ----
def _count_digests(monkeypatch):
    calls = []
    real = preview.digest

    def counting(path):
        calls.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(preview, "digest", counting)
    return calls


def _count_bases(monkeypatch, delay=0.0):
    import threading
    import time

    calls, guard, running, peak = [], threading.Lock(), [0], [0]
    real = preview._load_proxy_linear

    def counting(path, kind, max_size, native=False):
        with guard:
            calls.append((path.name, max_size, native))
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(delay)
        with guard:
            running[0] -= 1
        return real(path, kind, max_size, native=native)

    monkeypatch.setattr(preview, "_load_proxy_linear", counting)
    return calls, peak


def test_e1_source_hash_is_checked_again_only_when_size_or_date_change(tmp_path, monkeypatch):
    import os

    source = tmp_path / "origem"
    source.mkdir()
    photo = source / "a.jpg"
    sha = make_synthetic_jpeg(photo, width=320, height=240)
    cache = preview.ProxyCache(tmp_path / "cache")
    digests = _count_digests(monkeypatch)
    for ev in (0.1, 0.2, 0.3):
        cache.get_preview(source, "a.jpg", "jpeg", sha, {**tone.neutral(), "exposure_ev": ev})
    cache.get_thumbnail(source, "a.jpg", "jpeg", sha)
    assert digests == ["a.jpg"]
    with pytest.raises(ValueError, match="mudou"):  # a wrong hash is still refused
        cache.get_preview(source, "a.jpg", "jpeg", "0" * 64, tone.neutral())
    assert digests == ["a.jpg"]
    stamp = photo.stat().st_mtime_ns
    make_synthetic_jpeg(photo, width=320, height=240, rgb=(10, 200, 30))  # edited elsewhere
    os.utime(photo, ns=(stamp + 2_000_000_000, stamp + 2_000_000_000))
    with pytest.raises(ValueError, match="mudou"):
        cache.get_preview(source, "a.jpg", "jpeg", sha, {**tone.neutral(), "exposure_ev": 0.9})
    assert digests == ["a.jpg", "a.jpg"]


def test_e1_adjusting_an_open_photo_reuses_the_reduced_linear_picture(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg", width=1200, height=800)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls, _ = _count_bases(monkeypatch)
    paths = [
        cache.get_preview(source, "a.jpg", "jpeg", sha, {**tone.neutral(), "exposure_ev": ev})
        for ev in (0.1, 0.4, -0.3)
    ]
    paths.append(cache.get_preview(source, "a.jpg", "jpeg", sha, variant="before"))
    assert len(set(paths)) == 4 and calls == [("a.jpg", cache.max_size, False)]
    for ev in (0.1, 0.5):
        cache.get_preview(
            source, "a.jpg", "jpeg", sha, {**tone.neutral(), "exposure_ev": ev}, size=1600
        )
    assert calls[1:] == [("a.jpg", 1600, True)]
    # the reused picture gives the very same file as a fresh decode
    fresh = preview.ProxyCache(tmp_path / "fresh")
    again = fresh.get_preview(source, "a.jpg", "jpeg", sha, {**tone.neutral(), "exposure_ev": 0.4})
    assert again.read_bytes() == paths[1].read_bytes()


def test_e1_reduced_pictures_kept_in_memory_are_few(tmp_path, monkeypatch):
    monkeypatch.setattr(preview, "BASE_ENTRIES", 2)
    names = [f"f{i}.jpg" for i in range(3)]
    source, shas = _thumb_source(tmp_path, names)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls, _ = _count_bases(monkeypatch)
    for step, name in enumerate([*names, names[0]]):
        controls = {**tone.neutral(), "exposure_ev": step / 10}
        cache.get_preview(source, name, "jpeg", shas[name], controls)
    assert [c[0] for c in calls] == [*names, names[0]]  # the oldest one left memory
    assert len(cache._bases) == 2


def test_e1_screen_previews_decode_side_by_side_up_to_three(tmp_path, monkeypatch):
    import threading

    names = [f"f{i}.jpg" for i in range(7)]
    source, shas = _thumb_source(tmp_path, names)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls, peak = _count_bases(monkeypatch, delay=0.15)
    threads = [
        threading.Thread(target=cache.read_preview, args=(source, n, "jpeg", shas[n]))
        for n in names
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert preview.PREVIEW_WORKERS == 3 and 2 <= peak[0] <= 3
    assert len(calls) == 7 and cache.stats()["entries"] == 7 and not cache._key_locks


def test_e1_before_and_after_asked_at_once_decode_the_photo_once(tmp_path, monkeypatch):
    import threading

    source, shas = _thumb_source(tmp_path)
    cache = preview.ProxyCache(tmp_path / "cache")
    calls, _ = _count_bases(monkeypatch, delay=0.1)
    threads = [
        threading.Thread(
            target=cache.read_preview,
            args=(source, "a.jpg", "jpeg", shas["a.jpg"]),
            kwargs={"variant": variant},
        )
        for variant in ("before", "after", "after")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert len(calls) == 1 and cache.stats()["entries"] == 2 and not cache._key_locks


def test_e1_new_preview_under_the_budget_does_not_list_the_cache_folder(tmp_path, monkeypatch):
    source, shas = _thumb_source(tmp_path, ["a.jpg", "b.jpg"])
    cache = preview.ProxyCache(tmp_path / "cache")
    cache.get_preview(source, "a.jpg", "jpeg", shas["a.jpg"])

    def refuse():
        raise AssertionError("listou a pasta do cache inteira")

    monkeypatch.setattr(cache, "_managed_files", refuse)
    for step in range(3):
        controls = {**tone.neutral(), "exposure_ev": step / 10}
        cache.get_preview(source, "b.jpg", "jpeg", shas["b.jpg"], controls)
        cache.get_preview(source, "b.jpg", "jpeg", shas["b.jpg"], controls, size=800)
    cache.get_thumbnail(source, "b.jpg", "jpeg", shas["b.jpg"])
    monkeypatch.undo()
    assert cache._bytes == cache.stats()["bytes"]


def test_e1_detail_lets_the_decoder_halve_a_big_photo_then_reduces_exactly(tmp_path, monkeypatch):
    from PIL.JpegImagePlugin import JpegImageFile

    source, sha = _detail_source(tmp_path, width=5000, height=3000)
    sizes, real = [], JpegImageFile.draft

    def spy(self, mode, size, *args, **kwargs):
        result = real(self, mode, size, *args, **kwargs)
        sizes.append(self.size)
        return result

    monkeypatch.setattr(JpegImageFile, "draft", spy)
    cache = preview.ProxyCache(tmp_path / "cache")
    detail = cache.get_preview(source, "grande.jpg", "jpeg", sha, size=preview.DETAIL_SIZE)
    assert sizes == [(2500, 1500)]  # never the 15 million pixels of the whole photo
    assert _size_of(detail) == (2400, 1440)


def test_e1_counted_bytes_follow_eviction_cleaning_and_damage(tmp_path):
    source, shas = _thumb_source(tmp_path, ["a.jpg", "b.jpg", "c.jpg"])
    probe = preview.ProxyCache(tmp_path / "probe")
    one = probe.get_preview(source, "a.jpg", "jpeg", shas["a.jpg"]).stat().st_size
    cache = preview.ProxyCache(tmp_path / "cache", max_bytes=2 * one + one // 2)
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        cache.get_preview(source, name, "jpeg", shas[name])
        assert cache._bytes == cache.stats()["bytes"] <= cache.max_bytes
    thumb = cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    thumb.write_bytes(b"")  # damaged: deleted and made again
    cache.get_thumbnail(source, "a.jpg", "jpeg", shas["a.jpg"])
    assert cache._bytes == cache.stats()["bytes"]
    reopened = preview.ProxyCache(tmp_path / "cache", max_bytes=cache.max_bytes)
    assert reopened._bytes == reopened.stats()["bytes"] > 0
    reopened.clear()
    assert reopened._bytes == 0


# ---- E1-IMAGEM-END ----


# F34-BEGIN
def _reserved(index):
    return f"fotolote-{index:032x}.jpg"


def _two_previews(tmp_path):
    folder = tmp_path / "previas"
    folder.mkdir()
    (folder / _reserved(1)).write_bytes(b"a" * 100)
    (folder / _reserved(2)).write_bytes(b"b" * 50)
    return folder, preview.ProxyCache(folder)


def _denied(*_args, **_kwargs):
    raise PermissionError(13, "negado")


def test_stats_never_invents_zero_when_the_folder_cannot_be_listed(tmp_path, monkeypatch):
    _folder, cache = _two_previews(tmp_path)
    monkeypatch.setattr(os, "scandir", _denied)
    monkeypatch.setattr(os, "listdir", _denied)
    with pytest.raises(OSError):
        cache.stats()


def test_clear_says_when_the_folder_cannot_be_listed(tmp_path, monkeypatch):
    folder, cache = _two_previews(tmp_path)
    monkeypatch.setattr(os, "scandir", _denied)
    monkeypatch.setattr(os, "listdir", _denied)
    with pytest.raises(OSError):
        cache.clear()
    monkeypatch.undo()
    assert len(list(folder.iterdir())) == 2


def test_clear_reports_what_could_not_be_removed(tmp_path, monkeypatch):
    folder, cache = _two_previews(tmp_path)
    real = os.unlink

    def held(path, *args, **kwargs):
        if str(path).endswith(_reserved(1)):
            raise PermissionError(13, "em uso")
        real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", held)
    result = cache.clear()
    assert result == {
        "arquivos_removidos": 1,
        "bytes_liberados": 50,
        "nao_removidos": 1,
        "bytes_nao_removidos": 100,
    }
    assert (folder / _reserved(1)).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="só o Windows recusa apagar arquivo aberto")
def test_clear_with_a_file_really_open_on_windows(tmp_path):
    folder, cache = _two_previews(tmp_path)
    with (folder / _reserved(1)).open("rb"):
        result = cache.clear()
    assert result["nao_removidos"] == 1 and result["bytes_liberados"] == 50


def test_clear_leaves_a_preview_in_use_alone(tmp_path):
    folder, cache = _two_previews(tmp_path)
    done = {}
    with cache._key_lock(_reserved(1)):
        worker = threading.Thread(target=lambda: done.update(r=cache.clear()), daemon=True)
        worker.start()
        worker.join(5)
        assert not worker.is_alive()
    assert done["r"]["nao_removidos"] == 1 and (folder / _reserved(1)).exists()


def test_clear_keeps_links_and_foreign_files(tmp_path):
    folder, cache = _two_previews(tmp_path)
    target = tmp_path / "fora.jpg"
    target.write_bytes(b"alvo")
    (folder / "carta.txt").write_bytes(b"alheio")
    try:
        (folder / _reserved(3)).symlink_to(target)
    except OSError:
        pytest.skip("links indisponíveis")
    result = cache.clear()
    assert result["arquivos_removidos"] == 2 and result["nao_removidos"] == 0
    assert os.path.lexists(folder / _reserved(3)) and target.read_bytes() == b"alvo"
    assert (folder / "carta.txt").read_bytes() == b"alheio"


# F34-END
