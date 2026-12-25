"""F75: the screen is kept in parts and the browser still receives one script and one sheet."""

import re
import shutil
import threading
import urllib.request
from pathlib import Path

import pytest

from fotolote import web

ROOT = Path(__file__).resolve().parents[1]
PART_NAME = re.compile(r"\d\d-[a-z0-9]+(-[a-z0-9]+)*\.(js|css)")
ASSETS = {"app.js": ("js", "js"), "styles.css": ("css", "css")}


def parts(asset, static=web.STATIC_DIR):
    folder, suffix = ASSETS[asset]
    return sorted((static / folder).glob(f"*.{suffix}"))


@pytest.mark.parametrize("asset", ASSETS)
def test_route_delivers_the_parts_joined_in_order(tmp_path, asset):
    server = web.create_server(tmp_path / "db" / "r.sqlite", tmp_path / "cache")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"{server.base_url}/static/{asset}", timeout=10) as resp:
            body = resp.read()
    finally:
        server.shutdown()
        server.server_close()
    found = parts(asset)
    assert len(found) > 1
    assert body == b"".join(part.read_bytes() for part in found)
    assert body == web.static_asset(asset)
    assert not (web.STATIC_DIR / asset).exists()


def screen_copy(tmp_path, monkeypatch):
    static = tmp_path / "static"
    shutil.copytree(web.STATIC_DIR, static)
    monkeypatch.setattr(web, "STATIC_DIR", static)
    return static


def start(tmp_path):
    web.create_server(tmp_path / "db" / "r.sqlite", tmp_path / "cache").server_close()


@pytest.mark.parametrize("asset", ASSETS)
@pytest.mark.parametrize("position", [0, 1, -1])
def test_start_fails_when_a_part_is_missing(tmp_path, monkeypatch, asset, position):
    static = screen_copy(tmp_path, monkeypatch)
    gone = parts(asset, static)[position]
    gone.unlink()
    with pytest.raises(RuntimeError, match=gone.name) as failure:
        start(tmp_path)
    assert str(tmp_path) not in str(failure.value)


# what a system, an editor or a hand leaves behind in a folder
LEFTOVERS = ["Thumbs.db", "desktop.ini", ".DS_Store", "{part}.orig", "{stem} - Copia.{suffix}",
             "99-sobra.{suffix}"]  # fmt: skip


@pytest.mark.parametrize("asset", ASSETS)
@pytest.mark.parametrize("leftover", LEFTOVERS)
def test_a_file_left_in_the_folder_is_ignored(tmp_path, monkeypatch, asset, leftover):
    static = screen_copy(tmp_path, monkeypatch)
    whole = web.static_asset(asset)
    part = parts(asset, static)[1]
    name = leftover.format(part=part.name, stem=part.stem, suffix=ASSETS[asset][1])
    server = web.create_server(tmp_path / "db" / "r.sqlite", tmp_path / "cache")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        (part.parent / name).write_bytes(b"sobra\n")  # appears with the program open
        with urllib.request.urlopen(f"{server.base_url}/static/{asset}", timeout=10) as resp:
            assert resp.read() == whole
    finally:
        server.shutdown()
        server.server_close()
    start(tmp_path)  # and is still there the next time it opens


@pytest.mark.parametrize("asset", ASSETS)
def test_every_part_in_the_repository_is_listed_and_named_by_subject(asset):
    """Catches the developer who adds a part and forgets the list, or misnames it."""
    names = [part.name for part in parts(asset) if not part.name.startswith(".")]
    assert names == list(web.SCREEN_PARTS[asset][1])
    for name in names:
        assert PART_NAME.fullmatch(name), name


@pytest.mark.parametrize("asset", ASSETS)
def test_parts_are_small_and_end_the_line(asset):
    for part in parts(asset):
        data = part.read_bytes()
        assert data.endswith(b"\n") and b"\r" not in data, part.name
        assert data.count(b"\n") <= 1200, part.name


def test_package_takes_the_folders_of_the_parts():
    spec = (ROOT / "packaging" / "fotolote.spec").read_text(encoding="utf-8")
    assert '(str(ROOT / "fotolote" / "static"), "fotolote/static")' in spec
    for folder, names in web.SCREEN_PARTS.values():
        assert names
        for name in names:
            assert (ROOT / "fotolote" / "static" / folder / name).is_file()
