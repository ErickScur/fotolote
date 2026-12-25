"""F50: a replaced or deleted original stops being shown from the kept preview."""

import json
import os
import shutil
import urllib.error
import urllib.request

import pytest
from test_export import NoFaces, write_source
from test_f48_entrada_rotas import server  # noqa: F401  (fixture)

from fotolote import preview

CHANGED = preview.CHANGED_TEXT
GONE = preview.GONE_TEXT


def get(srv, path):
    request = urllib.request.Request(srv.base_url + path, headers={"X-Fotolote-Token": srv.token})
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, None
    except urllib.error.HTTPError as refused:
        return refused.code, json.load(refused)["erro"]


@pytest.fixture
def shoot(server, tmp_path):  # noqa: F811
    source = tmp_path / "evento"
    write_source(source / "a.jpg")
    write_source(source / "b.jpg", shift=7)
    server.detector = NoFaces()
    rev = server.open_new_session(source)
    photo = rev.get_state()["photos"][0]["id"]
    base = f"/api/sessions/{rev.session_id}"
    routes = [
        f"{base}/preview/{photo}?variant=after",
        f"{base}/preview/{photo}?variant=before",
        f"{base}/photos/{photo}/thumb",
    ]
    assert [get(server, r) for r in routes] == [(200, None)] * 3  # all kept on disk now
    return server, source, routes, rev


def test_a_replaced_original_is_refused(shoot):
    srv, source, routes, _ = shoot
    write_source(source / "a.jpg", shift=90)
    assert [get(srv, r) for r in routes] == [(400, CHANGED)] * 3


def test_a_deleted_original_is_refused(shoot):
    srv, source, routes, _ = shoot
    (source / "a.jpg").unlink()
    assert [get(srv, r) for r in routes] == [(400, GONE)] * 3


def test_a_date_rounded_by_the_disk_is_not_a_change(shoot):
    srv, source, routes, _ = shoot
    info = os.stat(source / "a.jpg")
    os.utime(source / "a.jpg", ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
    assert [get(srv, r) for r in routes] == [(200, None)] * 3


def test_an_unchanged_original_is_not_read_again(shoot, monkeypatch):
    srv, _source, routes, _ = shoot

    def read(path):
        raise AssertionError("read again")

    monkeypatch.setattr(preview, "digest", read)
    assert [get(srv, r) for r in routes] == [(200, None)] * 3


def test_a_disk_that_does_not_answer_keeps_the_kept_picture(shoot, monkeypatch):
    srv, source, routes, _ = shoot
    real = os.stat

    def slow(path, *args, **kwargs):
        if str(path) == str(source.resolve() / "a.jpg") or str(path) == str(source / "a.jpg"):
            raise TimeoutError("hd")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(preview.os, "stat", slow)
    assert [get(srv, r) for r in routes] == [(200, None)] * 3


def test_a_folder_out_of_reach_says_so_and_not_that_the_photo_is_gone(shoot, tmp_path):
    srv, source, routes, _ = shoot
    shutil.move(source, tmp_path / "outra")
    assert [get(srv, r) for r in routes] == [(400, preview.MISSING_FOLDER_TEXT)] * 3


def test_after_reopening_the_saved_check_spares_the_reading(shoot, monkeypatch):
    srv, _source, routes, rev = shoot
    rev.verify_sources()  # what continuing a session does: size and date saved
    srv.cache._digests.clear()  # a new process knows nothing in memory

    def read(path):
        raise AssertionError("read again")

    monkeypatch.setattr(preview, "digest", read)
    assert [get(srv, r) for r in routes] == [(200, None)] * 3
