"""F27: update check and apply, with a fake transport (no network)."""

import hashlib
import http.client
import io
import json

import pytest

from fotolote import update
from fotolote.update import Response, Updater, UpdateRefused

REPO = "dona/fotolote"
REPO_ID = 4242
PREFIX = "https://github.com/dona/fotolote/releases/download/"
API = f"https://api.github.com/repositories/{REPO_ID}/releases/latest"
DL = PREFIX + "v0.2.0/"
EXE = DL + "Fotolote-Setup-0.2.0.exe"
SHA = EXE + ".sha256"
BLOB = b"MZ" + b"installer-bytes" * 50
BLOB_HASH = hashlib.sha256(BLOB).hexdigest()


def release(tag="v0.2.0", **extra):
    ver = tag.lstrip("v")
    data = {
        "tag_name": tag,
        "draft": False,
        "prerelease": False,
        "body": "Novidades\r\n- melhor corte <script>alert(1)</script>\x07",
        "assets": [
            {
                "name": f"Fotolote-Setup-{ver}.exe",
                "browser_download_url": DL + f"Fotolote-Setup-{ver}.exe",
                "size": len(BLOB),
            },
            {
                "name": f"Fotolote-Setup-{ver}.exe.sha256",
                "browser_download_url": DL + f"Fotolote-Setup-{ver}.exe.sha256",
                "size": 90,
            },
        ],
    }
    data.update(extra)
    return data


def ok(body, headers=None, status=200):
    if isinstance(body, str):
        body = body.encode()
    elif not isinstance(body, bytes):
        body = json.dumps(body).encode()
    return Response(status, headers or {}, io.BytesIO(body))


class Fake:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def __call__(self, url, timeout, headers):
        self.calls.append((url, timeout, dict(headers)))
        route = self.routes[url]
        if isinstance(route, Exception):
            raise route
        return route() if callable(route) else route


def full_routes(rel=None, blob=BLOB, sha=None, extra=None):
    routes = {
        API: lambda: ok(rel or release()),
        EXE: lambda: ok(blob, {"content-length": str(len(blob))}),
        SHA: lambda: ok(f"{sha or hashlib.sha256(blob).hexdigest()}  Fotolote-Setup-0.2.0.exe\n"),
    }
    routes.update(extra or {})
    return routes


# ------------------------------------------------------------------ versions and hosts


def test_parse_version_and_comparison():
    assert update.parse_version("v1.2.3") == (1, 2, 3)
    assert update.parse_version("0.10.0") == (0, 10, 0)
    for bad in ("1.2", "1.2.3-rc1", "abc", "", None, "1.2.3.4", "v1.x.3"):
        assert update.parse_version(bad) is None
    assert update.is_newer("0.10.0", "0.9.9")
    assert not update.is_newer("0.1.0", "0.1.0")
    assert not update.is_newer("0.0.9", "0.1.0")


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.github.com/repos/x/y/releases/latest", True),
        ("https://github.com/x/y/releases/download/v1/a.exe", True),
        ("https://objects.githubusercontent.com/abc", True),
        ("https://release-assets.githubusercontent.com/abc", True),
        ("http://github.com/x", False),
        ("https://evil.example.com/x", False),
        ("https://github.com.evil.com/x", False),
        ("https://user@github.com@evil.com/x", False),
        ("https://githubusercontent.com/x", False),
        ("ftp://github.com/x", False),
        ("", False),
    ],
)
def test_allowed_url(url, expected):
    assert update.allowed_url(url) is expected


# ------------------------------------------------------------------ latest_release


def check(routes, current="0.1.0"):
    fake = Fake(routes)
    return update.latest_release(current, fake, repo_id=REPO_ID, prefix=PREFIX), fake


def test_newer_release_is_reported_with_plain_notes():
    found, fake = check(full_routes())
    assert found["version"] == "0.2.0"
    assert found["installer_url"] == EXE and found["hash_url"] == SHA
    assert "<script>" in found["notes"]  # kept as text; the screen shows it as text
    assert "\x07" not in found["notes"] and "\r" not in found["notes"]
    url, timeout, headers = fake.calls[0]
    assert url == API and timeout <= 5
    assert headers == {"User-Agent": "Fotolote/" + update.__version__}


def test_same_or_older_release_is_silent():
    assert check(full_routes(), "0.2.0")[0] is None
    assert check(full_routes(), "0.3.0")[0] is None


def test_prerelease_and_draft_are_ignored():
    assert check(full_routes(release(prerelease=True)))[0] is None
    assert check(full_routes(release(draft=True)))[0] is None
    assert check(full_routes(release("v0.2.0-rc1")))[0] is None


def test_malformed_answers_are_silent_and_logged(caplog):
    for body in (b"not json", b"[]", b'{"tag_name": 5}', b'{"tag_name": "v0.2.0", "assets": 3}'):
        assert check({API: lambda body=body: ok(body)})[0] is None
    assert "Resposta de versão inválida" in caplog.text


def test_release_without_installer_or_with_foreign_asset_is_silent():
    rel = release()
    rel["assets"] = rel["assets"][1:]
    assert check(full_routes(rel))[0] is None
    rel = release()
    rel["assets"][0]["browser_download_url"] = "https://evil.example.com/x.exe"
    assert check(full_routes(rel))[0] is None


def test_timeout_dns_and_http_errors_are_silent():
    assert check({API: TimeoutError("lento")})[0] is None
    assert check({API: OSError("sem internet")})[0] is None
    assert check({API: lambda: ok(b"{}", status=500)})[0] is None
    assert check({API: lambda: ok(b"{}", status=403)})[0] is None


def test_redirect_inside_allowed_hosts_is_followed_and_foreign_one_refused():
    hop = "https://objects.githubusercontent.com/zzz"
    routes = full_routes(extra={API: lambda: ok(b"", {"location": hop}, 302)})
    routes[hop] = lambda: ok(release())
    assert check(routes)[0]["version"] == "0.2.0"
    evil = {API: lambda: ok(b"", {"location": "https://evil.example.com/x"}, 302)}
    found, fake = check(evil)
    assert found is None and [c[0] for c in fake.calls] == [API]


def test_redirect_loop_is_cut():
    routes = {API: lambda: ok(b"", {"location": API}, 302)}
    found, fake = check(routes)
    assert found is None and len(fake.calls) <= 6


def test_default_constants_pin_the_repository_by_numeric_id():
    assert update.UPDATE_REPO_ID == 1504634760
    assert update.DOWNLOAD_PREFIX == f"https://github.com/{update.UPDATE_REPO}/releases/download/"
    seen = []

    def transport(url, timeout, headers):
        seen.append(url)
        raise OSError("sem rede")

    update.latest_release("0.1.0", transport)
    assert seen == ["https://api.github.com/repositories/1504634760/releases/latest"]


@pytest.mark.parametrize(
    "link",
    [
        "https://github.com/evil/fotolote/releases/download/v0.2.0/{n}",
        "https://github.com/dona/fotolote2/releases/download/v0.2.0/{n}",
        "https://github.com/dona/fotolote/releases/downloadX/v0.2.0/{n}",
        "https://github.com/dona/fotolote/archive/{n}",
        "https://objects.githubusercontent.com/abc/{n}",
        "http://github.com/dona/fotolote/releases/download/v0.2.0/{n}",
    ],
)
def test_asset_from_another_repository_or_owner_is_refused(link):
    for index in (0, 1):  # the installer and its hash file
        rel = release()
        rel["assets"][index]["browser_download_url"] = link.format(n=rel["assets"][index]["name"])
        assert check(full_routes(rel))[0] is None


def test_notes_lose_bidirectional_marks():
    rel = release(body="a\u202eb\u2066c\u2069d\u202ae")
    assert check(full_routes(rel))[0]["notes"] == "abcde"


class Bomb:
    def __init__(self, exc):
        self.exc = exc

    def read(self, n=-1):
        raise self.exc


@pytest.mark.parametrize(
    "exc", [http.client.IncompleteRead(b"x"), RuntimeError("estranho"), KeyError("k")]
)
def test_unexpected_errors_while_reading_the_answer_are_silent(exc, caplog):
    caplog.set_level("INFO")
    assert check({API: lambda: Response(200, {}, Bomb(exc))})[0] is None
    assert type(exc).__name__ in caplog.text


def test_absurdly_nested_json_is_silent_and_the_check_thread_survives(tmp_path):
    deep = b"[" * 200000
    updater, *_ = make(tmp_path, {API: lambda: ok(deep)})
    updater.start_check().join(5)
    assert updater.state()["nova"] is None


def test_unexpected_error_in_the_check_thread_leaves_no_news(tmp_path, monkeypatch):
    updater, *_ = make(tmp_path)

    def boom(*args, **kwargs):
        raise RuntimeError("inesperado")

    monkeypatch.setattr(update, "latest_release", boom)
    errors = []
    monkeypatch.setattr("threading.excepthook", lambda args: errors.append(args))
    updater.start_check().join(5)
    assert errors == [] and updater.state()["nova"] is None


def test_oversized_answer_is_refused():
    big = b"{" + b" " * (update.MAX_JSON_BYTES + 10) + b"}"
    assert check({API: lambda: ok(big)})[0] is None


# ------------------------------------------------------------------ preferences


def test_preference_defaults_on_and_round_trips(tmp_path):
    assert update.load_preference(tmp_path) is True
    update.save_preference(tmp_path, False)
    assert update.load_preference(tmp_path) is False
    update.save_preference(tmp_path, True)
    assert update.load_preference(tmp_path) is True
    (tmp_path / update.CONFIG_NAME).write_text("lixo", encoding="utf-8")
    assert update.load_preference(tmp_path) is True


# ------------------------------------------------------------------ Updater


def make(tmp_path, routes=None, *, busy=None, platform="win32", frozen=True, **kw):
    fake = Fake(routes if routes is not None else full_routes())
    launched, stopped = [], []
    updater = Updater(
        tmp_path,
        "0.1.0",
        transport=fake,
        repo=REPO,
        repo_id=REPO_ID,
        download_prefix=PREFIX,
        platform=platform,
        frozen=frozen,
        busy=busy or (lambda: None),
        launch=launched.append,
        stop=lambda: stopped.append(1),
        **kw,
    )
    return updater, fake, launched, stopped


def test_state_without_check_has_no_new_version(tmp_path):
    updater, fake, *_ = make(tmp_path)
    state = updater.state()
    assert state["versao_atual"] == "0.1.0" and state["nova"] is None
    assert state["pode_atualizar"] is False and state["procurar"] is True
    assert fake.calls == []


def test_background_check_finds_update_and_never_blocks_open(tmp_path):
    updater, _fake, *_ = make(tmp_path)
    updater.start_check().join(5)
    state = updater.state()
    assert state["nova"]["versao"] == "0.2.0" and "melhor corte" in state["nova"]["notas"]
    assert state["pode_atualizar"] is True and state["motivo"] is None


def test_preference_off_means_zero_network_calls(tmp_path):
    update.save_preference(tmp_path, False)
    updater, fake, *_ = make(tmp_path)
    assert updater.start_check() is None
    assert fake.calls == [] and updater.state()["procurar"] is False


def test_turning_preference_on_checks_and_off_forgets(tmp_path):
    update.save_preference(tmp_path, False)
    updater, _fake, *_ = make(tmp_path)
    updater.set_preference(True).join(5)
    assert updater.state()["nova"] is not None and update.load_preference(tmp_path) is True
    assert updater.set_preference(False) is None
    assert updater.state()["nova"] is None and update.load_preference(tmp_path) is False


def test_no_transport_never_touches_network(tmp_path):
    updater = Updater(tmp_path, "0.1.0", transport=None)
    assert updater.start_check() is None and updater.state()["nova"] is None


def test_check_failure_is_swallowed(tmp_path):
    updater, *_ = make(tmp_path, {API: OSError("sem rede")})
    updater.start_check().join(5)
    assert updater.state()["nova"] is None


def checked(tmp_path, routes=None, **kw):
    made = make(tmp_path, routes, **kw)
    made[0].start_check().join(5)
    return made


def test_apply_downloads_verifies_launches_and_stops(tmp_path):
    updater, fake, launched, stopped = checked(tmp_path)
    result = updater.apply()
    target = tmp_path / "atualizacoes" / "Fotolote-Setup-0.2.0.exe"
    assert target.read_bytes() == BLOB
    assert launched == [target] and stopped == [1]
    assert "texto" in result
    assert not list((tmp_path / "atualizacoes").glob("*.part"))
    assert all(h == {"User-Agent": "Fotolote/" + update.__version__} for _, _, h in fake.calls)


@pytest.mark.parametrize("reason", ["gravação", "fila"])
def test_apply_refused_while_busy_and_downloads_nothing(tmp_path, reason):
    updater, fake, launched, stopped = checked(tmp_path, busy=lambda: f"Há {reason} em andamento.")
    before = len(fake.calls)
    with pytest.raises(UpdateRefused, match=reason):
        updater.apply()
    assert len(fake.calls) == before and launched == [] and stopped == []
    assert updater.state()["pode_atualizar"] is False


def test_apply_refused_when_work_starts_during_download(tmp_path):
    answers = iter([None, "Há gravação em andamento."])
    updater, _, launched, stopped = checked(tmp_path, busy=lambda: next(answers, "Há gravação."))
    with pytest.raises(UpdateRefused):
        updater.apply()
    assert launched == [] and stopped == []


def test_wrong_hash_deletes_and_refuses(tmp_path):
    updater, _, launched, _ = checked(tmp_path, full_routes(sha="0" * 64))
    with pytest.raises(UpdateRefused, match="conferir"):
        updater.apply()
    assert launched == [] and not list((tmp_path / "atualizacoes").glob("*"))


def test_missing_or_malformed_hash_refuses(tmp_path):
    for sha_route in (
        OSError("sem arquivo"),
        lambda: ok(b"", status=404),
        lambda: ok(b"nao-e-hash"),
    ):
        updater, _, launched, _ = checked(tmp_path, full_routes(extra={SHA: sha_route}))
        with pytest.raises(UpdateRefused):
            updater.apply()
        assert launched == [] and not list((tmp_path / "atualizacoes").glob("*.exe"))


@pytest.mark.parametrize("exc", [http.client.IncompleteRead(b"x"), RuntimeError("estranho")])
def test_download_broken_midway_leaves_no_part_and_refuses(tmp_path, exc):
    class Midway:
        sent = False

        def read(self, n=-1):
            if not self.sent:
                self.sent = True
                return b"M" * 100
            raise exc

    broken = lambda: Response(200, {}, Midway())
    updater, _, launched, _ = checked(tmp_path, full_routes(extra={EXE: broken}))
    with pytest.raises(UpdateRefused):
        updater.apply()
    assert launched == [] and not list((tmp_path / "atualizacoes").glob("*"))


def test_replace_failure_is_refused_in_plain_words(tmp_path, monkeypatch):
    updater, _, launched, stopped = checked(tmp_path)

    def locked(src, dst):
        raise PermissionError("em uso")

    monkeypatch.setattr(update.os, "replace", locked)
    with pytest.raises(UpdateRefused):
        updater.apply()
    assert launched == [] and stopped == []
    assert not list((tmp_path / "atualizacoes").glob("*.part"))


def test_route_always_answers_even_on_an_unexpected_error(tmp_path, monkeypatch):
    updater, *_ = checked(tmp_path)

    def boom():
        raise RuntimeError("inesperado")

    monkeypatch.setattr(updater, "apply", boom)
    status, body = update.handle(updater, "POST", "/api/update/apply", {})
    assert status == 409 and "inesperado" not in body["erro"] and "Traceback" not in body["erro"]


def test_old_part_files_are_erased_at_apply_and_pruned(tmp_path):
    folder = tmp_path / "atualizacoes"
    folder.mkdir()
    (folder / "Fotolote-Setup-0.0.9.exe.part").write_bytes(b"x" * 10)
    (folder / "Fotolote-Setup-0.2.0.exe.part").write_bytes(b"old")
    updater, *_ = checked(tmp_path)
    updater.apply()
    assert sorted(p.name for p in folder.iterdir()) == ["Fotolote-Setup-0.2.0.exe"]
    (folder / "Fotolote-Setup-0.3.0.exe.part").write_bytes(b"x")
    updater._prune("Fotolote-Setup-0.2.0.exe")
    assert not list(folder.glob("*.part"))


def test_work_starting_right_before_the_launch_cancels_the_update(tmp_path):
    answers = iter([None, None, "Há gravação em andamento."])
    updater, _, launched, stopped = checked(tmp_path, busy=lambda: next(answers, "Há gravação."))
    with pytest.raises(UpdateRefused, match="gravação"):
        updater.apply()
    assert launched == [] and stopped == []


@pytest.mark.parametrize(
    "text,accepted",
    [
        (BLOB_HASH + "  Fotolote-Setup-0.2.0.exe\n", True),
        (BLOB_HASH + " *Fotolote-Setup-0.2.0.exe", True),
        (BLOB_HASH.upper() + "\n", True),
        (BLOB_HASH, True),
        (BLOB_HASH + "0" * 64, False),
        (BLOB_HASH + "  OUTRO.exe", False),
        (BLOB_HASH + "  Fotolote-Setup-0.2.0.exe extra", False),
        ("x" + BLOB_HASH, False),
        (BLOB_HASH + "\n" + BLOB_HASH, False),
    ],
)
def test_hash_file_must_match_the_whole_format(tmp_path, text, accepted):
    updater, _, launched, _ = checked(tmp_path, full_routes(extra={SHA: lambda: ok(text)}))
    if accepted:
        updater.apply()
        assert launched
    else:
        with pytest.raises(UpdateRefused):
            updater.apply()
        assert launched == []


def test_truncated_download_is_refused(tmp_path):
    short = lambda: ok(BLOB[:50], {"content-length": str(len(BLOB))})
    updater, _, launched, _ = checked(tmp_path, full_routes(extra={EXE: short}))
    with pytest.raises(UpdateRefused):
        updater.apply()
    assert launched == [] and not list((tmp_path / "atualizacoes").glob("*"))


def test_download_above_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(update, "MAX_INSTALLER_BYTES", 100)
    updater, _, launched, _ = checked(tmp_path)
    with pytest.raises(UpdateRefused):
        updater.apply()
    assert launched == [] and not list((tmp_path / "atualizacoes").glob("*"))


def test_download_network_failure_is_refused_in_plain_words(tmp_path):
    updater, _, launched, _ = checked(tmp_path, full_routes(extra={EXE: TimeoutError("x")}))
    with pytest.raises(UpdateRefused, match="internet"):
        updater.apply()
    assert launched == []


def test_apply_without_a_new_version_is_refused(tmp_path):
    updater, fake, *_ = make(tmp_path)
    with pytest.raises(UpdateRefused, match="mais nova"):
        updater.apply()
    assert fake.calls == []


@pytest.mark.parametrize("platform,frozen", [("darwin", True), ("linux", True), ("win32", False)])
def test_apply_outside_installed_windows_only_explains(tmp_path, platform, frozen):
    updater, fake, launched, _ = checked(tmp_path, platform=platform, frozen=frozen)
    calls = len(fake.calls)
    state = updater.state()
    assert state["pode_atualizar"] is False and "github.com/dona/fotolote" in state["motivo"]
    with pytest.raises(UpdateRefused, match="github.com/dona/fotolote"):
        updater.apply()
    assert len(fake.calls) == calls and launched == []


def test_previous_installers_are_kept_but_pruned(tmp_path):
    folder = tmp_path / "atualizacoes"
    folder.mkdir()
    for ver in ("0.0.5", "0.0.6", "0.0.7"):
        (folder / f"Fotolote-Setup-{ver}.exe").write_bytes(b"x")
    updater, *_ = checked(tmp_path)
    updater.apply()
    names = sorted(p.name for p in folder.iterdir())
    assert names == ["Fotolote-Setup-0.0.7.exe", "Fotolote-Setup-0.2.0.exe"]
    assert updater.state()["anterior"] == "0.0.7"


def test_concurrent_apply_is_refused(tmp_path):
    updater, *_ = checked(tmp_path)
    assert updater._apply_lock.acquire(blocking=False)
    with pytest.raises(UpdateRefused, match="já"):
        updater.apply()


# ------------------------------------------------------------------ routes


def test_handle_routes(tmp_path):
    updater, *_ = checked(tmp_path)
    status, body = update.handle(updater, "GET", "/api/update", {})
    assert status == 200 and body["nova"]["versao"] == "0.2.0"
    assert update.handle(updater, "POST", "/api/update/apply", {})[0] == 200
    status, body = update.handle(updater, "POST", "/api/update/preference", {"procurar": False})
    assert status == 200 and body["procurar"] is False and body["nova"] is None
    assert update.handle(updater, "POST", "/api/update/preference", {"procurar": "x"})[0] == 400
    assert update.handle(updater, "POST", "/api/update/apply", {})[0] == 409
    assert update.handle(None, "GET", "/api/update", {})[1]["nova"] is None
    assert update.handle(None, "POST", "/api/update/apply", {})[0] == 409
    assert update.handle(updater, "GET", "/api/other", {}) is None
    assert update.handle(updater, "PUT", "/api/update", {}) is None


def test_handle_apply_refusal_is_409_with_plain_text(tmp_path):
    updater, *_ = checked(tmp_path, busy=lambda: "Há gravação em andamento.")
    status, body = update.handle(updater, "POST", "/api/update/apply", {})
    assert status == 409 and body["erro"] == "Há gravação em andamento."


def test_real_transport_refuses_foreign_redirect_without_calling_it():
    handler = update._NoRedirect()
    assert handler.redirect_request(None, None, 302, "x", {}, "https://evil.example.com") is None
