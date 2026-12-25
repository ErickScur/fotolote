"""F46/C4 and decision 1: calculation version in the key; disk ceiling and 30-day expiry."""

import os
import shutil
import time
from collections import namedtuple

import pytest
from test_preview import make_synthetic_jpeg

from fotolote import preview, web

Usage = namedtuple("Usage", "total used free")
MB = 1024 * 1024
DAY = 86400


def name(number):
    return f"fotolote-{number:032x}.jpg"


def aged(path, days):
    then = time.time() - days * DAY
    os.utime(path, (then, then))
    return path


@pytest.mark.parametrize("kind,other", [("jpeg", "nef"), ("nef", "jpeg")])
def test_a_new_calculation_of_one_kind_changes_only_its_keys(tmp_path, monkeypatch, kind, other):
    cache = preview.ProxyCache(tmp_path / "cache")

    def keys(of):
        return (
            cache._cache_key("0" * 64, "after", {}, kind=of),
            cache.thumbnail_tag("0" * 64, kind=of),
        )

    before = {k: keys(k) for k in (kind, other)}
    monkeypatch.setitem(preview.CALC_VERSION, kind, preview.CALC_VERSION[kind] + 1)
    assert keys(other) == before[other]
    assert all(new != old for new, old in zip(keys(kind), before[kind], strict=True))


def test_the_files_on_disk_follow_the_version(tmp_path, monkeypatch):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    args = (source, "a.jpg", "jpeg", sha)
    first = cache.get_preview(*args), cache.get_thumbnail(*args)
    tag = cache.thumbnail_tag(sha)
    assert cache.read_thumbnail(*args)[0] == tag
    old = set(cache.cache_dir.iterdir())
    monkeypatch.setitem(preview.CALC_VERSION, "jpeg", preview.CALC_VERSION["jpeg"] + 1)
    again = cache.get_preview(*args), cache.get_thumbnail(*args)
    assert not {*first} & {*again}
    assert len(set(cache.cache_dir.iterdir()) - old) == 3  # preview, thumbnail and its base


@pytest.mark.parametrize(
    "free,ceiling",
    [(500_000 * MB, 2048 * MB), (10_000 * MB, 500 * MB), (100 * MB, 200 * MB), (0, 200 * MB)],
)
def test_the_disk_ceiling_follows_the_free_space(tmp_path, monkeypatch, free, ceiling):
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: Usage(free, 0, free))
    assert preview.ProxyCache(tmp_path / "nao" / "existe").max_bytes == ceiling
    assert preview.ProxyCache(tmp_path / "dado", max_bytes=123).max_bytes == 123


def test_when_the_disk_cannot_be_measured_the_ceiling_is_the_minimum(tmp_path, monkeypatch):
    def broken(_path):
        raise OSError("sem medida")

    monkeypatch.setattr(shutil, "disk_usage", broken)
    assert preview.ProxyCache(tmp_path / "cache").max_bytes == 200 * MB


def filled(tmp_path):
    folder = tmp_path / "previas"
    folder.mkdir()
    for number, days in ((1, 31), (2, 29), (3, 0)):
        (folder / name(number)).write_bytes(b"x" * 10)
        aged(folder / name(number), days)
    (folder / "carta.txt").write_bytes(b"alheio")
    (folder / "ensaio.jpg").write_bytes(b"alheio")
    aged(folder / "carta.txt", 90)
    aged(folder / "ensaio.jpg", 90)
    return folder


def test_only_our_previews_unused_for_30_days_leave(tmp_path):
    folder = filled(tmp_path)
    cache = preview.ProxyCache(folder)
    cache.expire()
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        ["carta.txt", "ensaio.jpg", name(2), name(3)]
    )
    assert cache._bytes == cache.stats()["bytes"] == 20


def test_expiry_leaves_links_and_files_in_use(tmp_path):
    folder = filled(tmp_path)
    target = aged(folder / "carta.txt", 90)
    try:
        (folder / name(4)).symlink_to(target)
    except OSError:
        pytest.skip("links indisponíveis")
    cache = preview.ProxyCache(folder)
    with cache._key_lock(name(1)):
        cache.expire()
    assert (folder / name(1)).exists() and os.path.lexists(folder / name(4))
    assert target.read_bytes() == b"alheio"


def test_using_a_preview_renews_its_date(tmp_path):
    source = tmp_path / "origem"
    source.mkdir()
    sha = make_synthetic_jpeg(source / "a.jpg")
    cache = preview.ProxyCache(tmp_path / "cache")
    args = (source, "a.jpg", "jpeg", sha)
    cache.get_preview(*args), cache.get_thumbnail(*args)
    for path in cache.cache_dir.iterdir():
        aged(path, 40)
    shown, thumb = cache.get_preview(*args), cache.get_thumbnail(*args)
    cache.expire()
    assert shown.exists() and thumb.exists()


def test_the_server_lets_old_previews_go_when_it_starts(tmp_path):
    folder = filled(tmp_path)
    server = web.create_server(tmp_path / "estado" / "r.sqlite", folder, port=0)
    try:
        assert not (folder / name(1)).exists() and (folder / name(2)).exists()
    finally:
        server.server_close()
