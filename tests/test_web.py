import hashlib
import html.parser
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from fotolote import export, tone, web
from photoqa.core import inspect as qa_inspect

FORBIDDEN_JARGON = (
    "SQLite",
    "JSON",
    "SHA-256",
    "SHA256",
    "ICC",
    "EXIF",
    "HTTP",
    "API",
    "token",
    "proxy",
    "cache",
    "linear",
    "RGB",
    "stdout",
    "stderr",
    "regex",
    "CLI",
)


class VisibleHTMLParser(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self._skip_depth += 1
            return
        for key, value in attrs:
            if key in {"aria-label", "placeholder", "title", "alt"} and value:
                self.chunks.append(value)

    def handle_endtag(self, tag):
        if tag in {"script", "style"} and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._skip_depth == 0 and data.strip():
            self.chunks.append(data.strip())


def make_photo(path, camera, capture, rgb=(125, 118, 110)):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {
            36867: capture,
            34855: 400,
            33434: 0.01,
            33437: 4.0,
            37385: 0,
            40961: 1,
            42033: f"SN-{camera}",
        }
    )
    pixels = np.empty((120, 160, 3), dtype=np.uint8)
    pixels[:] = rgb
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94, subsampling=0)


def build_folder(tmp_path):
    source = tmp_path / "fotos_ensaio"
    source.mkdir()
    for idx in range(3):
        make_photo(
            source / f"CAM1_{idx:02d}.jpg",
            "NIKON D750",
            f"2026:07:01 10:0{idx}:00",
            rgb=(110, 105, 100),
        )
    for idx in range(3):
        make_photo(
            source / f"CAM2_{idx:02d}.jpg",
            "NIKON D7000",
            f"2026:07:01 10:0{idx}:15",
            rgb=(185, 180, 170),
        )
    (source / "QUEBRADA.jpg").write_bytes(b"corrupt")
    return source


def request(url, method="GET", token=None, payload=None):
    headers = {}
    data = None
    if token is not None:
        headers["X-Fotolote-Token"] = token
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers.get("Content-Type", ""), err.read()


@pytest.fixture
def running_server(tmp_path):
    db_path = tmp_path / "local_db" / "revisao.sqlite"
    cache_dir = tmp_path / "local_cache"
    server = web.create_server(db_path, cache_dir, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, tmp_path
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_create_server_refuses_non_loopback_hosts(tmp_path):
    for bad_host in ("0.0.0.0", "", "192.168.1.10", "::"):
        with pytest.raises(ValueError):
            web.create_server(tmp_path / "db.sqlite", tmp_path / "cache", host=bad_host, port=0)


def test_api_rejects_missing_or_invalid_token(running_server):
    server, _ = running_server
    base = server.base_url

    status_no_tok, _, _ = request(f"{base}/api/sessions", method="POST", payload={})
    assert status_no_tok == 403

    status_bad_tok, _, _ = request(
        f"{base}/api/sessions", method="POST", token="errado", payload={}
    )
    assert status_bad_tok == 403

    status_root_no_tok, _, _ = request(f"{base}/")
    assert status_root_no_tok == 403


def test_ui_html_and_js_labels_have_lightroom_vocabulary_and_zero_jargon(running_server):
    server, _ = running_server
    status, ctype, raw_html = request(f"{server.base_url}/?token={server.token}")
    assert status == 200
    assert "text/html" in ctype

    html_text = raw_html.decode("utf-8")
    parser = VisibleHTMLParser()
    parser.feed(html_text)
    visible_text = "\n".join(parser.chunks)

    for step_label in (
        "1. Fotos",
        "2. Editar as fotos",
        "3. Gravar",
    ):
        assert step_label in visible_text
    assert "Conferir" not in visible_text.split("Etapas do trabalho")[1].split("Mostre")[0]

    for lr_term in (
        "Exposição",
        "Realces",
        "Sombras",
        "Brancos",
        "Pretos",
        "Temperatura",
        "Preto e Branco",
    ):
        assert lr_term in visible_text

    # Check visible HTML text and UI message literals in app.js for zero technical jargon
    js_source = web.static_asset("app.js").decode("utf-8")
    # Extract UI strings displayed via textContent / UI_TEXT / alert messages in app.js
    ui_strings = re.findall(r"""textContent\s*=\s*["'`]([^"'`]+)["'`]""", js_source)

    combined_ui = visible_text + "\n" + "\n".join(ui_strings)
    for forbidden in FORBIDDEN_JARGON:
        pattern = rf"\b{re.escape(forbidden)}\b"
        assert not re.search(pattern, combined_ui, flags=re.IGNORECASE), (
            f"Termo técnico proibido encontrado na interface: {forbidden}"
        )


def test_end_to_end_http_review_workflow(running_server):
    server, tmp_path = running_server
    base = server.base_url
    tok = server.token
    source = build_folder(tmp_path)

    # 1. Open folder -> POST /api/sessions
    code, _, body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(source), "esperar": True},
    )
    assert code in {200, 201}
    created = json.loads(body)
    sid = created["session_id"]
    assert created["summary"]["total_photos"] == 7
    assert created["summary"]["readable_photos"] == 6
    assert created["summary"]["read_failures"] == 1
    assert created["summary"]["groups_count"] == 2

    # 2. GET /api/sessions/<id>
    code, _, body = request(f"{base}/api/sessions/{sid}", token=tok)
    assert code == 200
    state = json.loads(body)
    g1, g2 = state["groups"][0], state["groups"][1]
    ref_id = g1["reference_source_id"]
    exc_id = next(m for m in g1["member_ids"] if m != ref_id)
    third_id = next(m for m in g1["member_ids"] if m not in {ref_id, exc_id})

    # Verify neighbor links exist for readable photos
    by_id = {p["id"]: p for p in state["photos"]}
    assert "prev_id" in by_id[ref_id]["neighbors"]
    assert "next_id" in by_id[ref_id]["neighbors"]

    # 3. GET preview before & after with valid sRGB ICC profile
    for variant in ("before", "after"):
        p_code, p_type, jpeg_bytes = request(
            f"{base}/api/sessions/{sid}/preview/{ref_id}?variant={variant}",
            token=tok,
        )
        assert p_code == 200
        assert "image/jpeg" in p_type
        saved = tmp_path / f"check_{variant}.jpg"
        saved.write_bytes(jpeg_bytes)
        inspected = qa_inspect(saved)
        assert inspected["icc_valid"] is True

    # 4. Individual exception ("Só esta foto")
    code, _, body = request(
        f"{base}/api/sessions/{sid}/photos/{exc_id}/controls",
        method="POST",
        token=tok,
        payload={"controls": {**tone.neutral(), "bw": True, "exposure_ev": -0.3}},
    )
    assert code == 200
    after_exc = json.loads(body)
    assert {p["id"]: p for p in after_exc["photos"]}[exc_id]["is_exception"] is True

    # 5. Preview group apply reach BEFORE applying
    code, _, body = request(
        f"{base}/api/sessions/{sid}/groups/{g1['id']}/preview-apply",
        method="POST",
        token=tok,
        payload={"controls": {**tone.neutral(), "exposure_ev": 0.5}},
    )
    assert code == 200
    reach = json.loads(body)
    assert reach["total_in_group"] == 3
    assert reach["will_update"] == 2
    assert reach["preserved_exceptions"] == 1

    # 6. Apply to group while preserving exception
    code, _, body = request(
        f"{base}/api/sessions/{sid}/groups/{g1['id']}/apply",
        method="POST",
        token=tok,
        payload={"controls": {**tone.neutral(), "exposure_ev": 0.5, "whites": 0.2}},
    )
    assert code == 200
    after_group = json.loads(body)
    photos_map = {p["id"]: p for p in after_group["photos"]}
    assert photos_map[third_id]["controls"]["exposure_ev"] == pytest.approx(0.5)
    assert photos_map[exc_id]["controls"]["bw"] is True
    assert photos_map[exc_id]["controls"]["exposure_ev"] == pytest.approx(-0.3)

    # 7. Approve photo tied to exact revision
    expected_rev = photos_map[third_id]["recipe_revision_id"]
    code, _, body = request(
        f"{base}/api/sessions/{sid}/photos/{third_id}/approval",
        method="POST",
        token=tok,
        payload={"status": "approved", "recipe_revision_id": expected_rev},
    )
    assert code == 200
    approved_map = {p["id"]: p for p in json.loads(body)["photos"]}
    assert approved_map[third_id]["approval"] == {
        "status": "approved",
        "recipe_revision_id": expected_rev,
    }

    # 8. Cross-camera merge and split
    code, _, body = request(
        f"{base}/api/sessions/{sid}/groups/merge",
        method="POST",
        token=tok,
        payload={"first_group_id": g1["id"], "second_group_id": g2["id"]},
    )
    assert code == 200
    merged = json.loads(body)
    assert len(merged["groups"]) == 1
    merged_gid = merged["groups"][0]["id"]
    split_target = merged["groups"][0]["member_ids"][3]

    code, _, body = request(
        f"{base}/api/sessions/{sid}/groups/split",
        method="POST",
        token=tok,
        payload={"group_id": merged_gid, "at_source_id": split_target},
    )
    assert code == 200
    split_res = json.loads(body)
    assert len(split_res["groups"]) == 2

    # 9. Undo last action (split -> back to 1 merged group)
    code, _, body = request(f"{base}/api/sessions/{sid}/undo", method="POST", token=tok)
    assert code == 200
    undone = json.loads(body)
    assert len(undone["groups"]) == 1

    # 10. Timer active seconds
    code, _, body = request(
        f"{base}/api/sessions/{sid}/timer",
        method="POST",
        token=tok,
        payload={"step": 2, "seconds": 14.0},
    )
    assert code == 200
    timer_res = json.loads(body)
    assert timer_res["active_seconds"]["by_step"]["2"] == pytest.approx(14.0)

    # 11. Step 4 export endpoint exists and refuses an empty request with a clear message
    exp_code, _, exp_body = request(
        f"{base}/api/sessions/{sid}/export", method="POST", token=tok, payload={}
    )
    assert exp_code == 400
    assert json.loads(exp_body)["erro"]

    # 12. Latest session resume endpoint & static assets
    latest_code, _, latest_body = request(f"{base}/api/sessions/latest", token=tok)
    assert latest_code == 200
    assert json.loads(latest_body)["session_id"] == sid

    for asset, mime in (("/static/styles.css", "text/css"), ("/static/app.js", "javascript")):
        a_code, a_type, a_body = request(f"{base}{asset}")
        assert a_code == 200
        assert mime in a_type
        assert len(a_body) > 100


def test_web_security_headers_cookie_invalid_inputs_and_cli_errors(running_server, tmp_path):
    server, _ = running_server
    base = server.base_url
    tok = server.token

    # Cookie returned by /?token=... allows reloading / with Cookie header
    req = urllib.request.Request(f"{base}/?token={tok}")
    with urllib.request.urlopen(req, timeout=5) as resp:
        set_cookie = resp.headers.get("Set-Cookie", "")
    assert "fotolote_local=" in set_cookie
    cookie_pair = set_cookie.split(";", 1)[0]
    req_cookie = urllib.request.Request(f"{base}/", headers={"Cookie": cookie_pair})
    with urllib.request.urlopen(req_cookie, timeout=5) as resp2:
        assert resp2.status == 200

    # DNS rebinding Host check
    bad_host_req = urllib.request.Request(
        f"{base}/api/sessions/latest",
        headers={"Host": "evil.example.com", "X-Fotolote-Token": tok},
    )
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        urllib.request.urlopen(bad_host_req, timeout=5)
    assert exc_info.value.code == 403

    # Invalid JSON body -> 400; empty source_dir -> 400; unknown route -> 404
    bad_json_req = urllib.request.Request(
        f"{base}/api/sessions",
        data=b"{bad-json",
        headers={"X-Fotolote-Token": tok, "Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as bad_json_err:
        urllib.request.urlopen(bad_json_req, timeout=5)
    assert bad_json_err.value.code == 400

    empty_code, _, _ = request(
        f"{base}/api/sessions", method="POST", token=tok, payload={"source_dir": ""}
    )
    assert empty_code == 400

    not_found_get, _, _ = request(f"{base}/api/desconhecido", token=tok)
    assert not_found_get == 404
    not_found_post, _, _ = request(f"{base}/api/desconhecido", method="POST", token=tok, payload={})
    assert not_found_post == 404

    # Empty latest session returns 200 with session_id=None (no browser console error)
    empty_latest_code, _, empty_latest_body = request(f"{base}/api/sessions/latest", token=tok)
    assert empty_latest_code == 200
    assert json.loads(empty_latest_body) == {"session_id": None}

    # The window and the taskbar show the program icon, not a blank one (no token needed).
    fav_code, fav_type, fav_body = request(f"{base}/favicon.ico")
    assert fav_code == 200 and fav_type == "image/x-icon"
    assert fav_body == (web.STATIC_DIR / "icone.ico").read_bytes()
    assert fav_body == (Path(__file__).parent.parent / "packaging" / "fotolote.ico").read_bytes()
    assert '<link rel="icon" href="/favicon.ico"' in (web.STATIC_DIR / "index.html").read_text(
        encoding="utf-8"
    )

    # CLI failure on invalid port prints generic error without leaking paths
    rc = web.main(
        ["--db", str(tmp_path / "x.db"), "--cache", str(tmp_path / "c"), "--port", "99999"]
    )
    assert rc == 1


def test_draft_preview_endpoint_renders_without_mutating_sqlite_state(running_server):
    server, tmp_path = running_server
    base = server.base_url
    tok = server.token
    source = build_folder(tmp_path)

    code, _, body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(source), "esperar": True},
    )
    assert code in {200, 201}
    created = json.loads(body)
    sid = created["session_id"]
    ref_id = created["groups"][0]["reference_source_id"]
    photo_before = next(p for p in created["photos"] if p["id"] == ref_id)

    # Render read-only draft preview with B&W and +1.2 EV
    draft_code, draft_type, draft_bytes = request(
        f"{base}/api/sessions/{sid}/preview/{ref_id}",
        method="POST",
        token=tok,
        payload={"controls": {"exposure_ev": 1.2, "bw": True}},
    )
    assert draft_code == 200
    assert "image/jpeg" in draft_type
    draft_file = tmp_path / "draft_preview.jpg"
    draft_file.write_bytes(draft_bytes)
    assert qa_inspect(draft_file)["icc_valid"] is True
    with Image.open(draft_file) as img:
        arr = np.asarray(img)
        assert np.allclose(arr[..., 0], arr[..., 1], atol=2)
        assert np.allclose(arr[..., 1], arr[..., 2], atol=2)

    # Verify SQLite state was NOT mutated (revision 1, is_exception False, bw False)
    _, _, state_body = request(f"{base}/api/sessions/{sid}", token=tok)
    state_after = json.loads(state_body)
    photo_after = next(p for p in state_after["photos"] if p["id"] == ref_id)
    assert photo_after["recipe_revision_id"] == photo_before["recipe_revision_id"]
    assert photo_after["revision_number"] == 1
    assert photo_after["is_exception"] is False
    assert photo_after["controls"]["bw"] is False


def test_non_adjacent_cross_camera_merge_and_error_hygiene(running_server, capsys):
    server, tmp_path = running_server
    base = server.base_url
    tok = server.token

    # Build folder with 3 distinct groups across 2 cameras (g0, g1, g2)
    source = tmp_path / "tres_grupos"
    source.mkdir()
    make_photo(source / "A1.jpg", "NIKON D750", "2026:07:01 10:00:00", rgb=(100, 95, 90))
    make_photo(source / "A2.jpg", "NIKON D750", "2026:07:01 12:30:00", rgb=(200, 195, 190))
    make_photo(source / "B1.jpg", "NIKON D7000", "2026:07:01 11:00:00", rgb=(145, 140, 135))

    code, _, body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(source), "esperar": True},
    )
    assert code == 201
    st = json.loads(body)
    assert len(st["groups"]) == 3
    g_first, g_last = st["groups"][0], st["groups"][2]
    sid = st["session_id"]

    # Merge non-adjacent groups g0 and g2 across different cameras
    m_code, _, m_body = request(
        f"{base}/api/sessions/{sid}/groups/merge",
        method="POST",
        token=tok,
        payload={"first_group_id": g_first["id"], "second_group_id": g_last["id"]},
    )
    assert m_code == 200
    merged = json.loads(m_body)
    assert len(merged["groups"]) == 2

    # Regular file as source_dir -> clean 400 JSON without leaking path or stderr traceback
    capsys.readouterr()
    regular_file = source / "A1.jpg"
    f_code, _, f_body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(regular_file)},
    )
    assert f_code == 400
    assert str(regular_file) not in f_body.decode("utf-8")

    # source_dir containing cache_dir (even when db_path is outside source_dir) -> clean 400 at session open
    container = tmp_path / "pasta_pai"
    container.mkdir()
    make_photo(container / "F1.jpg", "NIKON D750", "2026:07:01 10:00:00")
    srv_nested = web.create_server(
        tmp_path / "db_fora" / "s.sqlite",
        container / "cache_dentro",
        host="127.0.0.1",
        port=0,
    )
    t_nested = threading.Thread(target=srv_nested.serve_forever, daemon=True)
    t_nested.start()
    try:
        c_code, _, c_body = request(
            f"{srv_nested.base_url}/api/sessions",
            method="POST",
            token=srv_nested.token,
            payload={"source_dir": str(container)},
        )
    finally:
        srv_nested.shutdown()
        srv_nested.server_close()
        t_nested.join(timeout=5)
    assert c_code == 400
    assert str(container) not in c_body.decode("utf-8")
    assert capsys.readouterr().err == ""


def test_malformed_cookie_cross_origin_missing_host_and_ui_js_contracts(running_server):
    server, _ = running_server
    base = server.base_url
    tok = server.token

    # Malformed Cookie header must return 403 cleanly, never 500
    bad_cookie_req = urllib.request.Request(
        f"{base}/", headers={"Cookie": "=bad_cookie; ;; invalid"}
    )
    with pytest.raises(urllib.error.HTTPError) as cookie_err:
        urllib.request.urlopen(bad_cookie_req, timeout=5)
    assert cookie_err.value.code == 403

    # Cross-origin POST with evil Origin header -> 403
    evil_origin_req = urllib.request.Request(
        f"{base}/api/sessions",
        data=b"{}",
        headers={
            "X-Fotolote-Token": tok,
            "Content-Type": "application/json",
            "Origin": "https://evil.example",
        },
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as origin_err:
        urllib.request.urlopen(evil_origin_req, timeout=5)
    assert origin_err.value.code == 403

    # Empty Host header -> 403
    empty_host_req = urllib.request.Request(
        f"{base}/api/sessions/latest",
        headers={"Host": "", "X-Fotolote-Token": tok},
    )
    with pytest.raises(urllib.error.HTTPError) as host_err:
        urllib.request.urlopen(empty_host_req, timeout=5)
    assert host_err.value.code == 403

    # Inspect HTML & app.js contracts for non-adjacent merge selector, Lightroom highlights sign,
    # live draft preview, race-safe request counter, keyboard modifier/modal guards, and URL cleanup
    _, _, raw_html = request(f"{base}/?token={tok}")
    html_text = raw_html.decode("utf-8")
    assert 'id="filmstrip"' in html_text
    assert 'id="merge-target-select"' not in html_text

    js_source = web.static_asset("app.js").decode("utf-8")

    # 1. URL query cleanup via history.replaceState
    assert "history.replaceState" in js_source
    # 2. Live draft preview POST to /preview/ with debounce
    assert "scheduleDraftPreview" in js_source
    # 3. Lightroom highlights sign convention: negative slider -> positive highlights recovery
    assert "-Math.round(Number(c.highlights || 0) * 100)" in js_source
    assert '-(parseInt(byId("ctrl-highlights").value, 10) || 0) / 100' in js_source
    # 4. Monotonic request counter in refreshViewerImages and Step 2 readable photo fallback
    assert "viewerRequestSeq" in js_source
    assert "ensureReadableStep2Photo" in js_source
    # 5. Keyboard guards: modal open check + Escape close + modifier check + range/select focus guard
    assert 'ev.key === "Escape"' in js_source
    assert "ev.altKey" in js_source
    assert "merge-target-select" not in js_source


def test_app_js_group_sync_per_slot_blob_urls_and_empty_step3_filter():
    js_source = web.static_asset("app.js").decode("utf-8")

    # [Alto 1] Group & slider sync helper invoked in ingestSessionState and Step 2 entry (F26: step 3
    # only holds the similar photos now, so it has no photo to sync)
    assert "function syncPhotoContext(" in js_source
    ingest_block = js_source.split("function ingestSessionState(", 1)[1].split("\n  function ", 1)[
        0
    ]
    ensure_block = js_source.split("function ensureReadableStep2Photo(", 1)[1].split(
        "\n  function ", 1
    )[0]
    assert "syncPhotoContext(" in ingest_block
    assert "syncPhotoContext(" in ensure_block

    # [Baixo 3] Per-slot blob URL lifecycle (before, after, review) instead of global FIFO objectUrls[]
    assert "slotUrls" in js_source
    assert "state.objectUrls.shift()" not in js_source
    assert "setSlotImage(" in js_source

    # F26: the step 3 screen only lists similar photos, never a photo of its own
    step3_block = js_source.split("function renderStep3(", 1)[1].split("\n  function ", 1)[0]
    assert 'state.reviewFilter = "stacks"' in step3_block


def test_app_js_visible_step_photo_neighbor_filter_switch_and_pointercancel():
    js_source = web.static_asset("app.js").decode("utf-8")

    # [Médio 1] Step-aware visibleStepPhoto() guards "Não gravar" (F26) and toggleBeforeAfter
    assert "function visibleStepPhoto(" in js_source
    leave_block = js_source.split("async function toggleLeaveOutCurrent(", 1)[1].split(
        "\n  async function ", 1
    )[0]
    toggle_block = js_source.split("function toggleBeforeAfter(", 1)[1].split("byId(", 1)[0]
    assert "visibleStepPhoto()" in leave_block
    assert "visibleStepPhoto()" in toggle_block

    # F23: the filmstrip replaced the neighbor chips as the single photo selector
    assert "function renderFilmstrip(" in js_source
    assert "function renderNeighbors(" not in js_source

    # [Baixo 2] ingestSessionState clears draftDebounceTimer & pan-viewport handles pointercancel
    ingest_block = js_source.split("function ingestSessionState(", 1)[1].split("\n  function ", 1)[
        0
    ]
    assert "clearTimeout(draftDebounceTimer)" in ingest_block
    assert '"pointercancel"' in js_source


def test_stale_tab_cannot_preview_or_approve_another_revision(running_server):
    server, tmp_path = running_server
    rev = server.open_new_session(build_folder(tmp_path))
    photo = next(p for p in rev.get_state()["photos"] if p["readable"])
    source_id = photo["id"]
    previous = photo["recipe_revision_id"]
    rev.apply_individual_controls(source_id, {"exposure_ev": 1.5})
    url = f"{server.base_url}/api/sessions/{rev.session_id}"
    code, _, _ = request(f"{url}/preview/{source_id}?rev={previous}", token=server.token)
    results = [code]
    for revision in [previous, None, True]:
        code, _, _ = request(
            f"{url}/photos/{source_id}/approval",
            method="POST",
            token=server.token,
            payload={"status": "approved", "recipe_revision_id": revision},
        )
        results.append(code)
    assert results == [409, 409, 400, 400]
    assert rev.get_state()["summary"]["approved_photos"] == 0


# ----------------------------------------------------------------------------- F06: Passo 4


class Gate:
    """Render wrapper that can hold a photo in progress until the test releases it."""

    def __init__(self, blocking=True):
        self.entered = threading.Event()
        self.release = threading.Event()
        if not blocking:
            self.release.set()
        self.calls = 0

    def __call__(self, path, kind, controls):
        self.calls += 1
        self.entered.set()
        assert self.release.wait(15), "gate nunca liberado"
        return export.render_linear(path, kind, controls)


@pytest.fixture
def make_server(tmp_path):
    started = []

    def factory(**kwargs):
        server = web.create_server(
            tmp_path / "local_db" / "revisao.sqlite",
            tmp_path / "local_cache",
            host="127.0.0.1",
            port=0,
            **kwargs,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        started.append((server, thread))
        return server

    yield factory
    for server, thread in started:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def call(server, path, method="GET", payload=None):
    code, _, body = request(
        f"{server.base_url}{path}", method=method, token=server.token, payload=payload
    )
    return code, json.loads(body) if body else {}


def open_approved(server, tmp_path, approve=True):
    source = build_folder(tmp_path)
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    sid = state["session_id"]
    if approve:
        for photo in state["photos"]:
            if photo["readable"]:
                code, _ = call(
                    server,
                    f"/api/sessions/{sid}/photos/{photo['id']}/approval",
                    "POST",
                    {"status": "approved", "recipe_revision_id": photo["recipe_revision_id"]},
                )
                assert code == 200
    return sid, source


def wait_for(predicate, timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("tempo esgotado esperando a condição")


def wait_state(server, sid, *states, timeout=20.0):
    def check():
        code, body = call(server, f"/api/sessions/{sid}/export")
        assert code == 200
        return body if body["estado"] in states else None

    return wait_for(check, timeout)


def tree_hashes(folder):
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.iterdir())
        if p.is_file()
    }


def body_options(dest, **extra):
    return {"destino": str(dest), "perfil": "pen_drive", "impressao": False, **extra}


def test_export_estimate_reports_photos_sizes_and_plain_text(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    code, body = call(server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(dest))
    assert code == 200
    assert body["fotos"] == 6
    assert body["aprovadas"] == 6
    assert body["bytes_estimados"] > 0
    assert body["bytes_livres"] > body["bytes_estimados"]
    assert body["cabe"] is True
    assert body["texto"].startswith("Serão gravadas 6 fotos")
    assert "livres" in body["texto"]
    assert str(source) not in json.dumps(body)


def test_export_estimate_texts_for_small_and_full_disks(make_server, tmp_path):
    def tiny(_path):
        return type("U", (), {"free": 10 * 1024})()

    server = make_server(export_disk_usage=tiny)
    sid, _ = open_approved(server, tmp_path)
    code, body = call(
        server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(tmp_path / "s")
    )
    assert code == 200
    assert body["cabe"] is False
    assert "espaço" in body["texto"]
    assert "KB" in body["texto"]
    code, body = call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "s"))
    assert code == 400
    assert "espaço" in body["erro"]
    assert not (tmp_path / "s").exists()


def test_export_estimate_and_start_validate_input_with_portuguese_errors(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    base_path = f"/api/sessions/{sid}/export"
    for route in (base_path + "/estimate", base_path):
        for payload in (
            body_options("/tmp/a\x00b"),
            body_options("/tmp/a\x07b"),
            body_options(source),  # same as the originals
            body_options(source / "sub"),  # inside the originals
            body_options(""),
            body_options(tmp_path / "x", perfil="desconhecido"),
            body_options(tmp_path / "x", perfil=["a"]),
            body_options(tmp_path / "x", impressao="sim"),
            body_options(tmp_path / "x", copyright=12),
            body_options(tmp_path / "x", creator="a" * 500),
            body_options(tmp_path / "x", creator="a\x00b"),
            {"perfil": "pen_drive"},
            {"destino": 5},
        ):
            code, body = call(server, route, "POST", payload)
            if route.endswith("/estimate"):
                assert code == 200, (route, payload)
                assert body["cabe"] is False and body["fotos"] == 0
                assert body["texto"] == body["erro"]
            else:
                assert code == 400, (route, payload)
            assert body["erro"]
            assert str(source) not in body["erro"]
            assert "Traceback" not in body["erro"]
    assert not (tmp_path / "x").exists()
    assert not (source / "sub").exists()
    file_dest = tmp_path / "arquivo.txt"
    file_dest.write_text("x")
    code, body = call(server, base_path, "POST", body_options(file_dest))
    assert code == 400 and "pasta" in body["erro"]
    code, body = call(
        server, "/api/sessions/naoexiste/export/estimate", "POST", body_options("/tmp/zz")
    )
    assert code == 400


def test_export_with_nothing_to_record_is_refused_and_approval_is_not_needed(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path, approve=False)  # nobody approves anything
    code, body = call(
        server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(tmp_path / "saida")
    )
    assert code == 200 and body["fotos"] == 6 and "aprovada" not in body["texto"]
    state = call(server, f"/api/sessions/{sid}")[1]
    for photo in state["photos"]:  # leave every photo out: nothing is left to record
        code, _ = call(
            server, f"/api/sessions/{sid}/photos/{photo['id']}/left-out", "POST", {"fora": True}
        )
        assert code == (200 if photo["readable"] else 400)
    code, body = call(
        server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida")
    )
    assert code == 400
    assert "ficaram de fora" in body["erro"] and "aprovad" not in body["erro"]
    assert not (tmp_path / "saida").exists()
    code, body = call(
        server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(tmp_path / "saida")
    )
    assert code == 200 and body["fotos"] == 0 and body["aprovadas"] == 0
    assert "ficaram de fora" in body["texto"]


def test_export_status_is_none_before_any_export(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    code, body = call(server, f"/api/sessions/{sid}/export")
    assert code == 200
    assert body["estado"] == "nenhuma"
    assert body["falhas"] == []
    assert body["resumo"]["a_exportar"] == 6
    assert body["resumo"]["exportadas"] == 0


def test_export_runs_in_background_and_writes_valid_files_without_touching_sources(
    make_server, tmp_path
):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    before = tree_hashes(source)
    dest = tmp_path / "saida"
    code, body = call(
        server,
        f"/api/sessions/{sid}/export",
        "POST",
        body_options(dest, copyright="(c) Fotografa", creator="Maria Souza"),
    )
    assert code == 202
    assert body["estado"] == "em_andamento"
    final = wait_state(server, sid, "concluida")
    assert final["resumo"]["exportadas"] == 6
    assert final["resumo"]["a_exportar"] == 0
    assert final["resumo"]["pendentes"] == 0
    assert final["resumo"]["falhas"] == 1  # the unreadable original
    assert final["resumo"]["versoes_anteriores"] == 0
    assert final["perfil"] == "pen_drive"
    assert final["impressao"] is False
    assert final["falhas"] == []
    outputs = sorted(dest.glob("*.jpg"))
    assert len(outputs) == 6
    assert not list(dest.glob(".fotolote-*"))
    for out in outputs:
        report = qa_inspect(out)
        assert report["icc_valid"] is True
        assert out.read_bytes().count(b"Maria Souza") >= 1
    assert tree_hashes(source) == before
    assert str(source) not in json.dumps(final)


def test_export_print_option_changes_the_output_and_stays_valid(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    normal, print_dir = tmp_path / "normal", tmp_path / "lab"
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(normal))
    assert code == 202
    wait_state(server, sid, "concluida")
    code, _ = call(
        server,
        f"/api/sessions/{sid}/export",
        "POST",
        body_options(print_dir, impressao=True, perfil="banlek"),
    )
    assert code == 202
    final = wait_state(server, sid, "concluida")
    assert final["impressao"] is True
    assert final["perfil"] == "banlek"
    first = min(normal.glob("*.jpg"))
    second = print_dir / first.name
    assert qa_inspect(second)["icc_valid"] is True
    assert first.read_bytes() != second.read_bytes()
    assert b"Adobe RGB" in second.read_bytes()


def test_export_simultaneous_start_is_refused_with_409(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    assert call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))[0] == 202
    assert gate.entered.wait(10)
    code, body = call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert code == 409
    assert "andamento" in body["erro"]
    code, body = call(
        server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "outra")
    )
    assert code == 409
    assert not (tmp_path / "outra").exists()
    code, body = call(server, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 409
    status = call(server, f"/api/sessions/{sid}/export")[1]
    assert status["estado"] == "em_andamento"
    gate.release.set()
    wait_state(server, sid, "concluida")


def test_export_concurrent_starts_launch_exactly_one_job(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    codes = []

    def start(n):
        codes.append(
            call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / f"d{n}"))[0]
        )

    threads = [threading.Thread(target=start, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    gate.release.set()
    assert sorted(codes).count(202) == 1
    assert all(c in {202, 409} for c in codes)
    wait_state(server, sid, "concluida")


def test_export_pause_then_resume_continues_the_same_job(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert gate.entered.wait(10)
    code, body = call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    assert code == 200
    assert body["estado"] == "em_andamento" and body["pausando"] is True
    gate.release.set()
    paused = wait_state(server, sid, "pausada")
    assert paused["motivo_pausa"]
    assert paused["resumo"]["exportadas"] == 1
    assert paused["resumo"]["a_exportar"] == 5
    first = sorted(dest.glob("*.jpg"))
    assert len(first) == 1
    stat = first[0].stat()
    first_bytes = first[0].read_bytes()
    job = paused["job"]
    code, _ = call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    assert code == 409
    code, body = call(server, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 202
    final = wait_state(server, sid, "concluida")
    assert final["job"] == job
    assert final["resumo"]["exportadas"] == 6
    assert len(list(dest.glob("*.jpg"))) == 6
    assert first[0].read_bytes() == first_bytes
    assert first[0].stat().st_mtime_ns == stat.st_mtime_ns


def test_export_cancel_running_job_keeps_finished_photos_and_blocks_resume(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    assert call(server, f"/api/sessions/{sid}/export/cancel", "POST", {})[0] == 409
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert gate.entered.wait(10)
    code, _ = call(server, f"/api/sessions/{sid}/export/cancel", "POST", {})
    assert code == 200
    gate.release.set()
    cancelled = wait_state(server, sid, "cancelada")
    assert cancelled["resumo"]["exportadas"] == 1
    assert len(list(dest.glob("*.jpg"))) == 1
    assert call(server, f"/api/sessions/{sid}/export/resume", "POST", {})[0] == 409


def test_export_cancel_of_paused_job_without_thread(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert gate.entered.wait(10)
    call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    gate.release.set()
    wait_state(server, sid, "pausada")
    code, body = call(server, f"/api/sessions/{sid}/export/cancel", "POST", {})
    assert code == 200
    assert body["estado"] == "cancelada"
    assert call(server, f"/api/sessions/{sid}/export/resume", "POST", {})[0] == 409


def test_export_pause_and_resume_without_export_are_refused(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    for action in ("pause", "resume", "cancel"):
        code, body = call(server, f"/api/sessions/{sid}/export/{action}", "POST", {})
        assert code == 409
        assert body["erro"]


def test_export_routes_require_token_host_and_origin(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    base = server.base_url
    routes = [
        ("POST", f"/api/sessions/{sid}/export/estimate"),
        ("POST", f"/api/sessions/{sid}/export"),
        ("GET", f"/api/sessions/{sid}/export"),
        ("POST", f"/api/sessions/{sid}/export/pause"),
        ("POST", f"/api/sessions/{sid}/export/resume"),
        ("POST", f"/api/sessions/{sid}/export/cancel"),
    ]
    for method, path in routes:
        payload = body_options(tmp_path / "nao") if method == "POST" else None
        assert request(base + path, method, None, payload)[0] == 403
        assert request(base + path, method, "errado" * 4, payload)[0] == 403
        headers = {"X-Fotolote-Token": server.token}
        data = json.dumps(payload).encode() if payload is not None else None
        for extra in ({"Host": "evil.example.com"}, {"Origin": "https://evil.example"}):
            if "Origin" in extra and method == "GET":
                continue
            req = urllib.request.Request(
                base + path, data=data, headers={**headers, **extra}, method=method
            )
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=5)
            assert err.value.code == 403
    assert not (tmp_path / "nao").exists()


def test_export_failure_list_has_names_and_plain_reasons_without_paths(make_server, tmp_path):
    def broken(path, kind, controls):
        if path.name.startswith("CAM2_01"):
            raise RuntimeError(f"falhou em {path}")
        return export.render_linear(path, kind, controls)

    server = make_server(export_render=broken)
    sid, source = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    final = wait_state(server, sid, "concluida")
    assert [f["nome"] for f in final["falhas"]] == ["CAM2_01.jpg"]
    assert final["falhas"][0]["motivo"]
    assert "reserv" not in json.dumps(final, ensure_ascii=False)
    assert str(source) not in json.dumps(final)
    assert "RuntimeError" not in final["falhas"][0]["motivo"]
    assert final["resumo"]["exportadas"] == 5


def test_export_status_never_leaks_internal_reservation_markers(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert gate.entered.wait(10)
    mid = call(server, f"/api/sessions/{sid}/export")[1]
    assert mid["estado"] == "em_andamento"
    assert mid["falhas"] == []
    gate.release.set()
    wait_state(server, sid, "concluida")


def test_export_survives_server_restart_and_resumes_without_rewriting(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, source = open_approved(server, tmp_path)
    before_sources = tree_hashes(source)
    dest = tmp_path / "saida"
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest, creator="Ana"))
    assert gate.entered.wait(10)
    call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    gate.release.set()
    paused = wait_state(server, sid, "pausada")
    done = sorted(dest.glob("*.jpg"))
    assert len(done) == 1
    snapshot = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in done}
    server.shutdown()
    server.server_close()

    # the database says the job was running when the process died
    with closing(sqlite3.connect(tmp_path / "local_db" / "revisao.sqlite")) as conn, conn:
        conn.execute("UPDATE export_jobs SET state = 'em_andamento', pause_reason = NULL")

    second = make_server()
    status = call(second, f"/api/sessions/{sid}/export")[1]
    assert status["estado"] == "pausada"
    assert "interrompida" in status["motivo_pausa"]
    assert status["job"] == paused["job"]
    assert status["resumo"]["exportadas"] == 1
    code, _ = call(second, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 202
    final = wait_state(second, sid, "concluida")
    assert final["resumo"]["exportadas"] == 6
    assert len(list(dest.glob("*.jpg"))) == 6
    for name, (data, mtime) in snapshot.items():
        assert (dest / name).read_bytes() == data
        assert (dest / name).stat().st_mtime_ns == mtime
    assert tree_hashes(source) == before_sources


def test_export_resume_refuses_when_there_is_no_room_left(make_server, tmp_path):
    gate = Gate()
    state = {"free": 10**12}
    server = make_server(
        export_render=gate,
        export_disk_usage=lambda _p: type("U", (), {"free": state["free"]})(),
    )
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert gate.entered.wait(10)
    call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    gate.release.set()
    wait_state(server, sid, "pausada")
    state["free"] = 1024
    code, body = call(server, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 400 and "espaço" in body["erro"]
    assert call(server, f"/api/sessions/{sid}/export")[1]["estado"] == "pausada"


def test_export_destination_vanishing_pauses_with_reason(make_server, tmp_path):
    def vanish(path, kind, controls):
        if path.name.startswith("CAM1_01"):
            shutil_rmtree(tmp_path / "saida")
        return export.render_linear(path, kind, controls)

    server = make_server(export_render=vanish)
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    paused = wait_state(server, sid, "pausada")
    assert "destino" in paused["motivo_pausa"] or "disco" in paused["motivo_pausa"]
    assert str(tmp_path) not in paused["motivo_pausa"]


def shutil_rmtree(path):
    import shutil

    shutil.rmtree(path)


def test_unexpected_thread_error_does_not_take_the_server_down(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)

    def boom(*_args, **_kwargs):
        raise RuntimeError(f"explodiu em {tmp_path}")

    monkeypatch.setattr(export, "run_export", boom)
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert code == 202
    status = wait_for(
        lambda: (
            s
            if (s := call(server, f"/api/sessions/{sid}/export")[1])["estado"] != "em_andamento"
            else None
        )
    )
    assert status["mensagem"]
    assert str(tmp_path) not in json.dumps(status)
    assert "RuntimeError" not in json.dumps(status)
    assert call(server, f"/api/sessions/{sid}")[0] == 200
    monkeypatch.undo()
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert code == 202
    final = wait_state(server, sid, "concluida")
    assert final["mensagem"] is None


def test_unexpected_error_after_job_creation_leaves_job_resumable(
    make_server, tmp_path, monkeypatch
):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    real = export._loop

    def boom(*_a, **_k):
        raise RuntimeError("falha interna")

    monkeypatch.setattr(export, "_loop", boom)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    status = wait_for(
        lambda: (
            s
            if (s := call(server, f"/api/sessions/{sid}/export")[1])["estado"] != "em_andamento"
            else None
        )
    )
    assert status["estado"] == "pausada"
    assert "interrompida" in status["motivo_pausa"]
    assert status["mensagem"]
    monkeypatch.setattr(export, "_loop", real)
    assert call(server, f"/api/sessions/{sid}/export/resume", "POST", {})[0] == 202
    assert wait_state(server, sid, "concluida")["resumo"]["exportadas"] == 6


def test_server_close_cancels_running_export_and_joins_the_thread(tmp_path):
    gate = Gate()
    server = web.create_server(
        tmp_path / "db" / "r.sqlite", tmp_path / "c", port=0, export_render=gate
    )
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert gate.entered.wait(10)
    before = {t for t in threading.enumerate() if t.name.startswith("fotolote-export")}
    assert before
    server.shutdown()
    releaser = threading.Timer(0.3, gate.release.set)
    releaser.start()
    server.server_close()
    serving.join(5)
    assert not [t for t in threading.enumerate() if t.name.startswith("fotolote-export")]


def test_export_ui_contracts_in_html_and_js(running_server):
    server, _ = running_server
    _, _, raw_html = request(f"{server.base_url}/?token={server.token}")
    page = raw_html.decode("utf-8").replace(server.token, "")
    for element_id in (
        "export-dest-input",
        "btn-profile-pen",
        "btn-profile-banlek",
        "chk-print",
        "export-creator-input",
        "export-copyright-input",
        "btn-export-check",
        "btn-export-start",
        "btn-export-pause",
        "btn-export-resume",
        "btn-export-cancel",
        "export-progress",
    ):
        assert f'id="{element_id}"' in page
    assert 'for="export-dest-input"' in page
    assert 'for="export-creator-input"' in page
    assert 'aria-live="polite"' in page
    js_source = web.static_asset("app.js").decode("utf-8")
    assert "EXPORT-UI-BEGIN" in js_source and "EXPORT-UI-END" in js_source
    assert "confirm(" not in js_source and "alert(" not in js_source
    block = js_source.split("EXPORT-UI-BEGIN")[1].split("EXPORT-UI-END")[0]
    strings = re.findall(r"""["'`]([^"'`\n]{3,})["'`]""", block)
    visible = " ".join(strings) + " " + page
    for forbidden in (
        "sRGB",
        "Adobe RGB",
        "ICC",
        "EXIF",
        "IPTC",
        "JPEG",
        "metadados",
        "perfil de cor",
    ):
        assert forbidden.lower() not in visible.lower().replace("api/sessions", ""), forbidden


def test_export_missing_parent_folder_is_refused_with_core_message(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    for route in ("/export/estimate", "/export"):
        code, body = call(
            server, f"/api/sessions/{sid}{route}", "POST", body_options(tmp_path / "a" / "b")
        )
        assert code == (200 if route.endswith("estimate") else 400)
        assert "não encontrada" in body["erro"]
        assert str(tmp_path) not in body["erro"]


def test_export_busy_message_from_core_maps_to_409(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)

    def busy(*_a, **_k):
        raise export.ExportError(export.BUSY_MESSAGE)

    monkeypatch.setattr(web.export, "estimate", busy)
    code, body = call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "s"))
    assert code == 409
    assert body["erro"] == export.BUSY_MESSAGE


def make_orphan(server, sid):
    """Paused job whose owner died moments ago: the database still says running, lease alive."""
    rev = server.get_session(sid)
    job = rev.export_latest_job()
    rev.export_set_job_state(job["id"], "em_andamento")
    assert rev.export_acquire_lease("processo-morto", 45.0)
    return rev


def test_orphan_job_with_live_lease_waits_instead_of_failing_in_the_thread(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert gate.entered.wait(10)
    call(server, f"/api/sessions/{sid}/export/pause", "POST", {})
    gate.release.set()
    wait_state(server, sid, "pausada")
    rev = make_orphan(server, sid)
    status = call(server, f"/api/sessions/{sid}/export")[1]
    assert status["estado"] == "pausada"
    assert 0 < status["espera_segundos"] <= 45
    code, body = call(server, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 409
    assert "Aguarde cerca de" in body["erro"] and "segundos" in body["erro"]
    code, body = call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert code == 409 and "Aguarde cerca de" in body["erro"]
    assert "tente de novo" in body["erro"] and "Continuar" not in body["erro"]
    assert not [t for t in threading.enumerate() if t.name.startswith("fotolote-export")]
    rev.export_release_lease("processo-morto")
    assert call(server, f"/api/sessions/{sid}/export")[1]["espera_segundos"] == 0
    assert call(server, f"/api/sessions/{sid}/export/resume", "POST", {})[0] == 202
    assert wait_state(server, sid, "concluida")["resumo"]["exportadas"] == 6


def test_export_status_has_zero_wait_when_nothing_is_stuck(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    assert call(server, f"/api/sessions/{sid}/export")[1]["espera_segundos"] == 0


def test_server_close_with_stuck_render_does_not_close_the_session_under_the_thread(tmp_path):
    gate = Gate()
    server = web.create_server(
        tmp_path / "db" / "r.sqlite",
        tmp_path / "c",
        port=0,
        export_render=gate,
        export_join_seconds=0.2,
    )
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    sid, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    assert gate.entered.wait(10)
    rev = server.get_session(sid)
    server.shutdown()
    started = time.monotonic()
    server.server_close()
    assert time.monotonic() - started < 5
    serving.join(5)
    # the thread is still mid-photo: its session must still be usable (not closed under it)
    assert rev.export_latest_job()["id"]
    gate.release.set()
    wait_for(lambda: not [t for t in threading.enumerate() if t.name.startswith("fotolote-export")])
    job = rev.export_latest_job()
    assert job["state"] == "pausada"  # resumable, not cancelled
    assert server.exports.diagnostics.get(sid) is None
    rev.close()


def test_unexpected_thread_error_records_only_the_exception_type_name(
    make_server, tmp_path, monkeypatch
):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)

    def boom(*_a, **_k):
        raise RuntimeError(f"segredo em {tmp_path}")

    monkeypatch.setattr(export, "run_export", boom)
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "saida"))
    wait_for(lambda: server.exports.diagnostics.get(sid))
    assert server.exports.diagnostics[sid] == "RuntimeError"
    assert "RuntimeError" not in json.dumps(call(server, f"/api/sessions/{sid}/export")[1])


def test_start_computes_the_estimate_once(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    real = export.estimate
    calls = []

    def counting(*a, **k):
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(web.export, "estimate", counting)
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "s"))
    assert code == 202
    wait_state(server, sid, "concluida")
    assert len(calls) == 1


def test_export_status_never_returns_a_job_from_another_session(make_server, tmp_path):
    server = make_server()
    first, _ = open_approved(server, tmp_path)
    call(server, f"/api/sessions/{first}/export", "POST", body_options(tmp_path / "saida"))
    wait_state(server, first, "concluida")
    other = tmp_path / "outras_fotos"
    other.mkdir()
    make_photo(other / "X_00.jpg", "NIKON D750", "2026:07:02 10:00:00")
    code, state = call(server, "/api/sessions", "POST", {"source_dir": str(other), "esperar": True})
    assert code == 201 and state["session_id"] != first
    second = state["session_id"]
    status = call(server, f"/api/sessions/{second}/export")[1]
    assert status["estado"] == "nenhuma"
    assert status["job"] is None and status["destino"] is None
    assert status["resumo"]["exportadas"] == 0
    again = call(server, f"/api/sessions/{first}/export")[1]
    assert again["estado"] == "concluida" and again["destino"].endswith("saida")


# ---------------------------------------------------------------- F08: picker, shutdown, diagnostics


def _serve(tmp_path, **kwargs):
    server = web.create_server(
        tmp_path / "local_db" / "revisao.sqlite", tmp_path / "local_cache", port=0, **kwargs
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _post(server, path, payload=None, token="__ok__"):
    token = server.token if token == "__ok__" else token
    status, _, raw = request(f"{server.base_url}{path}", "POST", token, payload or {})
    return status, json.loads(raw.decode("utf-8"))


def test_pick_folder_route_returns_the_chosen_path_only_with_token(tmp_path):
    chosen = tmp_path / "Fotos do Evento é"
    chosen.mkdir()
    server, thread = _serve(tmp_path, folder_picker=lambda: str(chosen))
    try:
        assert _post(server, "/api/pick-folder", token=None)[0] == 403
        assert _post(server, "/api/pick-folder", token="errado")[0] == 403
        status, body = _post(server, "/api/pick-folder")
        assert (status, body) == (200, {"caminho": str(chosen)})
    finally:
        _stop(server, thread)


def test_pick_folder_route_reports_cancel_and_unavailable(tmp_path):
    from fotolote import folderpicker

    server, thread = _serve(tmp_path, folder_picker=lambda: None)
    try:
        assert _post(server, "/api/pick-folder") == (200, {"caminho": None, "cancelado": True})
    finally:
        _stop(server, thread)

    def missing():
        raise folderpicker.PickerUnavailable("x")

    server, thread = _serve(tmp_path / "b", folder_picker=missing)
    try:
        status, body = _post(server, "/api/pick-folder")
        assert status == 200 and body["indisponivel"] is True
        assert "digite" in body["texto"].lower() or "cole" in body["texto"].lower()
    finally:
        _stop(server, thread)


def test_pick_folder_runs_one_dialog_at_a_time_and_does_not_log_the_path(tmp_path, capsys):
    started, release = threading.Event(), threading.Event()
    chosen = tmp_path / "pasta_secreta_xyz"
    chosen.mkdir()

    def slow():
        started.set()
        release.wait(10)
        return str(chosen)

    server, thread = _serve(tmp_path, folder_picker=slow)
    first = {}
    worker = threading.Thread(
        target=lambda: first.update(r=_post(server, "/api/pick-folder")), daemon=True
    )
    try:
        worker.start()
        assert started.wait(5)
        status, body = _post(server, "/api/pick-folder")
        assert status == 409 and "já" in body["erro"].lower()
        release.set()
        worker.join(10)
        assert first["r"] == (200, {"caminho": str(chosen)})
        assert _post(server, "/api/pick-folder")[0] == 200  # lock released
    finally:
        release.set()
        _stop(server, thread)
    captured = capsys.readouterr()
    assert "pasta_secreta_xyz" not in captured.out + captured.err


def test_shutdown_route_requires_token_and_stops_serving(tmp_path):
    server, thread = _serve(tmp_path)
    try:
        assert _post(server, "/api/shutdown", token=None)[0] == 403
        assert thread.is_alive()
        status, body = _post(server, "/api/shutdown")
        assert status == 200 and "texto" in body
        thread.join(5)
        assert not thread.is_alive()
    finally:
        server.server_close()


def test_diagnostics_route_uses_injected_builder_and_reports_folder(tmp_path):
    seen = {}

    def builder(*, db_path, cache_dir, log_dir, out_dir):
        seen.update(db_path=db_path, cache_dir=cache_dir, log_dir=log_dir, out_dir=out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / "fotolote-diagnostico.zip"
        target.write_bytes(b"zip")
        return target

    server, thread = _serve(tmp_path, diagnostics_builder=builder, log_dir=tmp_path / "logs")
    try:
        assert _post(server, "/api/diagnostics", token=None)[0] == 403
        status, body = _post(server, "/api/diagnostics")
        assert status == 200 and body["arquivo"] == "fotolote-diagnostico.zip"
        assert body["texto"].startswith("Pacote criado")
        default_dir = tmp_path / "local_db" / "diagnosticos"
        assert body["pasta"] == default_dir.name and seen["out_dir"] == default_dir
        assert seen["log_dir"] == tmp_path / "logs"
        assert seen["db_path"] == server.db_path
    finally:
        _stop(server, thread)


def test_diagnostics_route_honours_explicit_dir_and_hides_failures(tmp_path):
    out = tmp_path / "meus_diag"

    def builder(*, db_path, cache_dir, log_dir, out_dir):
        assert out_dir == out
        raise OSError(f"falha em {tmp_path}")

    server, thread = _serve(tmp_path, diagnostics_builder=builder, diagnostics_dir=out)
    try:
        status, body = _post(server, "/api/diagnostics")
        assert status == 500 or status == 400
        assert str(tmp_path) not in json.dumps(body) and "erro" in body
    finally:
        _stop(server, thread)


def test_ui_has_folder_picker_close_and_diagnostics_controls(running_server):
    server, _ = running_server
    _, _, raw = request(f"{server.base_url}/?token={server.token}")
    page = raw.decode("utf-8")
    for element_id in (
        "btn-pick-folder",
        "btn-pick-export-dest",
        "btn-close-app",
        "btn-diagnostics",
        "app-closed-notice",
    ):
        assert f'id="{element_id}"' in page
    assert "Caminho completo da pasta de fotos" not in page
    assert "Escolher pasta" in page and "Fechar o programa" in page


# ------------------------------------------------------------------ F10: ready-made models


def _open_presets_session(server, tmp_path):
    base, tok = server.base_url, server.token
    source = build_folder(tmp_path)
    _, _, body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(source), "esperar": True},
    )
    state = json.loads(body)
    return base, tok, state["session_id"], state, source


def _api(base, tok, path, method="GET", payload=None):
    code, _, body = request(f"{base}{path}", method=method, token=tok, payload=payload)
    return code, json.loads(body)


def _revision_count(server, sid):
    rev = server.get_session(sid)
    return rev._conn.execute("SELECT COUNT(*) FROM recipe_revisions").fetchone()[0]


def test_preset_routes_require_the_token(running_server):
    server, tmp_path = running_server
    base, tok, sid, _state, _ = _open_presets_session(server, tmp_path)
    calls = [
        ("GET", f"/api/sessions/{sid}/presets", None),
        ("POST", f"/api/sessions/{sid}/presets", {"nome": "X", "controles": {}}),
        ("POST", f"/api/sessions/{sid}/presets/palco/duplicate", {"nome": "Y"}),
        ("POST", f"/api/sessions/{sid}/presets/palco/favorite", {"favorito": True}),
        ("POST", f"/api/sessions/{sid}/presets/palco/remove", {}),
        ("POST", f"/api/sessions/{sid}/presets/palco/preview", {"intensidade": 1}),
        ("POST", f"/api/sessions/{sid}/presets/palco/apply", {"intensidade": 1}),
        ("GET", f"/api/sessions/{sid}/presets/palco/export", None),
        ("POST", f"/api/sessions/{sid}/presets/import", {"conteudo": {}}),
    ]
    revisions = _revision_count(server, sid)
    for method, path, payload in calls:
        assert request(f"{base}{path}", method=method, payload=payload)[0] == 403
        assert request(f"{base}{path}", method=method, token="errado", payload=payload)[0] == 403
    assert _revision_count(server, sid) == revisions
    code, listed = _api(base, tok, f"/api/sessions/{sid}/presets")
    assert code == 200 and [m["id"] for m in listed["modelos"]] == [
        "palco",
        "quadra",
        "contraluz",
    ]


def test_preset_library_routes_and_error_texts(running_server):
    server, tmp_path = running_server
    base, tok, sid, state, _ = _open_presets_session(server, tmp_path)
    root = f"/api/sessions/{sid}/presets"
    code, listed = _api(base, tok, root)
    assert code == 200 and set(listed["sugestoes"]) == {g["id"] for g in state["groups"]}

    code, made = _api(
        base,
        tok,
        root,
        "POST",
        {"nome": "Meu look", "cena": "Casamento", "controles": {"shadows": 0.2}},
    )
    assert code == 200 and made["modelo"]["nome"] == "Meu look"
    mid = made["modelo"]["id"]
    assert mid in [m["id"] for m in made["modelos"]]
    for bad in (
        {"nome": "", "controles": {}},
        {"nome": "Meu look", "controles": {}},
        {"nome": "x" * 61, "controles": {}},
        {"nome": "Z", "controles": "nao"},
    ):
        code, body = _api(base, tok, root, "POST", bad)
        assert code == 400 and isinstance(body["erro"], str) and body["erro"]
        assert str(tmp_path) not in body["erro"]

    code, copy = _api(base, tok, f"{root}/{mid}/duplicate", "POST", {"nome": "Copia"})
    assert code == 200 and copy["modelo"]["nome"] == "Copia"
    assert _api(base, tok, f"{root}/{mid}/duplicate", "POST", {"nome": "Copia"})[0] == 400

    code, fav = _api(base, tok, f"{root}/{mid}/favorite", "POST", {"favorito": True})
    assert code == 200 and fav["modelos"][0]["id"] == mid and fav["modelos"][0]["favorito"]
    assert _api(base, tok, f"{root}/{mid}/favorite", "POST", {"favorito": "sim"})[0] == 400

    code, body = _api(base, tok, f"{root}/palco/remove", "POST", {})
    assert code == 400 and "fábrica" in body["erro"]
    code, removed = _api(base, tok, f"{root}/{mid}/remove", "POST", {})
    assert code == 200 and mid not in [m["id"] for m in removed["modelos"]]
    assert _api(base, tok, f"{root}/{mid}/remove", "POST", {})[0] == 404
    assert _api(base, tok, f"{root}/inexistente/apply", "POST", {"intensidade": 1})[0] == 404
    assert _api(base, tok, f"{root}/inexistente/export")[0] == 404


def test_preset_preview_writes_nothing_and_apply_matches_it(running_server):
    server, tmp_path = running_server
    base, tok, sid, state, source = _open_presets_session(server, tmp_path)
    root = f"/api/sessions/{sid}/presets"
    g1 = state["groups"][0]
    one = g1["member_ids"][0]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    before = _revision_count(server, sid)
    payload = {"intensidade": 1.0, "alcance": "grupo", "group_id": g1["id"], "source_id": one}
    code, preview = _api(base, tok, f"{root}/palco/preview", "POST", payload)
    assert code == 200 and _revision_count(server, sid) == before
    assert preview["fotos_afetadas"] == 3 and "deste grupo" in preview["texto"]
    assert {"controle": "Exposição", "texto": "soma +0,30"} in preview["mudancas"]
    assert set(preview["controles_exemplo"]) >= {"exposure_ev", "shadows", "wb"}
    assert server.get_session(sid).get_state()["summary"]["can_undo"] is False

    code, applied = _api(base, tok, f"{root}/palco/apply", "POST", payload)
    assert code == 200 and applied["fotos_afetadas"] == preview["fotos_afetadas"]
    assert applied["state"]["summary"]["can_undo"] is True
    photo = next(p for p in applied["state"]["photos"] if p["id"] == one)
    assert photo["controls"] == preview["controles_exemplo"]
    code, again = _api(base, tok, f"{root}/palco/apply", "POST", payload)
    assert code == 200 and again["fotos_afetadas"] == 0
    for bad in (
        {"intensidade": 2, "alcance": "ensaio"},
        {"intensidade": 1, "alcance": "tudo"},
        {"intensidade": "1", "alcance": "ensaio"},
        {"intensidade": 1, "alcance": "grupo"},
        {"intensidade": 1, "alcance": "selecao", "source_ids": "x"},
    ):
        for action in ("preview", "apply"):
            code, body = _api(base, tok, f"{root}/palco/{action}", "POST", bad)
            assert code == 400 and body["erro"]
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()} == hashes
    code, undone = _api(base, tok, f"/api/sessions/{sid}/undo", "POST", {})
    assert code == 200
    assert next(p for p in undone["photos"] if p["id"] == one)["revision_number"] == 1


def test_preset_export_and_import_routes(running_server):
    server, tmp_path = running_server
    base, tok, sid, _, _ = _open_presets_session(server, tmp_path)
    root = f"/api/sessions/{sid}/presets"
    code, exported = _api(base, tok, f"{root}/palco/export")
    assert code == 200 and exported["arquivo"] == "modelo-palco.json"
    assert exported["conteudo"]["esquema"] == "fotolote-modelo"
    code, imported = _api(base, tok, f"{root}/import", "POST", {"conteudo": exported["conteudo"]})
    assert code == 200 and imported["modelo"]["de_fabrica"] is False
    assert len(imported["modelos"]) == 4
    for bad in (
        {"conteudo": {"esquema": "x"}},
        {"conteudo": "texto"},
        {"conteudo": {**exported["conteudo"], "versao": 4}},
        {},
    ):
        code, body = _api(base, tok, f"{root}/import", "POST", bad)
        assert code == 400 and "modelo" in body["erro"]


# ------------------------------------------------------------- F13: várias entregas numa passagem


def multi_body(*lines, **extra):
    rows = [
        {"destino": str(dest), "perfil": profile, **({"impressao": True} if adobe else {})}
        for dest, profile, adobe in (
            (line + (False,))[:3] if isinstance(line, tuple) else (line, "pen_drive", False)
            for line in lines
        )
    ]
    return {"destinos": rows, **extra}


def test_f13_parse_accepts_old_and_new_forms_and_names_the_four_profiles():
    tmp = "C:\\tmp" if sys.platform == "win32" else "/tmp"  # absolute on each system
    sep = os.sep
    old = web.parse_export_options(
        {"destino": tmp + sep + "a", "perfil": "banlek", "impressao": True}
    )
    assert old["multi"] is False and len(old["lines"]) == 1
    assert (old["dest"], old["profile"], old["color_space"]) == (
        tmp + sep + "a",
        "banlek",
        "adobe_rgb",
    )
    new = web.parse_export_options(
        {
            "destinos": [
                {"destino": tmp + sep + "a"},
                {"destino": tmp + sep + "b", "perfil": "prova"},
            ]
        }
    )
    assert new["multi"] is True
    assert [line["profile"] for line in new["lines"]] == ["pen_drive", "prova"]
    with pytest.raises(export.ExportError) as caught:
        web.parse_export_options({"destino": tmp + sep + "a", "perfil": "xis"})
    for label in ("Pen Drive", "Banlek", "Prova com marca", "Impressão"):
        assert label in str(caught.value)
    for bad in (
        {"destinos": []},
        {"destinos": [{"destino": f"{tmp}{sep}{i}"} for i in range(5)]},
        {"destinos": "x"},
        {"destinos": ["x"]},
        {"destinos": [{"destino": tmp + sep + "a", "perfil": "prova", "impressao": True}]},
    ):
        with pytest.raises(export.ExportError):
            web.parse_export_options(bad)


def test_f13_old_form_status_and_estimate_carry_a_single_destination_item(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    dest = tmp_path / "saida"
    code, estimate = call(
        server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(dest)
    )
    assert code == 200 and len(estimate["destinos"]) == 1
    row = estimate["destinos"][0]
    assert row["rotulo"] == "Pen Drive" and row["perfil"] == "pen_drive" and row["erro"] is None
    assert row["bytes_estimados"] == estimate["bytes_estimados"] and row["cabe"] is True
    call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    status = wait_state(server, sid, "concluida")
    assert len(status["destinos"]) == 1
    only = status["destinos"][0]
    assert only["estado"] == "concluida" and only["job"] == status["job"]
    assert only["rotulo"] == "Pen Drive" and only["resumo"]["exportadas"] == 6
    assert (
        status["resumo"]["exportadas"] == 6 and status["resumo"]["texto"] == only["resumo"]["texto"]
    )


def test_f13_two_destinations_run_one_pass_and_both_conclude(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    pen, banlek = tmp_path / "pen", tmp_path / "banlek"
    body = multi_body((pen, "pen_drive"), (banlek, "banlek"))
    before = tree_hashes(source)
    code, started = call(server, f"/api/sessions/{sid}/export", "POST", body)
    assert code == 202 and started["estado"] == "em_andamento"
    assert [d["perfil"] for d in started["destinos"]] == ["pen_drive", "banlek"]
    status = wait_state(server, sid, "concluida")
    assert [d["estado"] for d in status["destinos"]] == ["concluida", "concluida"]
    assert [d["rotulo"] for d in status["destinos"]] == ["Pen Drive", "Banlek"]
    assert [d["resumo"]["exportadas"] for d in status["destinos"]] == [6, 6]
    assert status["resumo"]["exportadas"] == 12 and status["falhas"] == []
    assert status["resumo"]["texto"] == "Pronto! 2 entregas gravadas. 1 foto não pôde ser lida."
    assert status["destino"] == status["destinos"][0]["destino"] and status["perfil"] == "pen_drive"
    assert status["job"] == status["destinos"][0]["job"] and status["falhas"] == []
    assert len(list(pen.glob("*.jpg"))) == 6 and len(list(banlek.glob("*.jpg"))) == 6
    assert tree_hashes(source) == before
    assert str(source) not in json.dumps(status)


def test_f13_estimate_with_two_lines_has_per_destination_and_total(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    body = multi_body((tmp_path / "a", "pen_drive"), (tmp_path / "b", "prova"))
    code, result = call(server, f"/api/sessions/{sid}/export/estimate", "POST", body)
    assert code == 200 and result["fotos"] == 6 and result["aprovadas"] == 6
    first, second = result["destinos"]
    assert first["rotulo"] == "Pen Drive" and second["rotulo"] == "Prova com marca"
    assert result["bytes_estimados"] == first["bytes_estimados"] + second["bytes_estimados"]
    assert first["bytes_estimados"] > second["bytes_estimados"] > 0
    assert result["cabe"] is True and first["erro"] is None and first["texto"]
    assert "2 destinos" in result["texto"] and "6 fotos" in result["texto"]
    assert str(source) not in json.dumps(result)
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()


def test_f13_estimate_shared_disk_does_not_fit_even_if_each_one_would(make_server, tmp_path):
    def one_destination_worth(_path):
        return type("U", (), {"free": 2_500_000})()

    server = make_server(export_disk_usage=one_destination_worth)
    sid, _ = open_approved(server, tmp_path)
    single = call(
        server, f"/api/sessions/{sid}/export/estimate", "POST", body_options(tmp_path / "a")
    )[1]
    assert single["cabe"] is True, single
    both = call(
        server,
        f"/api/sessions/{sid}/export/estimate",
        "POST",
        multi_body((tmp_path / "a", "pen_drive"), (tmp_path / "b", "pen_drive")),
    )[1]
    assert both["cabe"] is False
    assert all(d["cabe"] is False and "divide o disco" in d["texto"] for d in both["destinos"])
    code, refused = call(
        server,
        f"/api/sessions/{sid}/export",
        "POST",
        multi_body((tmp_path / "a", "pen_drive"), (tmp_path / "b", "pen_drive")),
    )
    assert code == 400 and "espaço" in refused["erro"]
    assert not (tmp_path / "a").exists()


def test_f13_one_destination_with_full_disk_pauses_alone_then_resume_finishes(
    make_server, tmp_path, monkeypatch
):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    pen, banlek = tmp_path / "pen", tmp_path / "banlek"
    state = {"full": True}
    real = export._write_temp

    def write_temp(path, data):
        if state["full"] and Path(path).parent.name == "banlek":
            raise OSError(28, "disco cheio")
        return real(path, data)

    monkeypatch.setattr(export, "_write_temp", write_temp)
    body = multi_body((pen, "pen_drive"), (banlek, "banlek"))
    assert call(server, f"/api/sessions/{sid}/export", "POST", body)[0] == 202
    status = wait_state(server, sid, "pausada")
    by_profile = {d["perfil"]: d for d in status["destinos"]}
    assert by_profile["pen_drive"]["estado"] == "concluida"
    assert by_profile["banlek"]["estado"] == "pausada"
    assert "disco está cheio" in by_profile["banlek"]["motivo_pausa"]
    assert status["motivo_pausa"] == by_profile["banlek"]["motivo_pausa"]
    assert "1 entrega pronta" in status["resumo"]["texto"] and "parou" in status["resumo"]["texto"]
    assert len(list(pen.glob("*.jpg"))) == 6 and not list(banlek.glob("*.jpg"))
    pen_hashes = tree_hashes(pen)

    state["full"] = False
    code, resumed = call(server, f"/api/sessions/{sid}/export/resume", "POST", {})
    assert code == 202 and len(resumed["destinos"]) == 2  # the finished one stays in view
    final = wait_state(server, sid, "concluida")
    assert [d["estado"] for d in final["destinos"]] == ["concluida", "concluida"]
    assert len(list(banlek.glob("*.jpg"))) == 6 and tree_hashes(pen) == pen_hashes
    assert final["resumo"]["texto"] == "Pronto! 2 entregas gravadas. 1 foto não pôde ser lida."


def test_f13_cancel_a_pass_with_two_destinations_and_start_again_completes(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    body = multi_body((tmp_path / "pen", "pen_drive"), (tmp_path / "ban", "banlek"))
    call(server, f"/api/sessions/{sid}/export", "POST", body)
    assert gate.entered.wait(15)
    assert call(server, f"/api/sessions/{sid}/export/cancel", "POST", {})[0] == 200
    gate.release.set()
    status = wait_state(server, sid, "cancelada")
    assert [d["estado"] for d in status["destinos"]] == ["cancelada", "cancelada"]
    assert call(server, f"/api/sessions/{sid}/export", "POST", body)[0] == 202
    final = wait_state(server, sid, "concluida")
    assert final["resumo"]["exportadas"] == 12


def test_f13_start_refusals_come_as_400_and_estimates_as_200_with_error(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    clean = tmp_path / "limpa"
    assert call(server, f"/api/sessions/{sid}/export", "POST", body_options(clean))[0] == 202
    wait_state(server, sid, "concluida")
    other = tmp_path / "outra"
    cases = [
        multi_body((other, "pen_drive"), (other, "banlek")),
        multi_body((other, "pen_drive"), (other / "dentro", "banlek")),
        multi_body((other / "dentro", "pen_drive"), (other, "banlek")),
        multi_body((tmp_path / "x", "pen_drive"), (clean, "prova")),
        multi_body((tmp_path / "x", "prova"), (tmp_path / "x" / "y", "banlek")),
        multi_body((tmp_path / "x", "pen_drive"), (source / "dentro", "banlek")),
        {"destinos": []},
        {"destinos": [{"destino": str(tmp_path / f"d{i}")} for i in range(5)]},
        multi_body((tmp_path / "x", "prova", True)),
    ]
    for payload in cases:
        code, body = call(server, f"/api/sessions/{sid}/export/estimate", "POST", payload)
        assert code == 200 and body["erro"] and body["texto"] == body["erro"], payload
        assert body["cabe"] is False
        assert str(tmp_path) not in body["erro"]
        code, body = call(server, f"/api/sessions/{sid}/export", "POST", payload)
        assert code == 400 and body["erro"] and str(tmp_path) not in body["erro"], payload
    code, body = call(
        server,
        f"/api/sessions/{sid}/export/estimate",
        "POST",
        multi_body((tmp_path / "x", "pen_drive"), (clean, "prova")),
    )
    assert "pasta separada" in body["erro"]
    assert not other.exists() and not (tmp_path / "x").exists()
    # the old single form also refuses a proof in a folder with clean photos
    code, body = call(
        server,
        f"/api/sessions/{sid}/export/estimate",
        "POST",
        body_options(clean, perfil="prova"),
    )
    assert code == 200 and "pasta separada" in body["erro"]


def test_f13_estimate_reports_a_bad_row_on_that_row(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    body = multi_body((tmp_path / "a", "pen_drive"), (source / "dentro", "banlek"))
    code, result = call(server, f"/api/sessions/{sid}/export/estimate", "POST", body)
    assert code == 200 and result["cabe"] is False and result["erro"]
    assert result["destinos"][0]["erro"] is None and result["destinos"][1]["erro"]
    assert result["texto"] == result["erro"]


def test_f13_prova_through_the_web_uses_the_suffix_and_shrinks(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path)
    prova = tmp_path / "prova"
    body = multi_body((tmp_path / "pen", "pen_drive"), (prova, "prova"), creator="Maria")
    call(server, f"/api/sessions/{sid}/export", "POST", body)
    status = wait_state(server, sid, "concluida")
    assert [d["rotulo"] for d in status["destinos"]] == ["Pen Drive", "Prova com marca"]
    assert min(p.name for p in prova.glob("*.jpg")).endswith("-prova.jpg")
    assert len(list(prova.glob("*-prova.jpg"))) == 6


def test_f13_pause_applies_to_the_whole_pass_and_failures_carry_the_destination_label(
    make_server, tmp_path
):
    gate = Gate()
    server = make_server(export_render=gate)
    sid, _ = open_approved(server, tmp_path)
    pen = tmp_path / "pen"
    pen.mkdir()
    (pen / "CAM1_00.jpg").write_bytes(b"alheio")
    body = multi_body((pen, "pen_drive"), (tmp_path / "ban", "banlek"))
    call(server, f"/api/sessions/{sid}/export", "POST", body)
    assert gate.entered.wait(15)
    paused = call(server, f"/api/sessions/{sid}/export/pause", "POST", {})[1]
    assert paused["pausando"] is True
    gate.release.set()
    status = wait_state(server, sid, "pausada")
    assert all(d["estado"] == "pausada" for d in status["destinos"])
    assert call(server, f"/api/sessions/{sid}/export/resume", "POST", {})[0] == 202
    final = wait_state(server, sid, "concluida")
    assert len(final["falhas"]) == 1
    assert final["falhas"][0]["rotulo"] == "Pen Drive"
    assert "Já existe" in final["falhas"][0]["motivo"]
    assert final["destinos"][0]["falhas"] == final["falhas"]


# ------------------------------------------------------------------- F12: fila de gravação


class QueueKeep:
    def __init__(self, available=True):
        self._available = available
        self.events = []

    def available(self):
        return self._available

    def acquire(self):
        self.events.append("acquire")

    def release(self):
        self.events.append("release")


def queue_options(**extra):
    base = {
        "keep_awake": QueueKeep(),
        "free_memory": lambda: None,
        "free_disk": lambda path: 100 * 1024**3,
        "sleep": lambda seconds: None,
        "progress_ttl": 0,
    }
    base.update(extra)
    return base


def open_named(server, tmp_path, name, photos=3, approve=True):
    source = tmp_path / name
    source.mkdir()
    for idx in range(photos):
        make_photo(
            source / f"{name}_{idx:02d}.jpg",
            "NIKON D750",
            f"2026:07:01 10:0{idx}:00",
            rgb=(110 + idx, 105, 100),
        )
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    sid = state["session_id"]
    if approve:
        for photo in state["photos"]:
            code, _ = call(
                server,
                f"/api/sessions/{sid}/photos/{photo['id']}/approval",
                "POST",
                {"status": "approved", "recipe_revision_id": photo["recipe_revision_id"]},
            )
            assert code == 200
    return sid, source


def queue_body(sid, *dests, **extra):
    return {
        "sessao": sid,
        "destinos": [{"destino": str(d), "perfil": "pen_drive"} for d in dests],
        **extra,
    }


def wait_queue(server, *states, timeout=30.0):
    def check():
        code, body = call(server, "/api/queue")
        assert code == 200
        return body if body["estado"] in states else None

    return wait_for(check, timeout)


def test_f12_every_queue_route_needs_the_token_and_a_local_origin(make_server, tmp_path):
    server = make_server(queue_options=queue_options())
    status, _, _ = request(f"{server.base_url}/api/queue")
    assert status == 403
    status, _, _ = request(f"{server.base_url}/api/queue", token="errado")
    assert status == 403
    paths = [
        "/api/queue",
        "/api/queue/start",
        "/api/queue/pause",
        "/api/queue/cancel",
        "/api/queue/summary/dismiss",
        "/api/queue/1/move",
        "/api/queue/1/remove",
        "/api/queue/1/retry",
    ]
    for path in paths:
        status, _, _ = request(f"{server.base_url}{path}", "POST", None, {})
        assert status == 403, path
        status, _, _ = request(f"{server.base_url}{path}", "POST", "errado", {})
        assert status == 403, path
        req = urllib.request.Request(
            f"{server.base_url}{path}",
            data=b"{}",
            headers={"X-Fotolote-Token": server.token, "Origin": "http://exemplo.com"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=10)
        assert caught.value.code == 403, path


def test_f12_empty_queue_has_the_contract_shape(make_server, tmp_path):
    keep = QueueKeep(available=False)
    server = make_server(queue_options=queue_options(keep_awake=keep))
    code, body = call(server, "/api/queue")
    assert code == 200
    assert body == {
        "estado": "parada",
        "manter_acordado": False,
        "manter_acordado_disponivel": False,
        "aviso": None,
        "entradas": [],
        "resumo": None,
    }


def test_f12_add_returns_the_entry_and_the_queue_body(make_server, tmp_path):
    server = make_server(queue_options=queue_options())
    sid, _ = open_named(server, tmp_path, "ensA")
    code, body = call(server, "/api/queue", "POST", queue_body(sid, tmp_path / "saidaA"))
    assert code == 200
    entry = body["entrada"]
    assert entry["sessao"] == sid and entry["nome"] == "ensA" and entry["estado"] == "aguardando"
    assert entry["fotos_aprovadas"] == 3 and entry["destinos"][0]["rotulo"] == "Pen Drive"
    assert body["entradas"][0]["id"] == entry["id"] and body["estado"] == "parada"
    # old single-destination form is accepted too
    sid2, _ = open_named(server, tmp_path, "ensB")
    code, body = call(
        server, "/api/queue", "POST", {"sessao": sid2, "destino": str(tmp_path / "saidaB")}
    )
    assert code == 200 and body["entrada"]["nome"] == "ensB"


def test_f12_add_refusals_are_400_with_plain_text_and_hostile_bodies_never_500(
    make_server, tmp_path
):
    server = make_server(queue_options=queue_options())
    sid, _ = open_named(server, tmp_path, "ensA")
    empty, _ = open_named(server, tmp_path, "vazio", approve=False)
    for photo in call(server, f"/api/sessions/{empty}")[1]["photos"]:  # all left out
        call(server, f"/api/sessions/{empty}/photos/{photo['id']}/left-out", "POST", {"fora": True})
    ok = queue_body(sid, tmp_path / "saidaA")
    assert call(server, "/api/queue", "POST", ok)[0] == 200
    cases = [
        (queue_body(sid, tmp_path / "saidaA2"), 400, "já está na fila"),
        (queue_body(empty, tmp_path / "saidaV"), 400, "para gravar"),
        ({"sessao": "nao_existe_1", "destinos": ok["destinos"]}, 404, "ensaio"),
        ({"sessao": 5, "destinos": ok["destinos"]}, 400, None),
        ({"sessao": ["x"], "destinos": ok["destinos"]}, 400, None),
        ({"sessao": "../x", "destinos": ok["destinos"]}, 400, None),
        ({"destinos": ok["destinos"]}, 400, None),
        ({"sessao": sid}, 400, None),
        ({"sessao": sid, "destinos": "pasta"}, 400, None),
        ({"sessao": sid, "destinos": [5]}, 400, None),
        ({"sessao": sid, "destinos": [{"destino": ["x"]}]}, 400, None),
        ({"sessao": sid, "destinos": [{"destino": "relativo"}]}, 400, None),
        ({**queue_body(sid, tmp_path / "d"), "copyright": 5}, 400, None),
        ({**queue_body(sid, tmp_path / "d"), "creator": ["a"]}, 400, None),
        (queue_body(sid, tmp_path / "ensA"), 400, None),
    ]
    for payload, code_expected, text in cases:
        code, body = call(server, "/api/queue", "POST", payload)
        assert code == code_expected, (payload, body)
        assert isinstance(body.get("erro"), str) and str(tmp_path) not in body["erro"]
        if text:
            assert text in body["erro"]
    sid_b, _ = open_named(server, tmp_path, "ensB")
    code, body = call(server, "/api/queue", "POST", queue_body(sid_b, tmp_path / "saidaA"))
    assert code == 400 and "outro ensaio" in body["erro"]
    # array / non-object bodies are rejected by the shared body reader
    status, _, _ = request(f"{server.base_url}/api/queue", "POST", server.token, payload=["x"])
    assert status == 400


def test_f12_move_remove_retry_and_hostile_ids(make_server, tmp_path):
    server = make_server(queue_options=queue_options())
    sid_a, _ = open_named(server, tmp_path, "ensA")
    sid_b, _ = open_named(server, tmp_path, "ensB")
    first = call(server, "/api/queue", "POST", queue_body(sid_a, tmp_path / "sa"))[1]["entrada"]
    second = call(server, "/api/queue", "POST", queue_body(sid_b, tmp_path / "sb"))[1]["entrada"]
    code, body = call(server, f"/api/queue/{second['id']}/move", "POST", {"direcao": "subir"})
    assert code == 200 and [e["nome"] for e in body["entradas"]] == ["ensB", "ensA"]
    code, body = call(server, f"/api/queue/{second['id']}/move", "POST", {"direcao": "descer"})
    assert [e["nome"] for e in body["entradas"]] == ["ensA", "ensB"]
    for bad in ({"direcao": "lado"}, {"direcao": 3}, {"direcao": None}, {}, {"direcao": ["subir"]}):
        code, body = call(server, f"/api/queue/{first['id']}/move", "POST", bad)
        assert code == 400 and isinstance(body["erro"], str), bad
    assert call(server, "/api/queue/9999/move", "POST", {"direcao": "subir"})[0] == 404
    assert call(server, "/api/queue/9999/remove", "POST", {})[0] == 404
    assert call(server, "/api/queue/9999/retry", "POST", {})[0] == 404
    assert call(server, f"/api/queue/{'9' * 30}/remove", "POST", {})[0] == 404
    assert call(server, f"/api/queue/{first['id']}/retry", "POST", {})[0] == 400  # not stopped
    code, body = call(server, f"/api/queue/{second['id']}/remove", "POST", {})
    assert code == 200 and [e["id"] for e in body["entradas"]] == [first["id"]]
    assert call(server, "/api/queue/abc/remove", "POST", {})[0] == 404


def test_f12_start_with_nothing_waiting_and_bad_options_are_400(make_server, tmp_path):
    server = make_server(queue_options=queue_options())
    code, body = call(server, "/api/queue/start", "POST", {})
    assert code == 400 and "Não há" in body["erro"]
    sid, _ = open_named(server, tmp_path, "ensA")
    call(server, "/api/queue", "POST", queue_body(sid, tmp_path / "sa"))
    for bad in ({"manter_acordado": "sim"}, {"manter_acordado": 1}, {"manter_acordado": [True]}):
        code, body = call(server, "/api/queue/start", "POST", bad)
        assert code == 400, bad
    assert call(server, "/api/queue/pause", "POST", {})[0] == 200  # nothing running: harmless
    assert call(server, "/api/queue/cancel", "POST", {})[0] == 200
    assert call(server, "/api/queue/summary/dismiss", "POST", {})[1]["resumo"] is None


def test_f12_end_to_end_two_rehearsals_summary_and_dismiss(make_server, tmp_path):
    keep = QueueKeep()
    server = make_server(queue_options=queue_options(keep_awake=keep))
    sid_a, src_a = open_named(server, tmp_path, "ensA")
    sid_b, src_b = open_named(server, tmp_path, "ensB")
    before = {src: tree_hashes(src) for src in (src_a, src_b)}
    call(server, "/api/queue", "POST", queue_body(sid_a, tmp_path / "sa"))
    call(server, "/api/queue", "POST", queue_body(sid_b, tmp_path / "sb"))
    code, body = call(server, "/api/queue/start", "POST", {"manter_acordado": True})
    assert code == 202 and body["estado"] in {"rodando", "terminada"}
    final = wait_queue(server, "terminada")
    assert [e["estado"] for e in final["entradas"]] == ["pronta", "pronta"]
    assert final["manter_acordado"] is True and keep.events == ["acquire", "release"]
    assert len(list((tmp_path / "sa").glob("*.jpg"))) == 3
    assert len(list((tmp_path / "sb").glob("*.jpg"))) == 3
    summary = final["resumo"]
    assert summary["texto"].startswith("2 ensaios prontos")
    assert {e["sessao"] for e in summary["ensaios"]} == {sid_a, sid_b}
    assert all(e["fotos"]["gravadas"] == 3 for e in summary["ensaios"])
    assert str(tmp_path) not in summary["texto"]
    assert {src: tree_hashes(src) for src in before} == before
    code, body = call(server, "/api/queue/summary/dismiss", "POST", {})
    assert code == 200 and body["resumo"] is None
    assert call(server, "/api/queue")[1]["resumo"] is None


def test_f12_pause_and_cancel_through_http(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate, queue_options=queue_options())
    sid_a, _ = open_named(server, tmp_path, "ensA")
    sid_b, _ = open_named(server, tmp_path, "ensB")
    call(server, "/api/queue", "POST", queue_body(sid_a, tmp_path / "sa"))
    call(server, "/api/queue", "POST", queue_body(sid_b, tmp_path / "sb"))
    assert call(server, "/api/queue/start", "POST", {})[0] == 202
    assert gate.entered.wait(15)
    assert call(server, "/api/queue/start", "POST", {})[1]["estado"] == "rodando"  # no error
    assert call(server, "/api/queue/pause", "POST", {})[1]["estado"] == "pausando"
    gate.release.set()
    paused = wait_queue(server, "parada")
    assert [e["estado"] for e in paused["entradas"]] == ["aguardando", "aguardando"]
    assert paused["resumo"] is not None
    assert call(server, "/api/queue/start", "POST", {})[0] == 202
    wait_queue(server, "terminada")
    assert call(server, "/api/queue/cancel", "POST", {})[1]["estado"] == "terminada"


def test_f12_queue_survives_a_server_restart_and_summarises(tmp_path):
    first, thread = _serve(tmp_path, queue_options=queue_options())
    try:
        sid, _ = open_named(first, tmp_path, "ensA")
        entry = call(first, "/api/queue", "POST", queue_body(sid, tmp_path / "sa"))[1]["entrada"]
    finally:
        _stop(first, thread)
    conn = sqlite3.connect(tmp_path / "local_db" / "revisao.sqlite")
    conn.execute("UPDATE queue_entries SET state = 'gravando' WHERE id = ?", (entry["id"],))
    conn.commit()
    conn.close()
    second, thread = _serve(tmp_path, queue_options=queue_options())
    try:
        body = call(second, "/api/queue")[1]
        assert body["estado"] == "parada"
        assert body["entradas"][0]["estado"] == "aguardando"
    finally:
        _stop(second, thread)


def test_f12_server_close_stops_the_queue_cleanly(tmp_path):
    gate = Gate()
    server, thread = _serve(
        tmp_path, export_render=gate, export_join_seconds=15, queue_options=queue_options()
    )
    sid, _ = open_named(server, tmp_path, "ensA")
    call(server, "/api/queue", "POST", queue_body(sid, tmp_path / "sa"))
    call(server, "/api/queue/start", "POST", {})
    assert gate.entered.wait(15)
    closer = threading.Thread(target=_stop, args=(server, thread))
    closer.start()
    wait_for(lambda: server.queue._pause)  # closing asked the queue to pause
    gate.release.set()
    closer.join(30)
    assert not closer.is_alive()
    assert not [t for t in threading.enumerate() if t.name == "fotolote-queue"]
    conn = sqlite3.connect(tmp_path / "local_db" / "revisao.sqlite")
    state = conn.execute("SELECT state FROM queue_entries").fetchone()[0]
    conn.close()
    assert state == "aguardando"


# ----------------------------------------------------------------------------- F20: religar


def wait_relink(server, sid, *states, timeout=20.0):
    def check():
        code, body = call(server, f"/api/sessions/{sid}/relink")
        assert code == 200
        return body if body["estado"] in states else None

    return wait_for(check, timeout)


def test_f20_state_tells_whether_the_photo_folder_is_still_there(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path, approve=False)
    code, state = call(server, f"/api/sessions/{sid}")
    assert state["origem"] == {"disponivel": True, "texto": None}
    moved = tmp_path / "movida"
    source.rename(moved)
    code, state = call(server, f"/api/sessions/{sid}")
    assert code == 200 and state["origem"]["disponivel"] is False
    assert state["origem"]["texto"] == (
        "Não foi possível encontrar a pasta das fotos deste ensaio. Ela pode ter mudado de lugar."
    )


def test_f20_relink_end_to_end_over_http(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    code, before = call(server, f"/api/sessions/{sid}")
    assert call(server, f"/api/sessions/{sid}/relink")[1] == {
        "estado": "nenhuma",
        "conferidas": 0,
        "total": 0,
        "texto": "",
        "resultado": None,
    }
    moved = tmp_path / "hd" / "ensaio"
    moved.parent.mkdir()
    source.rename(moved)
    assert call(server, f"/api/sessions/{sid}")[1]["origem"]["disponivel"] is False

    code, body = call(server, f"/api/sessions/{sid}/relink", "POST", {"pasta": str(moved)})
    assert code == 202
    assert body["estado"] in {"conferindo", "pronta"} and body["conferidas"] >= 0
    done = wait_relink(server, sid, "pronta", "falhou")
    assert done["estado"] == "pronta" and done["conferidas"] == done["total"]
    result = done["resultado"]
    assert set(result) == {
        "encontradas",
        "faltando",
        "mudaram_de_lugar",
        "alteradas",
        "texto",
        "exata",
    }
    assert result["encontradas"] == 6 and result["exata"] is True
    assert str(tmp_path) not in json.dumps(done)

    code, body = call(server, f"/api/sessions/{sid}/relink/apply", "POST", {})
    assert code == 200
    assert body["texto"] == "Pronto. O ensaio agora usa a pasta nova."
    assert body["state"]["origem"] == {"disponivel": True, "texto": None}
    assert call(server, f"/api/sessions/{sid}/relink")[1]["estado"] == "aplicada"
    assert call(server, f"/api/sessions/{sid}/relink/apply", "POST", {})[0] == 400
    photo = next(p for p in body["state"]["photos"] if p["readable"])
    code, _ctype, data = request(
        f"{server.base_url}/api/sessions/{sid}/preview/{photo['id']}", token=server.token
    )
    assert code == 200 and data[:2] == b"\xff\xd8"
    assert [p["approval"] for p in body["state"]["photos"]] == [
        p["approval"] for p in before["photos"]
    ]


def test_f20_relink_cancel_and_refusals(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    copy = tmp_path / "copia"
    import shutil

    shutil.copytree(source, copy)
    base = f"/api/sessions/{sid}/relink"
    for payload in ({}, {"pasta": ""}, {"pasta": 5}, {"pasta": ["x"]}, {"pasta": "relativa"}):
        code, body = call(server, base, "POST", payload)
        assert code == 400 and isinstance(body["erro"], str), payload
    code, body = call(server, base, "POST", {"pasta": str(tmp_path / "nao_existe")})
    assert code == 400 and str(tmp_path) not in body["erro"]
    code, body = call(server, base, "POST", {"pasta": str(tmp_path)})  # holds database and previews
    assert code == 400
    assert call(server, base + "/apply", "POST", {})[0] == 400  # nothing checked yet
    assert call(server, base + "/cancel", "POST", {})[1]["estado"] == "nenhuma"
    assert call(server, "/api/sessions/nao_existe_1/relink")[0] == 400
    assert call(server, "/api/sessions/..%2f/relink", "POST", {"pasta": str(copy)})[0] in {400, 404}
    code, _ = call(server, base, "POST", {"pasta": str(copy)})
    assert code == 202
    assert call(server, base + "/cancel", "POST", {})[1]["estado"] in {"cancelada", "pronta"}


def test_f20_relink_is_refused_while_exporting_or_queued(make_server, tmp_path):
    gate = Gate()
    server = make_server(export_render=gate, queue_options=queue_options())
    sid, source = open_approved(server, tmp_path)
    import shutil

    copy = tmp_path / "copia"
    shutil.copytree(source, copy)
    assert (
        call(server, f"/api/sessions/{sid}/export", "POST", body_options(tmp_path / "s"))[0] == 202
    )
    assert gate.entered.wait(10)
    code, body = call(server, f"/api/sessions/{sid}/relink", "POST", {"pasta": str(copy)})
    assert code == 400 and "gravação" in body["erro"]
    assert call(server, "/api/cache/clear", "POST", {})[0] == 400
    gate.release.set()
    wait_state(server, sid, "concluida")

    sid2, _ = open_named(server, tmp_path, "ensB")
    code, _ = call(server, "/api/queue", "POST", queue_body(sid2, tmp_path / "saidaB"))
    assert code == 200
    code, body = call(server, f"/api/sessions/{sid2}/relink", "POST", {"pasta": str(copy)})
    assert code == 400 and "fila" in body["erro"]
    assert call(server, "/api/cache/clear", "POST", {})[0] == 400


# ----------------------------------------------------------------------------- F20: cache


def test_f20_cache_reports_size_and_clear_removes_only_previews(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path, approve=False)
    assert call(server, "/api/cache")[1] == {
        "arquivos": 0,
        "bytes": 0,
        "texto": "Não há prévias guardadas neste computador.",
    }
    state = call(server, f"/api/sessions/{sid}")[1]
    for photo in [p for p in state["photos"] if p["readable"]][:2]:
        assert (
            request(
                f"{server.base_url}/api/sessions/{sid}/preview/{photo['id']}", token=server.token
            )[0]
            == 200
        )
    cache = tmp_path / "local_cache"
    (cache / "entrega").mkdir()
    (cache / "entrega" / "pronta.jpg").write_bytes(b"x")
    body = call(server, "/api/cache")[1]
    assert body["arquivos"] == 2 and body["bytes"] > 0
    assert body["texto"].startswith("As prévias ocupam ") and body["texto"].endswith(
        "neste computador."
    )
    cleared = call(server, "/api/cache/clear", "POST", {})[1]
    assert cleared["arquivos_removidos"] == 2 and cleared["bytes_liberados"] == body["bytes"]
    assert cleared["texto"].startswith("Liberei ")
    assert cleared["texto"].endswith("As prévias são refeitas quando você abrir as fotos.")
    assert (cache / "entrega" / "pronta.jpg").exists()
    assert (source / "CAM1_00.jpg").exists() and (tmp_path / "local_db" / "revisao.sqlite").exists()
    assert call(server, "/api/cache")[1]["arquivos"] == 0
    photo = next(p for p in state["photos"] if p["readable"])
    assert (
        request(f"{server.base_url}/api/sessions/{sid}/preview/{photo['id']}", token=server.token)[
            0
        ]
        == 200
    )


# ----------------------------------------------------------------------------- F20: decisions


def test_f20_archive_and_restore_over_http(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path)
    dest = tmp_path / "copias"
    dest.mkdir()
    code, body = call(server, f"/api/sessions/{sid}/archive", "POST", {"pasta": str(dest)})
    assert code == 200
    assert body["arquivo"].startswith("fotolote-ajustes-fotos_ensaio-")
    assert body["arquivo"].endswith(".json") and (dest / body["arquivo"]).exists()
    assert (
        body["texto"] == "A cópia dos ajustes deste ensaio foi criada. As fotos não foram copiadas."
    )
    assert body["pasta"] == str(dest)

    assert call(server, "/api/archive/restore")[1]["estado"] == "nenhuma"
    code, _started = call(
        server,
        "/api/archive/restore",
        "POST",
        {"arquivo": str(dest / body["arquivo"]), "pasta": str(source)},
    )
    assert code == 202

    def done():
        status = call(server, "/api/archive/restore")[1]
        return status if status["estado"] in {"aplicada", "falhou"} else None

    status = wait_for(done)
    assert status["estado"] == "aplicada" and status["sessao"] != sid
    assert status["resultado"]["encontradas"] == 6 and status["resultado"]["aviso_motor"] is None
    assert str(tmp_path) not in json.dumps(status)
    state = call(server, f"/api/sessions/{status['sessao']}")[1]
    assert state["summary"]["approved_photos"] == 0  # F26: approvals do not travel
    assert state["origem"]["disponivel"] is True


def test_f20_archive_and_restore_refusals_never_500(make_server, tmp_path):
    server = make_server()
    sid, source = open_approved(server, tmp_path, approve=False)
    base = f"/api/sessions/{sid}/archive"
    for payload in ({}, {"pasta": ""}, {"pasta": 7}, {"pasta": [1]}, {"pasta": "relativa"}):
        assert call(server, base, "POST", payload)[0] == 400, payload
    assert call(server, base, "POST", {"pasta": str(source)})[0] == 400
    assert call(server, base, "POST", {"pasta": str(tmp_path / "nao_existe")})[0] == 400
    assert (
        call(server, "/api/sessions/nao_existe_1/archive", "POST", {"pasta": str(tmp_path)})[0]
        == 400
    )
    bad = tmp_path / "ruim.json"
    bad.write_text("{}")
    for payload in (
        {},
        {"arquivo": 5, "pasta": str(source)},
        {"arquivo": str(bad), "pasta": 5},
        {"arquivo": str(bad), "pasta": str(source)},
        {"arquivo": str(tmp_path / "nao.json"), "pasta": str(source)},
        {"arquivo": "relativo.json", "pasta": str(source)},
    ):
        code, body = call(server, "/api/archive/restore", "POST", payload)
        assert code == 400 and isinstance(body["erro"], str), payload
        assert str(tmp_path) not in body["erro"]
    assert call(server, "/api/archive/restore/cancel", "POST", {})[0] == 200


def test_f20_new_routes_need_token_host_and_origin(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path, approve=False)
    base = server.base_url
    routes = [
        ("GET", f"/api/sessions/{sid}/relink"),
        ("POST", f"/api/sessions/{sid}/relink"),
        ("POST", f"/api/sessions/{sid}/relink/apply"),
        ("POST", f"/api/sessions/{sid}/relink/cancel"),
        ("GET", "/api/cache"),
        ("POST", "/api/cache/clear"),
        ("POST", f"/api/sessions/{sid}/archive"),
        ("GET", "/api/archive/restore"),
        ("POST", "/api/archive/restore"),
        ("POST", "/api/archive/restore/cancel"),
    ]
    for method, path in routes:
        payload = {"pasta": str(tmp_path)} if method == "POST" else None
        assert request(base + path, method, None, payload)[0] == 403, path
        assert request(base + path, method, "errado" * 4, payload)[0] == 403, path
        data = json.dumps(payload).encode() if payload is not None else None
        for extra in ({"Host": "evil.example.com"}, {"Origin": "https://evil.example"}):
            if "Origin" in extra and method == "GET":
                continue
            req = urllib.request.Request(
                base + path,
                data=data,
                headers={"X-Fotolote-Token": server.token, **extra},
                method=method,
            )
            with pytest.raises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, timeout=5)
            assert err.value.code == 403, path


def test_f20_server_close_stops_the_new_managers(tmp_path):
    server = web.create_server(
        tmp_path / "db" / "r.sqlite", tmp_path / "cache", host="127.0.0.1", port=0
    )
    calls = []
    server.relinks.shutdown = lambda *a, **k: calls.append("relink")
    server.restores.shutdown = lambda *a, **k: calls.append("restore")
    server.server_close()
    assert calls == ["relink", "restore"]


# ------------------------------------------------------------------ F07 geometry routes

from test_geometry import write_tilted_jpeg


def _tilt_exif(capture):
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update({36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 40961: 1})
    return exif.tobytes()


@pytest.fixture(scope="module")
def tilted_folder_template(tmp_path_factory):
    folder = tmp_path_factory.mktemp("web_modelo") / "fotos"
    folder.mkdir()
    for index, (name, tilt, seed) in enumerate(
        [("A_safe.jpg", 1.5, 11), ("E_safe.jpg", -1.5, 12), ("B_big.jpg", 6.0, 13)]
    ):
        write_tilted_jpeg(
            folder / name,
            tilt,
            seed=seed,
            size=(900, 600),
            exif=_tilt_exif(f"2026:07:01 10:0{index}:00"),
        )
    (folder / "QUEBRADA.jpg").write_bytes(b"corrupt")
    return folder


def open_tilted_session(server, tmp_path, template):
    import shutil

    source = tmp_path / "fotos"
    shutil.copytree(template, source)
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    ids = {p["filename"]: p["id"] for p in state["photos"]}
    gid = next(g["id"] for g in state["groups"] if ids["A_safe.jpg"] in g["member_ids"])
    return state["session_id"], ids, gid, source


def test_geometry_routes_require_the_token(make_server, tmp_path, tilted_folder_template):
    server = make_server()
    sid, ids, gid, _ = open_tilted_session(server, tmp_path, tilted_folder_template)
    pid = ids["A_safe.jpg"]
    urls = [
        (f"/api/sessions/{sid}/photos/{pid}/geometry", "GET"),
        (f"/api/sessions/{sid}/photos/{pid}/geometry", "POST"),
        (f"/api/sessions/{sid}/groups/{gid}/geometry/preview-safe", "POST"),
        (f"/api/sessions/{sid}/groups/{gid}/geometry/accept-safe", "POST"),
    ]
    for path, method in urls:
        code, _, _ = request(
            f"{server.base_url}{path}", method=method, token=None, payload={"limpar": True}
        )
        assert code == 403
        code, _, _ = request(
            f"{server.base_url}{path}", method=method, token="errado", payload={"limpar": True}
        )
        assert code == 403
    code, state = call(server, f"/api/sessions/{sid}")
    assert all(p["geometria"] is None for p in state["photos"])


def test_get_geometry_route_shape_and_errors(make_server, tmp_path, tilted_folder_template):
    server = make_server()
    sid, ids, _, source = open_tilted_session(server, tmp_path, tilted_folder_template)
    before = tree_hashes(source)
    code, body = call(server, f"/api/sessions/{sid}/photos/{ids['A_safe.jpg']}/geometry")
    assert code == 200
    assert set(body) == {"atual", "proposta", "lente", "quadro"}
    assert body["atual"] is None and body["quadro"] == {"largura": 900, "altura": 600}
    assert body["lente"]["ligada"] is False and "lente" in body["lente"]["texto"]
    assert set(body["proposta"]) == {
        "rotate_deg",
        "crop",
        "perda_pct",
        "confianca",
        "exige_aceite",
        "texto",
    }
    code, body = call(server, f"/api/sessions/{sid}/photos/{ids['QUEBRADA.jpg']}/geometry")
    assert code == 400 and body["erro"] and str(tmp_path) not in body["erro"]
    code, body = call(server, f"/api/sessions/{sid}/photos/nao_existe/geometry")
    assert code == 400 and "erro" in body
    code, body = call(server, "/api/sessions/s_nao_existe/photos/x/geometry")
    assert code == 400 and "erro" in body
    assert tree_hashes(source) == before


def test_post_geometry_route_modes_state_undo_and_conflict(
    make_server, tmp_path, tilted_folder_template
):
    server = make_server()
    sid, ids, _, _ = open_tilted_session(server, tmp_path, tilted_folder_template)
    pid = ids["A_safe.jpg"]
    path = f"/api/sessions/{sid}/photos/{pid}/geometry"
    _, state = call(server, f"/api/sessions/{sid}")
    revision = next(p for p in state["photos"] if p["id"] == pid)["recipe_revision_id"]
    code, body = call(server, path, "POST", {"usar_proposta": True, "expected_revision": revision})
    assert code == 200 and set(body) == {"texto", "state"} and body["texto"]
    photo = next(p for p in body["state"]["photos"] if p["id"] == pid)
    assert photo["geometria"]["origem"] == "proposta" and photo["is_exception"] is False
    code, body = call(server, path, "POST", {"rotate_deg": 2, "expected_revision": revision})
    assert code == 409 and body["erro"]  # the revision moved on
    code, body = call(server, path, "POST", {"rotate_deg": 2.5, "crop": [0.1, 0.1, 0.9, 0.9]})
    assert code == 200
    assert (
        next(p for p in body["state"]["photos"] if p["id"] == pid)["geometria"]["origem"]
        == "manual"
    )
    code, body = call(server, path, "POST", {"limpar": True})
    assert code == 200
    assert next(p for p in body["state"]["photos"] if p["id"] == pid)["geometria"] is None
    for _ in range(3):
        code, undone = call(server, f"/api/sessions/{sid}/undo", "POST", {})
        assert code == 200
    assert next(p for p in undone["photos"] if p["id"] == pid)["geometria"] is None


def test_post_geometry_route_hostile_bodies_are_400_never_500(
    make_server, tmp_path, tilted_folder_template
):
    server = make_server()
    sid, ids, _, _ = open_tilted_session(server, tmp_path, tilted_folder_template)
    path = f"/api/sessions/{sid}/photos/{ids['A_safe.jpg']}/geometry"
    hostile = [
        {},
        {"rotate_deg": "x"},
        {"rotate_deg": 99},
        {"rotate_deg": True},
        {"rotate_deg": None, "crop": None},
        {"crop": 5},
        {"crop": [0, 0, 0.1, 0.1], "rotate_deg": 1},
        {"crop": ["a", "b", "c", "d"], "rotate_deg": 1},
        {"usar_proposta": "sim"},
        {"limpar": "sim"},
        {"usar_proposta": True, "limpar": True},
        {"rotate_deg": 1, "expected_revision": "a"},
        {"rotate_deg": 1, "expected_revision": -3},
        {"rotate_deg": 1, "expected_revision": True},
        {"rotate_deg": 1e999},
    ]
    for payload in hostile:
        code, body = call(server, path, "POST", payload)
        assert code == 400, payload
        assert (
            body["erro"] and "Traceback" not in body["erro"] and str(tmp_path) not in body["erro"]
        )
    code, _, _ = request(f"{server.base_url}{path}", "POST", server.token, [1, 2])
    assert code == 400
    code, state = call(server, f"/api/sessions/{sid}")
    assert all(p["geometria"] is None for p in state["photos"])


def test_group_geometry_routes_preview_and_accept_safe(
    make_server, tmp_path, tilted_folder_template
):
    server = make_server()
    sid, _, gid, source = open_tilted_session(server, tmp_path, tilted_folder_template)
    before = tree_hashes(source)
    base = f"/api/sessions/{sid}/groups/{gid}/geometry"
    code, reach = call(server, f"{base}/preview-safe", "POST", {})
    assert code == 200
    assert set(reach) == {"seguras", "exigem_aceite", "sem_proposta", "ja_ajustadas", "texto"}
    assert (reach["seguras"], reach["exigem_aceite"]) == (2, 1)
    code, done = call(server, f"{base}/accept-safe", "POST", {})
    assert code == 200 and set(done) == {"aplicadas", "exigem_aceite", "texto", "state"}
    assert done["aplicadas"] == 2
    state = {p["filename"]: p for p in done["state"]["photos"]}
    assert state["A_safe.jpg"]["geometria"] and state["E_safe.jpg"]["geometria"]
    assert state["B_big.jpg"]["geometria"] is None
    assert state["B_big.jpg"]["proposta_geometria"] == "olhar"
    code, undone = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert all(p["geometria"] is None for p in undone["photos"])
    for tail in ("preview-safe", "accept-safe"):
        code, body = call(
            server, f"/api/sessions/{sid}/groups/g_nao_existe/geometry/{tail}", "POST", {}
        )
        assert code == 400 and body["erro"]
    assert tree_hashes(source) == before


def test_draft_preview_accepts_geometry_and_refuses_a_bad_one(
    make_server, tmp_path, tilted_folder_template
):
    server = make_server()
    sid, ids, _, _ = open_tilted_session(server, tmp_path, tilted_folder_template)
    pid = ids["A_safe.jpg"]
    path = f"/api/sessions/{sid}/preview/{pid}"
    good = {"controls": {"geometry": {"rotate_deg": 0, "crop": [0, 0, 0.5, 1.0]}}}
    code, ctype, data = request(f"{server.base_url}{path}", "POST", server.token, good)
    assert code == 200 and "image/jpeg" in ctype
    with Image.open(io.BytesIO(data)) as image:
        _, _, full = request(f"{server.base_url}{path}", "POST", server.token, {"controls": {}})
        with Image.open(io.BytesIO(full)) as whole:
            assert image.size[0] * 2 == whole.size[0] and image.size[1] == whole.size[1]
    bad = {"controls": {"geometry": {"rotate_deg": 77}}}
    code, ctype, data = request(f"{server.base_url}{path}", "POST", server.token, bad)
    assert code == 400 and "erro" in json.loads(data)
    code, state = call(server, f"/api/sessions/{sid}")
    assert next(p for p in state["photos"] if p["id"] == pid)["geometria"] is None


def test_end_to_end_tilted_photo_proposal_apply_preview_and_export(
    make_server, tmp_path, tilted_folder_template
):
    server = make_server()
    sid, ids, _, source = open_tilted_session(server, tmp_path, tilted_folder_template)
    before = tree_hashes(source)
    pid = ids["A_safe.jpg"]
    code, info = call(server, f"/api/sessions/{sid}/photos/{pid}/geometry")
    proposal = info["proposta"]
    assert proposal["rotate_deg"] == pytest.approx(-1.5, abs=0.3)
    code, applied = call(
        server, f"/api/sessions/{sid}/photos/{pid}/geometry", "POST", {"usar_proposta": True}
    )
    assert code == 200
    photo = next(p for p in applied["state"]["photos"] if p["id"] == pid)
    crop = photo["geometria"]["crop"]
    width_frac, height_frac = crop[2] - crop[0], crop[3] - crop[1]
    code, _, data = request(
        f"{server.base_url}/api/sessions/{sid}/preview/{pid}?rev={photo['recipe_revision_id']}",
        "GET",
        server.token,
    )
    assert code == 200
    with Image.open(io.BytesIO(data)) as image:
        assert image.size[0] == pytest.approx(450 * width_frac, abs=6)  # half-size proxy
        assert image.size[1] == pytest.approx(300 * height_frac, abs=6)
    code, _, whole = request(
        f"{server.base_url}/api/sessions/{sid}/preview/{pid}?variant=before", "GET", server.token
    )
    with Image.open(io.BytesIO(whole)) as image:
        assert image.size == (450, 300)  # "before" shows the whole frame
    code, _ = call(
        server,
        f"/api/sessions/{sid}/photos/{pid}/approval",
        "POST",
        {"status": "approved", "recipe_revision_id": photo["recipe_revision_id"]},
    )
    assert code == 200
    dest = tmp_path / "saida"
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert code == 202
    wait_state(server, sid, "concluida")
    with Image.open(dest / "A_safe.jpg") as out:
        assert out.size[0] == pytest.approx(900 * width_frac, abs=6)
        assert out.size[1] == pytest.approx(600 * height_frac, abs=6)
        assert out.size[0] < 900
    assert qa_inspect(dest / "A_safe.jpg")["icc_valid"] is True
    assert tree_hashes(source) == before


def _scene_photo(path, capture, k):
    yy, xx = np.mgrid[0:100, 0:120].astype(np.float32)
    texture = 0.85 + 0.15 * np.sin(xx / 6.0) * np.cos(yy / 5.0)
    img = np.full((100, 120), 0.12, np.float32) * texture
    img[25:75, 40:80] = 0.18 * texture[25:75, 40:80]
    lin = np.clip(img * np.float32(2**k), 0, 1)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    gray = np.rint(srgb * 255).astype(np.uint8)
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = "NIKON D750"
    exif.get_ifd(34665).update(
        {36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1}
    )
    pixels = np.repeat(gray[..., None], 3, axis=2)
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=95, subsampling=0)


def _open_scene_session(server, tmp_path):
    source = tmp_path / "cenas"
    source.mkdir()
    for i, k in enumerate((-3.0, -0.5, 0.0, 0.5, 1.0)):
        _scene_photo(source / f"S_{i}.jpg", f"2026:07:01 10:0{i}:00", k)
    base, tok = server.base_url, server.token
    code, _, body = request(
        f"{base}/api/sessions",
        method="POST",
        token=tok,
        payload={"source_dir": str(source), "esperar": True},
    )
    assert code in {200, 201}
    sid = json.loads(body)["session_id"]
    state = json.loads(request(f"{base}/api/sessions/{sid}", token=tok)[2])
    while len(state["groups"]) > 1:
        code, _, body = request(
            f"{base}/api/sessions/{sid}/groups/merge",
            method="POST",
            token=tok,
            payload={
                "first_group_id": state["groups"][0]["id"],
                "second_group_id": state["groups"][1]["id"],
            },
        )
        state = json.loads(body)
    return sid, state


def test_group_apply_routes_adapt_and_keep_copy_format(running_server):
    server, tmp_path = running_server
    base, tok = server.base_url, server.token
    sid, state = _open_scene_session(server, tmp_path)
    group = state["groups"][0]
    gid = group["id"]
    by_file = {p["filename"]: p["id"] for p in state["photos"]}
    ref_id = by_file["S_2.jpg"]
    screen = {**tone.neutral(), "exposure_ev": 0.3}
    url = f"{base}/api/sessions/{sid}/groups/{gid}"

    # preview in adapt mode: extra fields, nothing written
    code, _, body = request(
        f"{url}/preview-apply",
        method="POST",
        token=tok,
        payload={"controls": screen, "modo": "adaptar", "reference_source_id": ref_id},
    )
    assert code == 200
    reach = json.loads(body)
    assert reach["modo"] == "adaptar" and reach["medida"] == "centro"
    assert reach["no_limite"] == 1 and "luz da foto de referência" in reach["texto"]
    assert reach["total_in_group"] == 5
    untouched = json.loads(request(f"{base}/api/sessions/{sid}", token=tok)[2])
    assert all(p["adaptacao"] is None for p in untouched["photos"])

    # apply in adapt mode: wrapped answer
    code, _, body = request(
        f"{url}/apply",
        method="POST",
        token=tok,
        payload={"controls": screen, "modo": "adaptar", "reference_source_id": ref_id},
    )
    assert code == 200
    out = json.loads(body)
    assert out["modo"] == "adaptar" and out["no_limite"] == 1
    assert out["ajustadas"] == 5 and "ajustadas pela referência" in out["texto"]
    photos = {p["filename"]: p for p in out["state"]["photos"]}
    assert photos["S_0.jpg"]["adaptacao"]["no_limite"] is True
    assert "Luz diferente da referência" in photos["S_0.jpg"]["alerts"]
    assert photos["S_2.jpg"]["controls"]["exposure_ev"] == pytest.approx(0.3)
    assert "photos" not in out  # the state travels under its own key

    # copy mode, absent or explicit, keeps the old shape; the reference is ignored there
    for extra in ({}, {"modo": "copiar"}, {"modo": "copiar", "reference_source_id": "qualquer"}):
        code, _, body = request(
            f"{url}/apply", method="POST", token=tok, payload={"controls": screen, **extra}
        )
        assert code == 200
        plain = json.loads(body)
        assert "photos" in plain and "state" not in plain and "modo" not in plain
        assert all(p["adaptacao"] is None for p in plain["photos"])
    code, _, body = request(
        f"{url}/preview-apply",
        method="POST",
        token=tok,
        payload={"controls": screen, "modo": "copiar", "reference_source_id": "qualquer"},
    )
    assert code == 200 and "modo" not in json.loads(body)


def test_group_apply_routes_refuse_bad_mode_or_reference_with_plain_text(running_server):
    server, tmp_path = running_server
    base, tok = server.base_url, server.token
    sid, state = _open_scene_session(server, tmp_path)
    gid = state["groups"][0]["id"]
    screen = {**tone.neutral(), "exposure_ev": 0.3}
    for route in ("preview-apply", "apply"):
        for extra in (
            {"modo": "zzz"},
            {"modo": "adaptar", "reference_source_id": "nao_existe"},
            {"modo": "adaptar", "reference_source_id": 5},
            {"modo": 7},
            {"modo": "adaptar", "controls": None},
        ):
            payload = {"controls": screen, **extra}
            code, _, body = request(
                f"{base}/api/sessions/{sid}/groups/{gid}/{route}",
                method="POST",
                token=tok,
                payload=payload,
            )
            assert code == 400, (route, extra, code)
            message = json.loads(body)["erro"]
            assert message and str(tmp_path) not in message and "Traceback" not in message


# ------------------------------------------------------------------ F11: stacks of look-alikes


def make_burst_photo(path, capture, seed, shift=0, camera="NIKON D750", soft=False):
    rng = np.random.default_rng(seed)
    pixels = np.kron(rng.uniform(95, 150, size=(8, 8)), np.ones((12, 16)))
    pixels = np.roll(pixels, shift, axis=1)
    pixels = np.stack([pixels, pixels * 0.97, pixels * 0.94], axis=2).clip(0, 255)
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    exif.get_ifd(34665).update(
        {36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1, 42033: "SN-1"}
    )
    image = Image.fromarray(pixels.astype(np.uint8), "RGB")
    if soft:  # F49: equivalent frames get no suggestion
        image = image.filter(ImageFilter.GaussianBlur(1.5))
    image.save(path, "JPEG", exif=exif, quality=95, subsampling=0)


def open_burst_folder(server, tmp_path):
    source = tmp_path / "rajadas_web"
    source.mkdir()
    for i in range(4):
        path, when = source / f"R1_{i}.jpg", f"2026:06:15 10:00:0{i}"
        make_burst_photo(path, when, seed=1, shift=i % 3, soft=i != 1)
    for i in range(3):
        path, when = source / f"R2_{i}.jpg", f"2026:06:15 10:05:0{i}"
        make_burst_photo(path, when, seed=3, shift=i, soft=i != 1)
    make_burst_photo(source / "SOLO.jpg", "2026:06:15 10:10:00", seed=4)
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    return state["session_id"], source


def wait_stacks(server, sid, *states):
    def check():
        code, body = call(server, f"/api/sessions/{sid}/stacks")
        assert code == 200
        return body if body["estado"] in states else None

    return wait_for(check, 30.0)


def photo_names(server, sid):
    _, state = call(server, f"/api/sessions/{sid}")
    return {p["id"]: p["filename"] for p in state["photos"]}


def test_f11_stack_routes_require_the_token(make_server, tmp_path):
    server = make_server()
    sid, _ = open_burst_folder(server, tmp_path)
    for method, suffix in (
        ("GET", "stacks"),
        ("POST", "stacks/build"),
        ("POST", "stacks/k1/choose"),
        ("POST", "stacks/k1/keep-all"),
    ):
        code, _, _ = request(
            f"{server.base_url}/api/sessions/{sid}/{suffix}", method=method, payload={}
        )
        assert code == 403, suffix
        code, _, _ = request(
            f"{server.base_url}/api/sessions/{sid}/{suffix}",
            method=method,
            token="errado",
            payload={},
        )
        assert code == 403, suffix


def test_f11_stacks_start_empty_with_plain_text_and_default_criteria(make_server, tmp_path):
    server = make_server()
    server.stacks.prepare = lambda rev: None  # F49: here nothing was searched yet
    sid, _ = open_burst_folder(server, tmp_path)
    code, body = call(server, f"/api/sessions/{sid}/stacks")
    assert code == 200
    assert body == {
        "estado": "nenhuma",
        "feitas": 0,
        "total": 0,
        "criterios": {
            "nitidez": True,
            "exposicao": True,
            "olhos": False,
            "olhos_disponivel": False,
        },
        "texto": "As fotos parecidas ainda não foram procuradas.",
        "pilhas": [],
    }


def test_f11_end_to_end_build_choose_keep_all_and_state(make_server, tmp_path):
    server = make_server()
    sid, source = open_burst_folder(server, tmp_path)
    hashes = tree_hashes(source)
    _, before = call(server, f"/api/sessions/{sid}")
    code, started = call(
        server,
        f"/api/sessions/{sid}/stacks/build",
        "POST",
        {"criterios": {"nitidez": True, "exposicao": True, "olhos": True}},
    )
    assert code == 202 and started["estado"] in {"calculando", "pronta"}
    assert set(started) == {"estado", "feitas", "total", "criterios", "texto", "pilhas"}
    body = wait_stacks(server, sid, "pronta", "falhou")
    assert body["estado"] == "pronta" and body["feitas"] == body["total"] == 8
    assert body["criterios"]["olhos"] is False and body["criterios"]["olhos_disponivel"] is False
    assert body["texto"] == "2 grupos de fotos parecidas encontrados (7 fotos)."
    names = photo_names(server, sid)
    assert sorted(sorted(names[f["id"]] for f in s["fotos"]) for s in body["pilhas"]) == [
        ["R1_0.jpg", "R1_1.jpg", "R1_2.jpg", "R1_3.jpg"],
        ["R2_0.jpg", "R2_1.jpg", "R2_2.jpg"],
    ]
    first = body["pilhas"][0]
    assert set(first) == {"id", "group_id", "manter_todas", "fotos"}
    assert set(first["fotos"][0]) == {
        "id",
        "nitidez",
        "exposicao",
        "olhos",
        "sugerida",
        "escolhida",
        "confirmada",
        "motivo",
    }
    assert sum(f["escolhida"] for f in first["fotos"]) == 1
    other = next(f for f in first["fotos"] if not f["escolhida"])
    code, chosen = call(
        server,
        f"/api/sessions/{sid}/stacks/{first['id']}/choose",
        "POST",
        {"source_id": other["id"]},
    )
    assert code == 200 and chosen["estado"] == "pronta"
    again = next(s for s in chosen["pilhas"] if s["id"] == first["id"])
    assert [f["id"] for f in again["fotos"] if f["escolhida"]] == [other["id"]]
    code, kept = call(
        server,
        f"/api/sessions/{sid}/stacks/{first['id']}/keep-all",
        "POST",
        {"manter": True},
    )
    assert code == 200
    assert next(s for s in kept["pilhas"] if s["id"] == first["id"])["manter_todas"] is True
    _, state = call(server, f"/api/sessions/{sid}")
    mapped = {p["id"]: p["pilha"] for p in state["photos"]}
    assert mapped[other["id"]] == {"id": first["id"], "escolhida": False, "tamanho": 4}
    assert sum(p["pilha"] is None for p in state["photos"]) == 1  # only the lone photo
    # decisions untouched, undo walks back one step at a time
    strip = lambda s: [{k: v for k, v in p.items() if k != "pilha"} for p in s["photos"]]
    assert strip(state) == strip(before)
    code, _ = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert code == 200
    _, after_undo = call(server, f"/api/sessions/{sid}/stacks")
    assert next(s for s in after_undo["pilhas"] if s["id"] == first["id"])["manter_todas"] is False
    assert tree_hashes(source) == hashes


def test_f11_errors_are_plain_and_never_500(make_server, tmp_path):
    server = make_server()
    sid, _ = open_burst_folder(server, tmp_path)
    call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    body = wait_stacks(server, sid, "pronta")
    stack = body["pilhas"][0]
    other_stack_photo = body["pilhas"][1]["fotos"][0]["id"]
    base = f"/api/sessions/{sid}/stacks"
    code, err = call(
        server, f"{base}/{stack['id']}/choose", "POST", {"source_id": other_stack_photo}
    )
    assert code == 400 and err["erro"] == "Esta foto não está neste grupo de fotos parecidas."
    code, err = call(server, f"{base}/naoexiste/choose", "POST", {"source_id": other_stack_photo})
    assert (
        code == 404 and err["erro"] == "Não foi possível encontrar este grupo de fotos parecidas."
    )
    code, err = call(server, f"{base}/naoexiste/keep-all", "POST", {"manter": True})
    assert code == 404 and "erro" in err
    for hostile in (None, 5, [1], {"a": 1}, "", "x" * 5000, True):
        code, err = call(server, f"{base}/{stack['id']}/choose", "POST", {"source_id": hostile})
        assert code == 400 and "erro" in err and "Traceback" not in json.dumps(err)
    for hostile in (None, "sim", 1, [True], {}):
        code, err = call(server, f"{base}/{stack['id']}/keep-all", "POST", {"manter": hostile})
        assert code == 400 and "erro" in err
    code, _ = call(server, f"{base}/{stack['id']}/keep-all", "POST", {})
    assert code == 400
    for hostile in ("sim", [1], 3, {"nitidez": "sim"}, {"exposicao": None}, {"olhos": 1}):
        code, err = call(server, f"{base}/build", "POST", {"criterios": hostile})
        assert code == 400 and "erro" in err
    code, _ = call(server, "/api/sessions/s_naoexiste/stacks")
    assert code == 400
    code, _ = call(server, f"{base}/build", "POST", {"criterios": None})
    assert code == 202
    wait_stacks(server, sid, "pronta")
    # path shapes that are not routes stay 404
    code, _ = call(server, f"{base}/{stack['id']}/outra", "POST", {})
    assert code == 404
    code, _ = call(server, f"{base}/{stack['id']}/choose")
    assert code == 404


def test_f11_build_while_calculating_is_refused_and_olhos_is_ignored(
    make_server, tmp_path, monkeypatch
):
    from fotolote import features

    gate, entered = threading.Event(), threading.Event()
    real = features.linear_thumbnail

    def slow(path, kind, size=256):
        entered.set()
        gate.wait(10)
        return real(path, kind, size)

    server = make_server()
    sid, _ = open_burst_folder(server, tmp_path)
    from fotolote import session as session_module

    session_module._THUMBS.clear()  # as after a restart: the search has to read the files
    monkeypatch.setattr(features, "linear_thumbnail", slow)
    code, started = call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    assert code == 202 and started["estado"] == "calculando"
    assert started["texto"] == "Procurando fotos parecidas..."
    assert entered.wait(5)
    code, err = call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    assert code == 400 and "andamento" in err["erro"]
    code, mid = call(server, f"/api/sessions/{sid}/stacks")  # the screen keeps answering
    assert code == 200 and mid["estado"] == "calculando" and mid["total"] == 8
    code, _ = call(server, f"/api/sessions/{sid}")
    assert code == 200
    gate.set()
    done = wait_stacks(server, sid, "pronta")
    assert done["criterios"]["olhos"] is False


def test_f11_stacks_survive_a_failed_build_and_report_it(make_server, tmp_path, monkeypatch):
    from fotolote import stacks as stacks_module

    def boom(photos, criteria):
        raise RuntimeError("/Users/privado/x.jpg")

    server = make_server()
    sid, _ = open_burst_folder(server, tmp_path)
    monkeypatch.setattr(stacks_module, "build", boom)
    call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    failed = wait_stacks(server, sid, "falhou")
    assert failed["texto"] == "Não foi possível procurar fotos parecidas. Tente de novo."
    assert "privado" not in json.dumps(failed)


def test_f11_zero_stacks_text(make_server, tmp_path):
    server = make_server()
    source = tmp_path / "soltas_web"
    source.mkdir()
    for i in range(3):
        make_burst_photo(source / f"S{i}.jpg", f"2026:06:15 1{i}:00:00", seed=10 + i)
    _, state = call(server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True})
    sid = state["session_id"]
    call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    body = wait_stacks(server, sid, "pronta")
    assert body["pilhas"] == [] and body["texto"] == "Nenhuma foto parecida neste ensaio."


def test_f11_server_close_stops_the_manager_before_closing_sessions(tmp_path):
    db_path = tmp_path / "local_db" / "revisao.sqlite"
    server = web.create_server(db_path, tmp_path / "local_cache", host="127.0.0.1", port=0)
    order = []
    real_shutdown = server.stacks.shutdown

    def spy(*args, **kwargs):
        order.append("stacks")
        return real_shutdown(*args, **kwargs)

    server.stacks.shutdown = spy
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _, state = call(
        server,
        "/api/sessions",
        "POST",
        {"source_dir": str(build_folder(tmp_path)), "esperar": True},
    )
    rev = server.get_session(state["session_id"])
    real_close = rev.close
    rev.close = lambda: (order.append("sessao"), real_close())[1]
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    assert order == ["stacks", "sessao"]


def test_f11_choose_while_keep_all_clears_it_and_can_undo_is_true(make_server, tmp_path):
    server = make_server()
    sid, _ = open_burst_folder(server, tmp_path)
    call(server, f"/api/sessions/{sid}/stacks/build", "POST", {})
    pile = wait_stacks(server, sid, "pronta")["pilhas"][0]
    base = f"/api/sessions/{sid}/stacks/{pile['id']}"
    call(server, f"{base}/keep-all", "POST", {"manter": True})
    target = pile["fotos"][-1]["id"]
    code, body = call(server, f"{base}/choose", "POST", {"source_id": target})
    assert code == 200 and body["estado"] == "pronta"
    got = next(s for s in body["pilhas"] if s["id"] == pile["id"])
    assert got["manter_todas"] is False
    assert [f["id"] for f in got["fotos"] if f["escolhida"]] == [target]
    _, state = call(server, f"/api/sessions/{sid}")
    assert state["summary"]["can_undo"] is True
    call(server, f"/api/sessions/{sid}/undo", "POST", {})
    _, back = call(server, f"/api/sessions/{sid}/stacks")
    assert next(s for s in back["pilhas"] if s["id"] == pile["id"])["manter_todas"] is True


# ------------------------------------------------- F22: redo the first automatic edit


def test_f22_redo_automatic_route_changes_untouched_photos_and_undoes(
    make_server, tmp_path, monkeypatch
):
    from fotolote import tone

    def old_rule(measured):
        return {"controls": {**tone.neutral(), "exposure_ev": -0.5, "sharpen": 0.3}, "review": []}

    server = make_server()
    with monkeypatch.context() as patch:
        patch.setattr(tone, "propose", old_rule)
        _, state = call(
            server,
            "/api/sessions",
            "POST",
            {"source_dir": str(build_folder(tmp_path)), "esperar": True},
        )
    sid = state["session_id"]
    readable = [p for p in state["photos"] if p["readable"]]
    assert {p["controls"]["exposure_ev"] for p in readable} == {-0.5}
    kept = readable[0]
    code, _ = call(
        server,
        f"/api/sessions/{sid}/photos/{kept['id']}/approval",
        "POST",
        {"status": "approved", "recipe_revision_id": kept["recipe_revision_id"]},
    )
    assert code == 200

    code, body = call(server, f"/api/sessions/{sid}/redo-automatic", "POST", {})
    assert code == 200
    assert set(body) == {"mudadas", "preservadas", "sem_leitura", "texto", "state"}
    assert (body["mudadas"], body["preservadas"], body["sem_leitura"]) == (len(readable) - 1, 1, 0)
    assert "refeita em" in body["texto"] and str(tmp_path) not in json.dumps(body)
    after = {p["id"]: p for p in body["state"]["photos"] if p["readable"]}
    assert after[kept["id"]]["controls"]["exposure_ev"] == -0.5
    assert all(p["controls"]["exposure_ev"] >= 0 for i, p in after.items() if i != kept["id"])
    assert body["state"]["summary"]["can_undo"] is True

    code, again = call(server, f"/api/sessions/{sid}/redo-automatic", "POST", {})
    assert code == 200 and again["mudadas"] == 0

    code, undone = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert code == 200
    assert {p["controls"]["exposure_ev"] for p in undone["photos"] if p["readable"]} == {-0.5}


def test_f22_redo_automatic_route_errors_are_plain(make_server, tmp_path):
    server = make_server()
    code, body = call(server, "/api/sessions/nao_existe_1/redo-automatic", "POST", {})
    assert code in (400, 404) and "erro" in body and "Traceback" not in json.dumps(body)
    source = build_folder(tmp_path)
    _, state = call(server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True})
    source.rename(tmp_path / "outro_lugar")
    code, body = call(server, f"/api/sessions/{state['session_id']}/redo-automatic", "POST", {})
    assert code == 400
    assert (
        "Não foi possível encontrar a pasta das fotos" in body["erro"]
        and str(tmp_path) not in body["erro"]
    )
    request_no_token = request(
        f"{server.base_url}/api/sessions/{state['session_id']}/redo-automatic", method="POST"
    )
    assert request_no_token[0] in (401, 403)


# ===================================================================== L05: F24 + F25 (routes)

L05_FACE_BOX = {"x": 0.30, "y": 0.25, "w": 0.375, "h": 0.40, "score": 0.9}
L05_FLAT = {
    "exposure_ev": 0.0,
    "shadows": 0.0,
    "highlights": 0.0,
    "whites": 0.0,
    "blacks": 0.0,
    "temperature": 0.0,
    "bw": False,
}


class L05Detector:
    """One centre face in frames that carry a black corner mark, whatever the light."""

    available = True

    def detect(self, linear):
        if float(np.asarray(linear)[1:3, 1:3].max()) < 0.02:
            return [dict(L05_FACE_BOX)]
        return []


def l05_photo(path, camera, capture, rgb, *, face=None, window=False):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {36867: capture, 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1, 42033: camera}
    )
    pixels = np.empty((400, 480, 3), dtype=np.uint8)
    pixels[:] = rgb
    if face is not None:
        pixels[100:260, 144:324] = face
        pixels[0:20, 0:20] = 0
    if window:
        pixels[0:100, 280:480] = 255
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=96, subsampling=0)


@pytest.fixture
def l05(make_server, tmp_path):
    """Running server and a session: A_02 dark face, A_04 blown window, one unreadable file."""
    source = tmp_path / "ensaio l05"
    source.mkdir()
    for i in range(6):
        l05_photo(
            source / f"A_{i:02d}.jpg",
            "NIKON D750",
            f"2026:08:01 10:0{i}:00",
            (120, 118, 116),
            face=(56, 55, 54) if i == 2 else None,
            window=(i == 4),
        )
    for i in range(4):
        l05_photo(
            source / f"B_{i:02d}.jpg", "NIKON D7000", f"2026:08:01 11:0{i}:00", (150, 146, 140)
        )
    (source / "QUEBRADA.jpg").write_bytes(b"isto nao e uma foto")
    server = make_server(detector=L05Detector())
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code == 201
    sid = state["session_id"]
    for group in state["groups"]:
        code, state = call(
            server,
            f"/api/sessions/{sid}/groups/{group['id']}/apply",
            "POST",
            {"controls": L05_FLAT},
        )
        assert code == 200
    ids = {p["filename"]: p["id"] for p in state["photos"]}
    return server, sid, ids, source


def raw_get(server, path, headers=None, token="__ok__"):
    """GET with free headers; returns (status, headers, body)."""
    sent = dict(headers or {})
    if token == "__ok__":
        sent["X-Fotolote-Token"] = server.token
    req = urllib.request.Request(f"{server.base_url}{path}", headers=sent, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def l05_state(server, sid):
    return call(server, f"/api/sessions/{sid}")[1]


def l05_photo_state(server, sid, pid):
    return next(p for p in l05_state(server, sid)["photos"] if p["id"] == pid)


def assert_plain_error(code, body, expected_code=400, tmp_path=None):
    assert code == expected_code, body
    assert set(body) == {"erro"} and isinstance(body["erro"], str) and body["erro"].strip()
    text = body["erro"]
    for leak in ("Traceback", "Error", "sqlite", "/private", "/Users", ".py", "None", "{"):
        assert leak not in text, text
    if tmp_path is not None:
        assert str(tmp_path) not in text


def test_thumb_route_serves_a_small_jpeg_of_the_edited_photo(l05):
    server, sid, ids, source = l05
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    pid = ids["A_00.jpg"]
    photo = l05_photo_state(server, sid, pid)
    base = f"/api/sessions/{sid}/photos/{pid}/thumb"
    code, headers, data = raw_get(server, f"{base}?rev={photo['recipe_revision_id']}")
    assert code == 200 and headers["Content-Type"] == "image/jpeg"
    assert headers["Cache-Control"] == "private, no-cache"  # kept, but always revalidated
    assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["ETag"].startswith('"')
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG" and 120 <= max(image.size) <= 240
        assert image.size[0] > image.size[1]
        first_mean = np.asarray(image).mean()
    assert len(data) < 40_000

    # the listing hands out exactly this address
    _, listing = call(server, f"/api/sessions/{sid}/overview")
    item = next(i for i in listing["itens"] if i["id"] == pid)
    assert item["miniatura"] == f"{base}?rev={photo['recipe_revision_id']}"

    # a new revision is a new address with a new picture; the old address is never cached wrongly
    code, saved = call(
        server, f"/api/sessions/{sid}/photos/{pid}/autosave", "POST",
        {"controls": {"exposure_ev": 1.0}, "resposta": "curta"},
    )  # fmt: skip
    assert code == 200
    new_rev = saved["photo"]["recipe_revision_id"]
    assert new_rev != photo["recipe_revision_id"]
    code, headers2, bright = raw_get(server, f"{base}?rev={new_rev}")
    assert code == 200 and headers2["Cache-Control"] == "private, no-cache"
    code, kept, empty = raw_get(
        server, f"{base}?rev={new_rev}", {"If-None-Match": headers2["ETag"]}
    )
    assert code == 304 and empty == b"" and kept["ETag"] == headers2["ETag"]
    assert kept["Cache-Control"] == "private, no-cache"
    assert headers2["ETag"] != headers["ETag"]
    with Image.open(io.BytesIO(bright)) as image:
        assert np.asarray(image).mean() > first_mean + 20
    code, stale_headers, stale = raw_get(server, f"{base}?rev={photo['recipe_revision_id']}")
    assert code == 200 and stale_headers["Cache-Control"] == "no-store" and stale == bright
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()} == before


def test_thumb_route_without_rev_revalidates_with_an_etag(l05):
    server, sid, ids, _ = l05
    base = f"/api/sessions/{sid}/photos/{ids['A_01.jpg']}/thumb"
    code, headers, data = raw_get(server, base)
    assert code == 200 and headers["Cache-Control"] == "no-cache" and data[:2] == b"\xff\xd8"
    code, again, empty = raw_get(server, base, {"If-None-Match": headers["ETag"]})
    assert code == 304 and empty == b"" and again["ETag"] == headers["ETag"]
    code, _, full = raw_get(server, base, {"If-None-Match": '"outra"'})
    assert code == 200 and full == data


def test_thumb_route_accepts_the_page_cookie_and_nothing_else_does(l05):
    server, sid, ids, _ = l05
    base = f"/api/sessions/{sid}/photos/{ids['A_01.jpg']}/thumb"
    cookie = {"Cookie": f"{web.COOKIE_NAME}={server.token}"}
    assert raw_get(server, base, cookie, token=None)[0] == 200  # usable in <img src>
    assert raw_get(server, base, token=None)[0] == 403
    assert raw_get(server, base, {"Cookie": f"{web.COOKIE_NAME}=errado"}, token=None)[0] == 403
    assert raw_get(server, f"{base}?token={server.token}", token=None)[0] == 403  # never in a URL
    assert raw_get(server, base, {**cookie, "Host": "evil.example"}, token=None)[0] == 403
    # the cookie alone opens no other route
    for other in (
        f"/api/sessions/{sid}",
        f"/api/sessions/{sid}/overview",
        f"/api/sessions/{sid}/photos/{ids['A_01.jpg']}/alerts",
        f"/api/sessions/{sid}/preview/{ids['A_01.jpg']}",
    ):
        assert raw_get(server, other, cookie, token=None)[0] == 403


def test_thumb_route_errors_are_plain(l05, tmp_path):
    server, sid, ids, source = l05
    code, body = call(server, f"/api/sessions/{sid}/photos/{ids['QUEBRADA.jpg']}/thumb")
    assert_plain_error(code, body, 400, tmp_path)
    assert "não pôde ser lida" in body["erro"]
    code, body = call(server, f"/api/sessions/{sid}/photos/nao_existe/thumb")
    assert_plain_error(code, body, 404, tmp_path)
    assert body["erro"] == "Foto não encontrada."
    code, body = call(server, f"/api/sessions/s_nao_existe/photos/{ids['A_00.jpg']}/thumb")
    assert_plain_error(code, body, 404, tmp_path)
    assert body["erro"] == "Ensaio não encontrado."
    # the file vanished before its first thumbnail: plain refusal, the server stays up
    (source / "B_03.jpg").rename(source.parent / "sumiu.jpg")
    code, body = call(server, f"/api/sessions/{sid}/photos/{ids['B_03.jpg']}/thumb")
    assert_plain_error(code, body, 400, tmp_path)
    assert body["erro"] == "Esta foto não está mais na pasta do ensaio."  # F50: says why
    assert raw_get(server, f"/api/sessions/{sid}/photos/{ids['B_02.jpg']}/thumb")[0] == 200


def test_thumbnails_read_each_original_once_however_many_revisions(l05, monkeypatch):
    from fotolote import preview

    server, sid, ids, _ = l05
    loads = []
    real = preview._load_proxy_linear
    monkeypatch.setattr(
        preview, "_load_proxy_linear", lambda p, k, m: (loads.append(m), real(p, k, m))[1]
    )
    pid = ids["B_00.jpg"]
    base = f"/api/sessions/{sid}/photos/{pid}"
    for step in range(5):
        code, saved = call(
            server, f"{base}/autosave", "POST",
            {"controls": {"exposure_ev": 0.1 * (step + 1)}, "chave": "e", "resposta": "curta"},
        )  # fmt: skip
        assert code == 200
        assert raw_get(server, f"{base}/thumb?rev={saved['photo']['recipe_revision_id']}")[0] == 200
    assert loads == [240]


def test_overview_route_lists_filters_and_pages(l05):
    server, sid, ids, _ = l05
    code, body = call(server, f"/api/sessions/{sid}/overview")
    assert code == 200
    state = l05_state(server, sid)
    assert [i["id"] for i in body["itens"]] == [p["id"] for p in state["photos"]]
    assert body["resumo"]["total"] == 11 and body["resumo"]["precisam_atencao"] == 1
    assert body["resumo"]["prontas"] == 10 and body["resumo"]["falhas_leitura"] == 1
    assert set(body["itens"][0]) == {
        "id", "nome", "legivel", "grupo_id", "grupo_posicao", "grupo_rotulo", "referencia",
        "avisos_pendentes", "avisos_dispensados", "excecao", "aprovacao", "fora_da_gravacao",
        "pronta", "revisao", "numero_revisao", "automatica", "miniatura",
    }  # fmt: skip
    code, attention = call(server, f"/api/sessions/{sid}/overview?filtro=falhas")
    assert [i["nome"] for i in attention["itens"]] == ["QUEBRADA.jpg"]
    gid = next(p["group_id"] for p in state["photos"] if p["id"] == ids["B_00.jpg"])
    code, group = call(server, f"/api/sessions/{sid}/overview?grupo={gid}&filtro=prontas&limit=2")
    assert code == 200 and len(group["itens"]) == 2 and group["proximo_offset"] == 2
    assert all(i["grupo_id"] == gid for i in group["itens"])
    code, rest = call(
        server, f"/api/sessions/{sid}/overview?grupo={gid}&filtro=prontas&limit=2&offset=2"
    )
    assert rest["proximo_offset"] is None
    assert not {i["id"] for i in rest["itens"]} & {i["id"] for i in group["itens"]}
    code, only = call(server, f"/api/sessions/{sid}/overview?so_ids=1&filtro=nao_aprovadas")
    assert code == 200 and len(only["ids"]) == 11 and "itens" not in only
    text = json.dumps(body, ensure_ascii=False)
    assert "ensaio l05" not in text and "rel_path" not in text  # no folder name, no paths


@pytest.mark.parametrize(
    ("query", "code", "text"),
    [
        ("filtro=tudo", 400, "Filtro desconhecido."),
        ("offset=-1", 400, "Página inválida."),
        ("offset=abc", 400, "Página inválida."),
        ("limit=0", 400, "Página inválida."),
        ("limit=501", 400, "Página inválida."),
        ("limit=99999999999999999999", 400, "Página inválida."),
        ("offset=1e3", 400, "Página inválida."),
        ("grupo=g_nao_existe", 404, "Grupo não encontrado."),
        ("grupo=../../etc", 404, "Grupo não encontrado."),
        ("so_ids=talvez", 400, "O pedido é inválido."),
    ],
)
def test_overview_route_refuses_bad_parameters(l05, query, code, text):
    server, sid, _, _ = l05
    got, body = call(server, f"/api/sessions/{sid}/overview?{query}")
    assert_plain_error(got, body, code)
    assert body["erro"] == text


def test_selection_routes_preview_then_apply_in_one_undo_step(l05):
    server, sid, ids, _ = l05
    payload = {
        "source_ids": [ids["A_01.jpg"], ids["B_01.jpg"], ids["QUEBRADA.jpg"]],
        "reference_source_id": ids["A_00.jpg"],
        "controls": {"exposure_ev": 0.5, "shadows": 0.2},
    }
    before = l05_state(server, sid)
    code, reach = call(server, f"/api/sessions/{sid}/selection/preview-apply", "POST", payload)
    assert code == 200 and reach["modo"] == "copiar" and "state" not in reach
    assert (reach["selecionadas"], reach["vao_mudar"], reach["ignoradas"]) == (3, 2, 1)
    assert l05_state(server, sid)["photos"] == before["photos"]
    code, done = call(server, f"/api/sessions/{sid}/selection/apply", "POST", payload)
    assert code == 200 and done["alteradas"] == 2 and done["texto"].startswith("2 fotos ajustadas.")
    changed = {
        p["filename"] for p, old in zip(done["state"]["photos"], before["photos"], strict=True)
        if p["controls"] != old["controls"]
    }  # fmt: skip
    assert changed == {"A_01.jpg", "B_01.jpg"}
    code, back = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert [p["controls"] for p in back["photos"]] == [p["controls"] for p in before["photos"]]

    adapt = {**payload, "modo": "adaptar", "source_ids": [ids["A_01.jpg"], ids["A_03.jpg"]]}
    code, reach = call(server, f"/api/sessions/{sid}/selection/preview-apply", "POST", adapt)
    assert code == 200 and reach["modo"] == "adaptar" and reach["medida"] == "centro"
    assert "no_limite" in reach
    code, done = call(server, f"/api/sessions/{sid}/selection/apply", "POST", adapt)
    assert code == 200 and done["alteradas"] == reach["vao_mudar"]

    saved = {"source_ids": [ids["B_02.jpg"]], "reference_source_id": ids["A_01.jpg"]}
    code, done = call(server, f"/api/sessions/{sid}/selection/apply", "POST", saved)
    assert code == 200 and done["alteradas"] == 1  # no controls: what the reference has saved
    got = l05_photo_state(server, sid, ids["B_02.jpg"])["controls"]
    assert got["shadows"] == l05_photo_state(server, sid, ids["A_01.jpg"])["controls"]["shadows"]


def test_selection_routes_refuse_hostile_input_and_the_server_stays_up(l05, tmp_path):
    server, sid, ids, _ = l05
    ref, a1 = ids["A_00.jpg"], ids["A_01.jpg"]
    good = {"source_ids": [a1], "reference_source_id": ref, "controls": {"exposure_ev": 0.2}}
    before = l05_state(server, sid)
    cases = [
        ({**good, "source_ids": []}, "Selecione ao menos uma foto."),
        ({**good, "source_ids": "todas"}, "Selecione ao menos uma foto."),
        ({**good, "source_ids": {"a": 1}}, "Selecione ao menos uma foto."),
        ({**good, "source_ids": [a1, 3]}, "Há fotos na seleção que não são deste ensaio."),
        ({**good, "source_ids": [a1, None]}, "Há fotos na seleção que não são deste ensaio."),
        ({**good, "source_ids": [["x"]]}, "Há fotos na seleção que não são deste ensaio."),
        ({**good, "source_ids": ["'; DROP TABLE sources;--"]}, "Há fotos na seleção que não são"),
        ({**good, "source_ids": [a1] * 5001}, "Selecione no máximo 5000 fotos de cada vez."),
        ({**good, "modo": "misturar"}, "Modo de aplicação inválido."),
        ({**good, "modo": 3}, "Modo de aplicação inválido."),
        ({**good, "reference_source_id": None}, "A foto de referência precisa ser"),
        ({**good, "reference_source_id": 12}, "A foto de referência precisa ser"),
        ({**good, "reference_source_id": ids["QUEBRADA.jpg"]}, "A foto de referência precisa ser"),
        ({**good, "controls": "claro"}, "Os valores dos ajustes são inválidos."),
        ({**good, "controls": {"exposure_ev": "x"}}, "Os valores dos ajustes são inválidos."),
        ({**good, "controls": {"wb": {"gains": [1]}}}, "Os valores dos ajustes são inválidos."),
        ({**good, "incluir_excecoes": "sim"}, "O pedido é inválido."),
        ({}, "Selecione ao menos uma foto."),
    ]
    for route in ("preview-apply", "apply"):
        for payload, text in cases:
            code, body = call(server, f"/api/sessions/{sid}/selection/{route}", "POST", payload)
            assert_plain_error(code, body, 400, tmp_path)
            assert body["erro"].startswith(text), (payload.keys(), body)
    # a body over the size limit is refused before anything is parsed
    huge = {**good, "source_ids": ["x" * 64] * 20_000}
    try:
        code, body = call(server, f"/api/sessions/{sid}/selection/apply", "POST", huge)
        assert_plain_error(code, body, 400, tmp_path)
    except (urllib.error.URLError, ConnectionError):
        pass  # the server answered 400 and hung up while the oversized body was still coming
    after = l05_state(server, sid)
    assert after["photos"] == before["photos"] and after["summary"] == before["summary"]
    code, body = call(server, "/api/sessions/s_nao_existe/selection/apply", "POST", good)
    assert_plain_error(code, body, 404, tmp_path)
    assert call(server, f"/api/sessions/{sid}/selection/apply", "GET")[0] == 404
    assert call(server, f"/api/sessions/{sid}/selection/outra", "POST", good)[0] == 404


def test_approve_ready_route_simulates_approves_and_undoes(l05, tmp_path):
    server, sid, ids, _ = l05
    code, dry = call(server, f"/api/sessions/{sid}/approve-ready", "POST", {"simular": True})
    assert code == 200 and dry["simulado"] is True and "state" not in dry
    assert (dry["aprovadas"], dry["com_aviso"], dry["falhas_leitura"]) == (10, 0, 1)
    assert l05_state(server, sid)["summary"]["approved_photos"] == 0
    listed = {"source_ids": [ids["A_00.jpg"], ids["A_02.jpg"], ids["QUEBRADA.jpg"]]}
    code, some = call(server, f"/api/sessions/{sid}/approve-ready", "POST", listed)
    assert code == 200 and some["aprovadas"] == 2 and some["com_aviso"] == 0
    code, done = call(server, f"/api/sessions/{sid}/approve-ready", "POST", {})
    assert code == 200 and done["aprovadas"] == 8
    approved = {
        p["filename"] for p in done["state"]["photos"]
        if p["approval"] and p["approval"]["status"] == "approved"
    }  # fmt: skip
    assert len(approved) == 10 and "QUEBRADA.jpg" not in approved
    code, back = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert back["summary"]["approved_photos"] == 2
    for payload, text in (
        ({"source_ids": "todas"}, "A lista de fotos é inválida."),
        ({"source_ids": []}, "A lista de fotos é inválida."),
        ({"source_ids": [1, 2]}, "Há fotos na seleção que não são deste ensaio."),
        ({"source_ids": [ids["A_00.jpg"]] * 5001}, "Selecione no máximo 5000 fotos de cada vez."),
        ({"simular": "sim"}, "O pedido é inválido."),
    ):
        code, body = call(server, f"/api/sessions/{sid}/approve-ready", "POST", payload)
        assert_plain_error(code, body, 400, tmp_path)
        assert body["erro"] == text
    assert l05_state(server, sid)["summary"]["approved_photos"] == 2


def test_autosave_route_short_answer_merge_conflict_and_errors(l05, tmp_path):
    server, sid, ids, _ = l05
    pid = ids["A_00.jpg"]
    url = f"/api/sessions/{sid}/photos/{pid}/autosave"
    rev = l05_photo_state(server, sid, pid)["recipe_revision_id"]
    code, first = call(
        server, url, "POST",
        {"controls": {"exposure_ev": 0.2}, "chave": "exposure_ev", "recipe_revision_id": rev,
         "resposta": "curta"},
    )  # fmt: skip
    assert code == 200 and set(first) == {
        "gravou",
        "fundiu",
        "photo",
        "summary",
        "groups",
        "salvo_em",
    }
    assert first["gravou"] is True and first["fundiu"] is False
    assert first["photo"]["id"] == pid and first["photo"]["controls"]["exposure_ev"] == 0.2
    assert first["photo"]["is_exception"] is True and first["summary"]["can_undo"] is True
    rev2 = first["photo"]["recipe_revision_id"]
    code, stale = call(
        server, url, "POST", {"controls": {"exposure_ev": 0.3}, "recipe_revision_id": rev}
    )
    assert_plain_error(code, stale, 409, tmp_path)
    assert stale["erro"] == "A foto mudou. Recarregue a página."
    code, second = call(
        server, url, "POST",
        {"controls": {"exposure_ev": 0.4}, "chave": "exposure_ev", "recipe_revision_id": rev2},
    )  # fmt: skip
    assert code == 200 and second["fundiu"] is True and set(second) == {"gravou", "fundiu", "state"}
    code, same = call(server, url, "POST", {"controls": {"exposure_ev": 0.4}, "resposta": "curta"})
    assert code == 200 and same["gravou"] is False
    code, back = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    photo = next(p for p in back["photos"] if p["id"] == pid)
    assert photo["recipe_revision_id"] == rev and photo["is_exception"] is False

    for payload, text in (
        ({}, "Os valores dos ajustes são inválidos."),
        ({"controls": []}, "Os valores dos ajustes são inválidos."),
        ({"controls": {"exposure_ev": None, "shadows": "a"}}, "Os valores dos ajustes são inv"),
        ({"controls": {"geometry": {"rotate_deg": 900}}}, "Os valores dos ajustes são inv"),
        ({"controls": {"exposure_ev": 0.1}, "chave": 9}, "Os valores dos ajustes são inv"),
        ({"controls": {"exposure_ev": 0.1}, "chave": "x" * 500}, "Os valores dos ajustes são"),
        ({"controls": {"exposure_ev": 0.1}, "recipe_revision_id": "1"}, "Revisão inválida."),
        ({"controls": {"exposure_ev": 0.1}, "recipe_revision_id": -4}, "Revisão inválida."),
        ({"controls": {"exposure_ev": 0.1}, "recipe_revision_id": True}, "Revisão inválida."),
        ({"controls": {"exposure_ev": 0.1}, "resposta": "enorme"}, "O pedido é inválido."),
    ):
        code, body = call(server, url, "POST", payload)
        assert_plain_error(code, body, 400, tmp_path)
        assert body["erro"].startswith(text), body
    code, body = call(
        server, f"/api/sessions/{sid}/photos/zz/autosave", "POST", {"controls": {"shadows": 0.1}}
    )
    assert_plain_error(code, body, 404, tmp_path)
    code, body = call(
        server, f"/api/sessions/{sid}/photos/{ids['QUEBRADA.jpg']}/autosave", "POST",
        {"controls": {"shadows": 0.1}},
    )  # fmt: skip
    assert_plain_error(code, body, 400, tmp_path)
    assert "não aceita ajustes" in body["erro"]
    assert l05_photo_state(server, sid, pid)["recipe_revision_id"] == rev


def test_alert_routes_explain_fix_dismiss_and_restore(l05, tmp_path):
    server, sid, ids, _ = l05
    before = l05_state(server, sid)
    for suffix in ("alerts", "alerts/fix", "alerts/dismiss", "alerts/restore"):
        method = "GET" if suffix == "alerts" else "POST"
        code, body = call(
            server,
            f"/api/sessions/{sid}/photos/{ids['A_02.jpg']}/{suffix}",
            method,
            {} if method == "POST" else None,
        )
        assert_plain_error(code, body, 404, tmp_path)
    assert l05_state(server, sid)["photos"] == before["photos"]


def test_l05_post_routes_require_token_host_and_origin(l05):
    server, sid, ids, _ = l05
    pid = ids["A_00.jpg"]
    routes = [
        f"/api/sessions/{sid}/approve-ready",
        f"/api/sessions/{sid}/selection/apply",
        f"/api/sessions/{sid}/photos/{pid}/autosave",
        f"/api/sessions/{sid}/photos/{pid}/alerts/dismiss",
    ]
    for path in routes:
        assert request(f"{server.base_url}{path}", "POST", None, {})[0] == 403
        assert request(f"{server.base_url}{path}", "POST", "errado" * 5, {})[0] == 403
        req = urllib.request.Request(
            f"{server.base_url}{path}",
            data=b"{}",
            headers={"X-Fotolote-Token": server.token, "Origin": "http://evil.example"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(req, timeout=10)
        assert refused.value.code == 403
        cookie_only = urllib.request.Request(
            f"{server.base_url}{path}",
            data=b"{}",
            headers={"Cookie": f"{web.COOKIE_NAME}={server.token}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(cookie_only, timeout=10)
        assert refused.value.code == 403
    assert l05_state(server, sid)["summary"]["approved_photos"] == 0


def test_whole_shoot_path_overview_approve_ready_and_record_without_opening_a_group(l05, tmp_path):
    server, sid, _ids, source = l05
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    _, listing = call(server, f"/api/sessions/{sid}/overview")
    assert listing["resumo"]["prontas_para_aprovar"] == 10
    code, done = call(server, f"/api/sessions/{sid}/approve-ready", "POST", {})
    assert code == 200 and done["aprovadas"] == 10 and done["falhas_leitura"] == 1
    dest = tmp_path / "entrega"
    dest.mkdir()
    code, _ = call(server, f"/api/sessions/{sid}/export", "POST", body_options(dest))
    assert code == 202
    wait_state(server, sid, "concluida")
    written = sorted(p.name for p in dest.rglob("*.jpg"))
    assert len(written) == 10
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()} == before


def test_l05_unexpected_failure_is_a_plain_400_and_the_server_keeps_answering(
    l05, tmp_path, monkeypatch
):
    server, sid, ids, _ = l05
    rev = server.get_session(sid)

    def boom(*args, **kwargs):
        raise KeyError(str(tmp_path / "segredo"))

    monkeypatch.setattr(rev, "overview", boom)
    monkeypatch.setattr(rev, "approve_ready", boom)
    code, body = call(server, f"/api/sessions/{sid}/overview")
    assert_plain_error(code, body, 400, tmp_path)
    assert body["erro"] == "Não foi possível concluir a operação solicitada."
    code, body = call(server, f"/api/sessions/{sid}/approve-ready", "POST", {})
    assert_plain_error(code, body, 400, tmp_path)
    assert raw_get(server, f"/api/sessions/{sid}/photos/{ids['A_00.jpg']}/thumb")[0] == 200


# ------------------------------------------------- F22 repair: unsure light asks for a look


def test_f22_repair_hard_light_alert_reaches_the_screen_and_survives_redo(make_server, tmp_path):
    source = tmp_path / "palco_pequeno"
    source.mkdir()
    for idx in range(2):
        make_photo(source / f"N_{idx:02d}.jpg", "NIKON D750", f"2026:07:01 10:0{idx}:00")
    exif = Image.Exif()
    exif[271], exif[272] = "NIKON CORPORATION", "NIKON D750"
    exif.get_ifd(34665).update(
        {36867: "2026:07:01 22:00:00", 34855: 400, 33434: 0.01, 33437: 4.0, 37385: 0, 40961: 1}
    )
    pixels = np.zeros((120, 160, 3), dtype=np.uint8)
    pixels[52:68, 70:90] = 80  # a small lit subject on a black stage
    Image.fromarray(pixels, "RGB").save(source / "P_00.jpg", "JPEG", exif=exif, quality=94)
    server = make_server()
    code, state = call(
        server, "/api/sessions", "POST", {"source_dir": str(source), "esperar": True}
    )
    assert code in (200, 201)
    sid = state["session_id"]
    photos = {p["filename"]: p for p in state["photos"]}
    assert photos["P_00.jpg"]["alerts"] == []
    assert "Luz difícil de medir" not in photos["N_00.jpg"]["alerts"]
    pid = photos["P_00.jpg"]["id"]
    assert call(server, f"/api/sessions/{sid}/photos/{pid}/alerts")[0] == 404
    assert 0.0 < photos["P_00.jpg"]["controls"]["exposure_ev"] <= tone.UNCERTAIN_EV_MAX
    code, again = call(server, f"/api/sessions/{sid}/redo-automatic", "POST", {})
    assert code == 200 and again["mudadas"] == 0
    after = {p["filename"]: p for p in again["state"]["photos"]}
    assert after["P_00.jpg"]["controls"] == photos["P_00.jpg"]["controls"]
    assert after["P_00.jpg"]["alerts"] == []


def test_thumb_route_refuses_other_sites_and_says_same_origin_only(l05):
    server, sid, ids, _ = l05
    base = f"/api/sessions/{sid}/photos/{ids['A_01.jpg']}/thumb"
    cookie = {"Cookie": f"{web.COOKIE_NAME}={server.token}"}
    for site in ("same-origin", "none"):
        code, headers, data = raw_get(server, base, {**cookie, "Sec-Fetch-Site": site}, token=None)
        assert code == 200 and data[:2] == b"\xff\xd8"
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    for site in ("cross-site", "same-site", "qualquer"):
        for headers in ({**cookie, "Sec-Fetch-Site": site}, {"Sec-Fetch-Site": site}):
            token = None if "Cookie" in headers else "__ok__"
            code, _, body = raw_get(server, base, headers, token=token)
            assert code == 403 and json.loads(body) == {"erro": "Acesso local não autorizado."}
    # the 304 carries the same policy
    _, first, _ = raw_get(server, base)
    code, again, _ = raw_get(server, base, {"If-None-Match": first["ETag"]})
    assert code == 304 and again["Cross-Origin-Resource-Policy"] == "same-origin"


@pytest.mark.parametrize("damage", [b"", b"\xff\xd8 pela metade"])
def test_thumb_route_rebuilds_a_damaged_cache_file(l05, damage):
    server, sid, ids, _ = l05
    base = f"/api/sessions/{sid}/photos/{ids['A_01.jpg']}/thumb"
    code, _, good = raw_get(server, base)
    assert code == 200
    files = sorted(server.cache.cache_dir.glob("fotolote-*.jpg"), key=lambda f: f.stat().st_size)
    for path in files:  # the thumbnail and its stored base, both ruined
        path.write_bytes(damage)
    code, _, again = raw_get(server, base)
    assert code == 200 and again == good


def test_thumb_route_survives_any_decoder_error(l05, monkeypatch, tmp_path):
    import rawpy

    from fotolote import preview

    server, sid, ids, _ = l05
    errors = iter([rawpy.LibRawError("x"), RuntimeError(str(tmp_path)), MemoryError()])

    def broken(*args, **kwargs):
        raise next(errors)

    monkeypatch.setattr(preview, "_load_proxy_linear", broken)
    for name in ("A_00.jpg", "A_01.jpg", "A_03.jpg"):
        code, body = call(server, f"/api/sessions/{sid}/photos/{ids[name]}/thumb")
        assert_plain_error(code, body, 400, tmp_path)
        assert body["erro"] == "Não foi possível montar a miniatura desta foto."
    monkeypatch.undo()
    assert raw_get(server, f"/api/sessions/{sid}/photos/{ids['A_00.jpg']}/thumb")[0] == 200


def test_listing_and_saving_do_not_wait_for_thumbnails(l05, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from fotolote import preview

    server, sid, ids, _ = l05
    real = preview._load_proxy_linear
    started, release = threading.Event(), threading.Event()
    guard, running, peak = threading.Lock(), [0], [0]

    def slow(path, kind, max_size):
        with guard:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        started.set()
        assert release.wait(20)
        with guard:
            running[0] -= 1
        return real(path, kind, max_size)

    monkeypatch.setattr(preview, "_load_proxy_linear", slow)
    names = [n for n in ids if n != "QUEBRADA.jpg"]
    with ThreadPoolExecutor(len(names) + 2) as pool:
        thumbs = [
            pool.submit(raw_get, server, f"/api/sessions/{sid}/photos/{ids[n]}/thumb")
            for n in names
        ]
        assert started.wait(10)
        began = time.monotonic()
        listing = pool.submit(call, server, f"/api/sessions/{sid}/overview?limit=1")
        saving = pool.submit(
            call, server, f"/api/sessions/{sid}/photos/{ids['B_00.jpg']}/autosave", "POST",
            {"controls": {"shadows": 0.2}, "resposta": "curta"},
        )  # fmt: skip
        try:
            assert listing.result(5)[0] == 200 and saving.result(5)[0] == 200
            waited = time.monotonic() - began
        finally:
            release.set()
        assert all(t.result(30)[0] == 200 for t in thumbs)
    assert waited < 5 and 2 <= peak[0] <= preview.THUMB_WORKERS
    assert web.FotoloteHTTPServer.request_queue_size >= 64


def test_retry_read_routes_bring_a_photo_back_without_a_new_revision(l05, tmp_path):
    server, sid, ids, source = l05
    pid = ids["B_00.jpg"]
    (source / "B_00.jpg").rename(source.parent / "B_00.jpg")
    code, _ = call(  # the older route still records the failure
        server, f"/api/sessions/{sid}/photos/{pid}/controls", "POST",
        {"controls": {"exposure_ev": 0.2}},
    )  # fmt: skip
    assert code == 200
    before = l05_photo_state(server, sid, pid)
    assert before["alerts"] == ["Falha de leitura"]
    code, body = call(server, f"/api/sessions/{sid}/photos/{pid}/retry-read", "POST", {})
    assert code == 200 and (body["lidas"], body["continuam"]) == (0, 1)
    assert body["texto"].startswith("1 foto continua sem leitura")
    (source.parent / "B_00.jpg").rename(source / "B_00.jpg")
    code, body = call(
        server, f"/api/sessions/{sid}/photos/{pid}/retry-read", "POST", {"resposta": "curta"}
    )
    assert code == 200 and (body["lidas"], body["continuam"]) == (1, 0)
    assert body["texto"] == "1 foto voltou a ser lida." and "state" not in body
    assert body["photo"]["alerts"] == []
    assert body["photo"]["recipe_revision_id"] == before["recipe_revision_id"]
    assert set(body) == {"lidas", "continuam", "texto", "photo", "summary", "groups", "salvo_em"}

    # the whole shoot: the repaired file comes in, with a thumbnail
    l05_photo(source / "QUEBRADA.jpg", "NIKON D7000", "2026:08:01 11:09:00", (150, 146, 140))
    code, body = call(server, f"/api/sessions/{sid}/retry-read", "POST", {})
    assert code == 200 and (body["lidas"], body["continuam"]) == (1, 0)
    repaired = next(p for p in body["state"]["photos"] if p["id"] == ids["QUEBRADA.jpg"])
    assert repaired["readable"] is True and repaired["group_id"]
    thumb = f"/api/sessions/{sid}/photos/{ids['QUEBRADA.jpg']}/thumb"
    assert raw_get(server, thumb)[0] == 200
    code, body = call(server, f"/api/sessions/{sid}/retry-read", "POST", {})
    assert code == 200 and body["texto"] == "Nenhuma foto está com falha de leitura."

    code, body = call(server, f"/api/sessions/{sid}/photos/{pid}/retry-read", "POST", {})
    assert_plain_error(code, body, 400, tmp_path)
    assert body["erro"] == "Esta foto não está com falha de leitura."
    code, body = call(server, f"/api/sessions/{sid}/photos/nao_existe/retry-read", "POST", {})
    assert_plain_error(code, body, 404, tmp_path)
    code, body = call(
        server, f"/api/sessions/{sid}/photos/{pid}/retry-read", "POST", {"resposta": "x"}
    )
    assert_plain_error(code, body, 400, tmp_path)
    code, body = call(server, "/api/sessions/s_nao_existe/retry-read", "POST", {})
    assert_plain_error(code, body, 404, tmp_path)
    assert call(server, f"/api/sessions/{sid}/retry-read")[0] in (400, 404)  # POST only


def test_routes_refuse_to_write_while_the_photo_folder_is_out_of_reach(l05, tmp_path):
    server, sid, ids, source = l05
    state = l05_state(server, sid)
    group = next(p for p in state["photos"] if p["id"] == ids["A_00.jpg"])["group_id"]
    chosen = [ids["A_01.jpg"], ids["A_03.jpg"]]
    source.rename(source.with_name("desligada"))
    text = (
        "Não foi possível encontrar a pasta das fotos deste ensaio. Ela pode ter mudado de lugar."
    )
    base = f"/api/sessions/{sid}"
    selection = {"source_ids": chosen, "reference_source_id": ids["A_00.jpg"],
                 "controls": {"shadows": 0.3}}  # fmt: skip
    for path, payload in (
        (f"{base}/selection/preview-apply", selection),
        (f"{base}/selection/apply", selection),
        (f"{base}/selection/apply", {**selection, "modo": "adaptar"}),
        (f"{base}/groups/{group}/apply", {"controls": {"shadows": 0.3}}),
        (f"{base}/groups/{group}/apply", {"controls": {"shadows": 0.3}, "modo": "adaptar",
                                          "reference_source_id": ids["A_00.jpg"]}),
        (f"{base}/groups/{group}/preview-apply", {"controls": {"shadows": 0.3}, "modo": "adaptar",
                                                  "reference_source_id": ids["A_00.jpg"]}),
        (f"{base}/photos/{ids['A_01.jpg']}/autosave", {"controls": {"shadows": 0.3}}),
        (f"{base}/retry-read", {}),
        (f"{base}/photos/{ids['QUEBRADA.jpg']}/retry-read", {}),
    ):  # fmt: skip
        code, body = call(server, path, "POST", payload)
        assert_plain_error(code, body, 400, tmp_path)
        assert body["erro"] == text, path
    after = l05_state(server, sid)
    assert [p["recipe_revision_id"] for p in after["photos"]] == [
        p["recipe_revision_id"] for p in state["photos"]
    ]
    assert [p["alerts"] for p in after["photos"]] == [p["alerts"] for p in state["photos"]]
    assert after["origem"]["disponivel"] is False


def test_selection_apply_takes_the_plan_of_its_preview(l05, monkeypatch, tmp_path):
    from fotolote import session

    server, sid, ids, _ = l05
    reads = []
    real = session.ReviewSession._read_for_adapt
    monkeypatch.setattr(
        session.ReviewSession,
        "_read_for_adapt",
        lambda self, d, row, e: (reads.append(row["id"]), real(self, d, row, e))[1],
    )
    payload = {
        "source_ids": [ids["A_01.jpg"], ids["A_03.jpg"]],
        "reference_source_id": ids["A_00.jpg"],
        "controls": {"exposure_ev": 0.3},
        "modo": "adaptar",
    }
    base = f"/api/sessions/{sid}/selection"
    code, reach = call(server, f"{base}/preview-apply", "POST", payload)
    assert code == 200 and isinstance(reach["plano"], str) and reach["mudaram_no_meio"] == 0
    seen = len(reads)
    assert seen == 3
    code, done = call(server, f"{base}/apply", "POST", {**payload, "plano": reach["plano"]})
    assert code == 200 and done["alteradas"] == reach["vao_mudar"] == 2 and len(reads) == seen
    assert done["mudaram_no_meio"] == 0 and "plano" not in done
    code, body = call(server, f"{base}/apply", "POST", {**payload, "plano": 7})
    assert_plain_error(code, body, 400, tmp_path)
    code, done = call(server, f"{base}/apply", "POST", {**payload, "plano": "desconhecido"})
    assert code == 200 and done["alteradas"] == 0  # computed again, nothing left to change


def test_preset_photo_routes_apply_and_remove_one_photo(running_server):
    server, tmp_path = running_server
    base, tok, sid, state, _ = _open_presets_session(server, tmp_path)
    root = f"/api/sessions/{sid}/presets"
    one = state["groups"][0]["member_ids"][0]
    before = next(p for p in state["photos"] if p["id"] == one)["controls"]
    code, out = _api(base, tok, f"{root}/palco/photo", "POST", {"source_id": one})
    assert code == 200 and out["fotos_afetadas"] == 1
    photo = next(p for p in out["state"]["photos"] if p["id"] == one)
    assert photo["modelo"] == "palco" and photo["controls"] != before
    code, out = _api(base, tok, f"{root}/retirar", "POST", {"source_id": one})
    assert code == 200 and out["fotos_afetadas"] == 1
    photo = next(p for p in out["state"]["photos"] if p["id"] == one)
    assert photo["modelo"] is None and photo["controls"] == before
    assert _api(base, tok, f"{root}/inexistente/photo", "POST", {"source_id": one})[0] == 404
    for path, body in ((f"{root}/palco/photo", {}), (f"{root}/retirar", {"source_id": "x"})):
        code, err = _api(base, tok, path, "POST", body)
        assert code == 400 and err["erro"] and str(tmp_path) not in err["erro"]
    code, _ = request(f"{base}{root}/retirar", method="POST", payload={"source_id": one})[:2]
    assert code == 403


# ---- F26: crop and turn tool (saves by gesture through the autosave route)
def test_crop_gestures_go_through_autosave_clear_and_undo_one_by_one(l05, tmp_path):
    server, sid, ids, _ = l05
    pid = ids["A_00.jpg"]
    url = f"/api/sessions/{sid}/photos/{pid}/autosave"
    rev = l05_photo_state(server, sid, pid)["recipe_revision_id"]
    box = {"rotate_deg": 12.5, "crop": [0.1, 0.2, 0.7, 0.8]}
    code, one = call(
        server, url, "POST",
        {"controls": {"geometry": box}, "chave": "corte-1", "recipe_revision_id": rev,
         "resposta": "curta"},
    )  # fmt: skip
    assert code == 200 and one["gravou"] is True
    assert one["photo"]["geometria"] == {**box, "origem": "manual"}
    code, two = call(
        server, url, "POST",
        {"controls": {"geometry": {"rotate_deg": -30, "crop": None}}, "chave": "corte-2",
         "recipe_revision_id": one["photo"]["recipe_revision_id"], "resposta": "curta"},
    )  # fmt: skip
    assert code == 200 and two["fundiu"] is False and two["photo"]["geometria"]["rotate_deg"] == -30
    code, cleared = call(
        server, url, "POST",
        {"controls": {"geometry": {"rotate_deg": 0, "crop": None}}, "chave": "corte-3",
         "resposta": "curta"},
    )  # fmt: skip
    assert code == 200 and cleared["photo"]["geometria"] is None
    code, back = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert next(p for p in back["photos"] if p["id"] == pid)["geometria"]["rotate_deg"] == -30
    for bad in (
        {"rotate_deg": 46},
        {"rotate_deg": 1e999},
        {"crop": [0.6, 0.1, 0.2, 0.9]},
        {"crop": [0.3, 0.3, 0.3, 0.3]},
        {"crop": [0, 0, 10**400, 1]},
    ):
        code, body = call(server, url, "POST", {"controls": {"geometry": bad}, "chave": "x"})
        assert_plain_error(code, body, 400, tmp_path)


# ---- F26 visor: detail level of the preview route (DETAIL-ROUTE-TESTS) ----
def _big_folder(tmp_path):
    source = tmp_path / "fotos_grandes"
    source.mkdir()
    for idx in range(2):
        make_photo(source / f"G{idx}.jpg", "NIKON D750", f"2026:07:01 10:0{idx}:00")
        with Image.open(source / f"G{idx}.jpg") as small:
            exif = small.getexif().tobytes()
        pixels = np.full((1500, 2400, 3), 120 + idx * 20, dtype=np.uint8)
        Image.fromarray(pixels, "RGB").save(source / f"G{idx}.jpg", "JPEG", exif=exif, quality=92)
    return source


def _open_big(server, tmp_path):
    code, _, body = request(
        f"{server.base_url}/api/sessions",
        method="POST",
        token=server.token,
        payload={"source_dir": str(_big_folder(tmp_path)), "esperar": True},
    )
    assert code in {200, 201}
    created = json.loads(body)
    return created["session_id"], created["photos"][0]["id"]


def _jpeg_size(data):
    with Image.open(io.BytesIO(data)) as img:
        return img.size


def test_preview_route_detail_size_is_larger_and_the_plain_request_is_unchanged(running_server):
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    url = f"{server.base_url}/api/sessions/{sid}/preview/{pid}"
    code, _, plain = request(f"{url}?variant=before", token=server.token)
    code2, _, again = request(f"{url}?variant=before", token=server.token)
    assert code == code2 == 200 and plain == again
    code, kind, detail = request(f"{url}?variant=before&size=detalhe", token=server.token)
    assert code == 200 and "image/jpeg" in kind
    assert max(_jpeg_size(plain)) < max(_jpeg_size(detail)) == 2400
    code, _, adjusted = request(f"{url}?variant=after&size=detalhe", token=server.token)
    assert code == 200 and max(_jpeg_size(adjusted)) == 2400


@pytest.mark.parametrize("bad", ["grande", "2400", "detalhe%20", "0", "-1"])
def test_preview_route_invalid_size_is_a_plain_error(running_server, bad):
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    url = f"{server.base_url}/api/sessions/{sid}/preview/{pid}?variant=before&size={bad}"
    code, _, body = request(url, token=server.token)
    assert code == 400
    text = json.loads(body)["erro"]
    assert "Tamanho" in text and str(tmp_path) not in text and "Traceback" not in text


def test_another_route_answers_while_a_detail_preview_is_being_decoded(running_server, monkeypatch):
    from fotolote import preview

    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    started, release = threading.Event(), threading.Event()
    real = preview._load_proxy_linear

    def slow(path, kind, max_size, native=False):
        if native:
            started.set()
            release.wait(10)
        return real(path, kind, max_size, native)

    monkeypatch.setattr(preview, "_load_proxy_linear", slow)
    answer = {}

    def ask():
        answer["detail"] = request(
            f"{server.base_url}/api/sessions/{sid}/preview/{pid}?variant=before&size=detalhe",
            token=server.token,
        )

    worker = threading.Thread(target=ask)
    worker.start()
    try:
        assert started.wait(10)
        began = time.monotonic()
        code, _, _ = request(f"{server.base_url}/api/sessions/{sid}", token=server.token)
        code2, _, _ = request(
            f"{server.base_url}/api/sessions/{sid}/preview/{pid}?variant=before",
            token=server.token,
        )
        assert code == 200 and code2 == 200
        assert time.monotonic() - began < 5
    finally:
        release.set()
        worker.join(15)
    assert answer["detail"][0] == 200


def test_f26_routes_left_out_and_follow_group_with_undo(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path, approve=False)
    photos = call(server, f"/api/sessions/{sid}")[1]["photos"]
    photo = next(p for p in photos if p["readable"])
    base = f"/api/sessions/{sid}/photos/{photo['id']}"
    code, body = call(server, f"{base}/left-out", "POST", {"fora": True})
    assert code == 200 and body["mudou"] is True
    assert sorted(body) == ["fotos", "groups", "mudou", "summary"]
    (left,) = body["fotos"]
    assert left["id"] == photo["id"] and left["left_out"] is True
    code, over = call(server, f"/api/sessions/{sid}/overview?filtro=fora")
    assert [i["id"] for i in over["itens"]] == [photo["id"]]
    assert over["resumo"]["fora_da_gravacao"] == 1
    assert call(server, f"{base}/left-out", "POST", {"fora": "sim"})[0] == 400
    assert (
        call(server, f"{base}/left-out", "POST", {"fora": False, "recipe_revision_id": 0})[0] == 400
    )
    stale = {"fora": False, "recipe_revision_id": photo["recipe_revision_id"] + 99}
    code, body = call(server, f"{base}/left-out", "POST", stale)
    assert code == 409 and body["erro"] == "A foto mudou. Recarregue a página."
    code, body = call(server, f"/api/sessions/{sid}/undo", "POST", {})
    assert not next(p for p in body["photos"] if p["id"] == photo["id"])["left_out"]
    # the exception and the way back
    code, _ = call(server, f"{base}/autosave", "POST", {"controls": {"exposure_ev": 0.3}})
    assert code == 200
    code, body = call(server, f"{base}/follow-group", "POST", {})
    assert code == 200 and body["mudou"] is True
    assert not next(p for p in body["state"]["photos"] if p["id"] == photo["id"])["is_exception"]
    code, body = call(server, f"{base}/follow-group", "POST", {})
    assert code == 200 and body["mudou"] is False
    assert call(server, f"/api/sessions/{sid}/photos/nao_existe/follow-group", "POST", {})[0] in (
        400,
        404,
    )


# SERVIDOR-RAPIDO-BEGIN: opening in the background (C4) and previews off the server lock (C5)
OPEN_JOB_KEYS = {
    "trabalho",
    "estado",
    "texto",
    "feitas",
    "total",
    "fracao",
    "segundos_passados",
    "segundos_restantes",
    "foto_atual",
    "session_id",
    "erro",
}


class SlowOpen:
    """Stand-in for `session.create_session`: reports progress, then waits for the test.

    Called without `progress` (the `esperar` path) it is the real function at once.
    """

    def __init__(self, real):
        self.real = real
        self.entered = threading.Event()
        self.release = threading.Event()
        self.fail = None
        self.steps = [("procurando", 0, 0, None), ("lendo", 3, 10, "A_03.jpg")]
        self.cancel = None
        self.calls = 0

    def __call__(self, db_path, source_dir, *, detector=None, progress=None, cancel=None, **kw):
        from fotolote import session as fl_session

        if progress is None:
            return self.real(db_path, source_dir, detector=detector, **kw)
        self.calls += 1
        self.cancel = cancel
        for step in self.steps:
            progress(*step)
        self.entered.set()
        deadline = time.monotonic() + 20
        while not self.release.wait(0.02):
            if cancel is not None and cancel.is_set():
                raise fl_session.OpenCancelled
            assert time.monotonic() < deadline, "abertura falsa nunca liberada"
        if self.fail is not None:
            raise self.fail
        return self.real(db_path, source_dir, detector=detector)


@pytest.fixture
def slow_open(monkeypatch):
    from fotolote import session as fl_session

    fake = SlowOpen(fl_session.create_session)
    monkeypatch.setattr(fl_session, "create_session", fake)
    yield fake
    fake.release.set()


def two_photo_folder(tmp_path, name="outra_pasta"):
    folder = tmp_path / name
    folder.mkdir()
    make_photo(folder / "A_00.jpg", "NIKON D750", "2026:07:02 10:00:00")
    make_photo(folder / "A_01.jpg", "NIKON D750", "2026:07:02 10:00:05")
    return folder


def wait_job(server, job, *states):
    def check():
        code, body = call(server, f"/api/open-jobs/{job}")
        assert code == 200
        return body if body["estado"] in states else None

    return wait_for(check)


def test_open_job_runs_outside_the_server_lock_and_reports_progress(
    make_server, tmp_path, slow_open
):
    server = make_server()
    sid, _ = open_approved(server, tmp_path, approve=False)
    pid = next(p for p in call(server, f"/api/sessions/{sid}")[1]["photos"] if p["readable"])["id"]
    folder = two_photo_folder(tmp_path)
    code, body = call(server, "/api/sessions", "POST", {"source_dir": str(folder)})
    assert code == 202 and set(body) == OPEN_JOB_KEYS and body["trabalho"]
    job = body["trabalho"]
    assert slow_open.entered.wait(10)
    # the open session keeps answering while the other folder is being read
    began = time.monotonic()
    assert call(server, f"/api/sessions/{sid}")[0] == 200
    assert call(server, "/api/sessions/latest")[1]["session_id"] == sid
    code, _, _ = request(
        f"{server.base_url}/api/sessions/{sid}/preview/{pid}?variant=before", token=server.token
    )
    assert code == 200 and time.monotonic() - began < 5
    code, now = call(server, "/api/open-jobs/atual")
    assert code == 200 and now["trabalho"] == job and now["estado"] == "lendo"
    assert now["texto"] == "Lendo as fotos: 3 de 10"
    assert (now["feitas"], now["total"], now["foto_atual"]) == (3, 10, "A_03.jpg")
    assert now["fracao"] == pytest.approx(0.02 + 0.55 * 0.3, abs=1e-3)
    assert now["segundos_restantes"] is None and now["session_id"] is None and now["erro"] is None
    assert isinstance(now["segundos_passados"], int)
    code, busy = call(server, "/api/sessions", "POST", {"source_dir": str(folder)})
    assert code == 409 and busy == {"erro": "Uma pasta já está sendo aberta. Aguarde terminar."}
    slow_open.release.set()
    done = wait_job(server, job, "concluido")
    new_sid = done["session_id"]
    assert new_sid and new_sid != sid and done["erro"] is None
    photos = call(server, f"/api/sessions/{new_sid}")[1]["photos"]
    assert done["texto"] == f"Pronto! {len(photos)} fotos abertas." and len(photos) == 2
    assert done["fracao"] == 1.0 and done["segundos_restantes"] == 0
    assert call(server, "/api/sessions/latest")[1]["session_id"] == new_sid
    assert call(server, "/api/open-jobs/atual")[1]["trabalho"] == job
    assert slow_open.calls == 1


def test_open_job_cancel_stops_without_a_session(make_server, tmp_path, slow_open):
    server = make_server()
    db_path = tmp_path / "local_db" / "revisao.sqlite"
    code, body = call(
        server, "/api/sessions", "POST", {"source_dir": str(two_photo_folder(tmp_path))}
    )
    assert code == 202
    job = body["trabalho"]
    assert slow_open.entered.wait(10)
    code, stopping = call(server, f"/api/open-jobs/{job}/cancel", "POST", {})
    assert code == 200 and stopping["estado"] == "parando" and stopping["texto"] == "Parando…"
    stopped = wait_job(server, job, "parado")
    assert stopped["texto"] == "Abertura cancelada. Nenhuma foto foi alterada."
    assert stopped["session_id"] is None and stopped["segundos_restantes"] is None
    assert call(server, "/api/sessions/latest")[1] == {"session_id": None}
    if db_path.exists():
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    # cancelling again changes nothing; a new opening is accepted at once
    assert call(server, f"/api/open-jobs/{job}/cancel", "POST", {})[1]["estado"] == "parado"
    slow_open.release.set()
    code, body = call(
        server, "/api/sessions", "POST", {"source_dir": str(two_photo_folder(tmp_path, "b"))}
    )
    assert code == 202
    assert wait_job(server, body["trabalho"], "concluido")["session_id"]


def test_open_job_failure_is_plain_and_logs_only_the_error_name(
    make_server, tmp_path, slow_open, monkeypatch
):
    events = []
    monkeypatch.setattr(web.applog, "log_event", lambda name, **f: events.append((name, f)))
    server = make_server()
    folder = two_photo_folder(tmp_path)
    slow_open.fail = RuntimeError(f"quebrou em {folder / 'A_00.jpg'}")
    slow_open.release.set()
    code, body = call(server, "/api/sessions", "POST", {"source_dir": str(folder)})
    assert code == 202
    failed = wait_job(server, body["trabalho"], "falhou")
    assert failed["erro"] and failed["texto"] == failed["erro"]
    text = json.dumps(failed, ensure_ascii=False)
    assert str(tmp_path) not in text and "A_00" not in text and "Traceback" not in text
    assert failed["session_id"] is None
    assert events == [("abertura_falhou", {"erro": "RuntimeError"})]
    slow_open.fail = None
    code, body = call(server, "/api/sessions", "POST", {"source_dir": str(folder)})
    assert code == 202  # a failed opening never keeps the next one out


def test_open_refusals_stay_immediate_and_job_routes_need_the_token(make_server, tmp_path):
    server = make_server()
    assert call(server, "/api/open-jobs/atual") == (200, {"trabalho": None})
    a_file = tmp_path / "solta.jpg"
    make_photo(a_file, "NIKON D750", "2026:07:02 10:00:00")
    for bad in (str(tmp_path / "nao_existe"), str(a_file), "  "):
        code, body = call(server, "/api/sessions", "POST", {"source_dir": bad})
        assert code == 400 and body["erro"] and str(tmp_path) not in body["erro"]
    assert call(server, "/api/open-jobs/atual") == (200, {"trabalho": None})
    assert call(server, "/api/open-jobs/a_nao_existe")[0] == 404
    assert call(server, "/api/open-jobs/a_nao_existe/cancel", "POST", {})[0] == 404
    base = server.base_url
    assert request(f"{base}/api/open-jobs/atual")[0] == 403
    assert request(f"{base}/api/open-jobs/atual", token="errado")[0] == 403
    assert request(f"{base}/api/open-jobs/x/cancel", method="POST", payload={})[0] == 403


def test_open_job_estimate_waits_for_fifteen_seconds_and_ten_photos():
    job = web.OpenJob("a_1", started=100.0)
    view = job.view(100.0)
    assert set(view) == OPEN_JOB_KEYS
    assert view["estado"] == "procurando" and view["texto"] == "Procurando as fotos na pasta…"
    assert view["fracao"] == 0.0 and view["segundos_restantes"] is None
    job.progress("lendo", 5, 100, "C:\\pasta\\X.jpg")
    view = job.view(130.0)
    assert view["foto_atual"] == "X.jpg" and view["segundos_passados"] == 30
    assert view["segundos_restantes"] is None  # only 5 photos
    job.progress("lendo", 20, 100, "Y.jpg")
    assert job.view(110.0)["segundos_restantes"] is None  # only 10 seconds
    view = job.view(120.0)
    assert view["fracao"] == pytest.approx(0.13)
    assert view["segundos_restantes"] == round(20 * 0.87 / 0.13)
    job.progress("separando", 1, 2, None)
    view = job.view(121.0)
    assert view["texto"] == "Separando por luz parecida…" and view["foto_atual"] is None
    assert view["fracao"] == pytest.approx(0.61)
    job.progress("editando", 200, 318, "Z.jpg")
    view = job.view(122.0)
    assert view["texto"] == "Editando: 200 de 318"
    assert view["fracao"] == pytest.approx(0.65 + 0.35 * 200 / 318, abs=1e-4)
    assert view["segundos_restantes"] is not None
    job.progress("outra coisa", 1, 1, None)
    job.progress("editando", "x", None, 5)
    assert job.view(122.0)["texto"] == "Editando: 200 de 318"
    one = web.OpenJob("a_2", started=0.0)
    one.finish("concluido", 3.0, session_id="s_1", photos=1)
    assert one.view(9.0)["texto"] == "Pronto! 1 foto aberta."
    assert one.view(9.0)["segundos_passados"] == 3


def test_server_close_stops_an_opening_in_progress(tmp_path, slow_open):
    server = web.create_server(
        tmp_path / "local_db" / "revisao.sqlite", tmp_path / "local_cache", port=0
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    code, body = call(
        server, "/api/sessions", "POST", {"source_dir": str(two_photo_folder(tmp_path))}
    )
    assert code == 202 and slow_open.entered.wait(10)
    began = time.monotonic()
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    assert slow_open.cancel.is_set() and time.monotonic() - began < 5
    assert server.open_jobs.status(body["trabalho"])["estado"] == "parado"


def test_before_and_after_previews_are_made_side_by_side(running_server, monkeypatch):
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    together = threading.Barrier(2, timeout=8)
    calls = []
    real = server.cache.read_preview

    def both(*args, **kwargs):
        calls.append(kwargs.get("variant"))
        together.wait()
        return real(*args, **kwargs)

    monkeypatch.setattr(server.cache, "read_preview", both)
    url = f"{server.base_url}/api/sessions/{sid}/preview/{pid}"
    answers = {}

    def ask(variant):
        answers[variant] = request(f"{url}?variant={variant}", token=server.token)

    workers = [threading.Thread(target=ask, args=(v,)) for v in ("before", "after")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
    assert sorted(calls) == ["after", "before"]
    assert answers["before"][0] == answers["after"][0] == 200


def test_only_the_newest_draft_of_a_photo_is_drawn(running_server, monkeypatch):
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    other = next(
        p["id"] for p in call(server, f"/api/sessions/{sid}")[1]["photos"] if p["id"] != pid
    )
    entered, release = threading.Event(), threading.Event()
    calls = []
    real = server.cache.read_preview

    def gated(*args, **kwargs):
        calls.append(kwargs["controls"]["exposure_ev"])
        if len(calls) == 1:
            entered.set()
            assert release.wait(15)
        return real(*args, **kwargs)

    monkeypatch.setattr(server.cache, "read_preview", gated)
    base = f"{server.base_url}/api/sessions/{sid}/preview"
    answers = {}

    def draft(number, ev, photo=pid):
        body = {"controls": {"exposure_ev": ev}, "ultimo_vale": True}
        answers[number] = request(f"{base}/{photo}", "POST", server.token, body)

    first = threading.Thread(target=draft, args=(1, 0.1))
    first.start()
    assert entered.wait(10)
    late = []
    for number, ev in ((2, 0.2), (3, 0.3)):
        late.append(threading.Thread(target=draft, args=(number, ev)))
        late[-1].start()
        wait_for(lambda n=number: server.drafts.latest((sid, pid)) == n)
    began = time.monotonic()  # another photo and the session answer meanwhile
    draft(4, 0.5, other)
    assert answers[4][0] == 200 and call(server, f"/api/sessions/{sid}")[0] == 200
    assert time.monotonic() - began < 5
    release.set()
    for worker in (first, *late):
        worker.join(20)
    assert answers[1][0] == answers[3][0] == 200
    assert answers[2][0] == 409
    assert json.loads(answers[2][2]) == {"erro": "Prévia substituída."}
    assert calls == [0.1, 0.5, 0.3]  # the replaced draft was never drawn


# REPARO-RASCUNHO-BEGIN
def test_a_preview_that_is_not_a_slider_draft_is_never_replaced(running_server, monkeypatch):
    """The crop picture and the preview of an alert fix ask with the same route: each one is
    drawn, even when slider drafts of the same photo are waiting."""
    server, tmp_path = running_server
    sid, pid = _open_big(server, tmp_path)
    entered, release = threading.Event(), threading.Event()
    calls = []
    real = server.cache.read_preview

    def gated(*args, **kwargs):
        calls.append(kwargs["controls"]["exposure_ev"])
        if len(calls) == 1:
            entered.set()
            assert release.wait(15)
        return real(*args, **kwargs)

    monkeypatch.setattr(server.cache, "read_preview", gated)
    url = f"{server.base_url}/api/sessions/{sid}/preview/{pid}"
    answers = {}

    def ask(number, ev, latest):
        body = {"controls": {"exposure_ev": ev}}
        if latest:
            body["ultimo_vale"] = True
        answers[number] = request(url, "POST", server.token, body)

    first = threading.Thread(target=ask, args=(1, 0.1, True))
    first.start()
    assert entered.wait(10)
    crop = threading.Thread(target=ask, args=(2, 0.2, False))
    crop.start()
    wait_for(lambda: len(calls) == 2)  # drawn at once: it waits for no slider draft
    newer = threading.Thread(target=ask, args=(3, 0.3, True))
    newer.start()
    wait_for(lambda: server.drafts.latest((sid, pid)) == 2)
    release.set()
    for worker in (first, crop, newer):
        worker.join(20)
    assert answers[1][0] == answers[2][0] == answers[3][0] == 200
    assert sorted(calls) == [0.1, 0.2, 0.3]


# REPARO-RASCUNHO-END


# SERVIDOR-RAPIDO-END


# CORPO-RECUSADO-BEGIN
@pytest.mark.parametrize("token", [None, "errado" * 4])
def test_a_refused_post_reads_its_body_so_the_answer_always_arrives(make_server, token):
    """A refused request with a body gets its 403. If the body is left unread, Windows may
    drop the connection before the answer reaches the screen (WinError 10053)."""
    server = make_server()
    body = json.dumps({"pasta": "x" * 900_000}).encode()
    for _ in range(5):
        req = urllib.request.Request(
            server.base_url + "/api/cache/clear",
            data=body,
            headers={
                "Content-Type": "application/json",
                **({"X-Fotolote-Token": token} if token else {}),
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=10)
        assert err.value.code == 403
        assert json.loads(err.value.read()) == {"erro": "Acesso local não autorizado."}


@pytest.mark.parametrize("path", ["/", "/api/queue", "/favicon.ico"])
def test_a_get_with_a_body_reads_it_so_the_answer_always_arrives(make_server, path):
    """Same rule for GET, refused or not: an unread body aborts the connection on Windows."""
    server = make_server()
    expected = 200 if path == "/favicon.ico" else 403
    for _ in range(5):
        code, _, _ = request(
            f"{server.base_url}{path}", token="errado", payload={"pasta": "x" * 900_000}
        )
        assert code == expected


# CORPO-RECUSADO-END


# PRESENCA-BEGIN
def test_the_page_heartbeat_marks_the_page_as_present(running_server):
    server, _ = running_server
    server.last_page_seen = 0.0
    code, _, body = request(f"{server.base_url}/api/presenca", token=server.token)
    assert code == 200 and json.loads(body) == {}
    assert time.monotonic() - server.last_page_seen < 5
    assert request(f"{server.base_url}/api/presenca")[0] == 403  # still needs the token


# PRESENCA-END


# F35-BEGIN
def test_f35_retired_alert_routes_are_unavailable(running_server):
    server, _ = running_server
    for suffix in ("alerts", "alerts/fix", "alerts/dismiss", "alerts/restore"):
        method = "GET" if suffix == "alerts" else "POST"
        code, _, _ = request(
            f"{server.base_url}/api/sessions/unknown/photos/unknown/{suffix}",
            method=method,
            token=server.token,
            payload={} if method == "POST" else None,
        )
        assert code == 404


# F35-END


# F32-BEGIN
def test_f32_selection_before_session_and_cancel(running_server):
    server, root = running_server
    source = build_folder(root)
    status, _, data = request(
        server.base_url + "/api/selection",
        method="POST",
        token=server.token,
        payload={"source_dir": str(source)},
    )
    assert status == 200
    view = json.loads(data)
    assert view["total"] == 7
    assert server._latest_session_id is None
    status, _, _ = request(
        server.base_url + "/api/selection/cancel",
        method="POST",
        token=server.token,
        payload={"token": view["token"]},
    )
    assert status == 200
    assert server._latest_session_id is None


# F32-END


def test_f32_thumbnail_accepts_image_auth_query(running_server):
    server, root = running_server
    source = build_folder(root)
    view = server.selections.start(source)
    item = next(i for i in view["itens"] if i["nome"] != "QUEBRADA.jpg")
    status, kind, _ = request(
        server.base_url
        + "/api/selection/"
        + view["token"]
        + "/"
        + item["id"]
        + "?token="
        + server.token
    )
    assert status == 200 and kind == "image/jpeg"


# F36-BEGIN
def test_f36_http_preview_apply_reuse_conflict(make_server, tmp_path):
    server = make_server()
    sid, _ = open_approved(server, tmp_path, approve=False)
    code, state = call(server, f"/api/sessions/{sid}")
    assert code == 200
    ref = next(p["id"] for p in state["photos"] if p["readable"])
    base = f"/api/sessions/{sid}/all"
    code, preview = call(
        server,
        base + "/preview-apply",
        "POST",
        {
            "reference_source_id": ref,
            "controls": {"temperature": 0.2},
        },
    )
    assert code == 200
    code, result = call(server, base + "/apply", "POST", {"plano": preview["plano"]})
    assert code == 200
    assert result["alteradas"] == preview["vao_mudar"]
    code, _ = call(server, base + "/apply", "POST", {"plano": preview["plano"]})
    assert code == 409


# F36-END


# F34-BEGIN: copy of the adjustments, inspection, restore, preview space
def f34_open(make_server, tmp_path, **kwargs):
    server = make_server(**kwargs)
    # these tests query the database without waiting: nothing else may be writing to it
    server.stacks.prepare = lambda rev: None
    sid, source = open_approved(server, tmp_path, approve=False)
    dest = tmp_path / "copias"
    dest.mkdir()
    return server, sid, source, dest


def f34_adjust(server, sid, value=0.4):
    state = call(server, f"/api/sessions/{sid}")[1]
    pid = next(p["id"] for p in state["photos"] if p["readable"])
    rev = server.get_session(sid)
    rev.apply_individual_controls(pid, {"exposure_ev": value})
    return pid


def f34_copy(server, sid, dest):
    return call(server, f"/api/sessions/{sid}/archive", "POST", {"pasta": str(dest)})


def f34_query(server, sql, args=()):
    conn = sqlite3.connect(server.db_path, timeout=0)
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def f34_restore(server, file, folder):
    code, body = call(
        server, "/api/archive/restore", "POST", {"arquivo": str(file), "pasta": str(folder)}
    )
    assert code == 202, body

    def done():
        status = call(server, "/api/archive/restore")[1]
        return status if status["estado"] != "conferindo" else None

    return wait_for(done)


def f34_listed(server):
    return [i["id"] for i in call(server, "/api/library")[1]["ensaios"]]


def test_f34_copy_is_noted_and_tells_if_something_changed_since(make_server, tmp_path):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    assert call(server, f"/api/sessions/{sid}/archive") == (200, {"copia": None})
    before = f34_query(server, "SELECT changes, saved_at FROM library")
    code, body = f34_copy(server, sid, dest)
    assert code == 200, body
    copia = body["copia"]
    assert set(copia) == {"em", "arquivo", "pasta", "mudou_depois"}
    assert copia["arquivo"] == body["arquivo"] and copia["pasta"] == body["pasta"] == str(dest)
    assert copia["mudou_depois"] is False and copia["em"]
    assert call(server, f"/api/sessions/{sid}/archive") == (200, {"copia": copia})
    assert f34_query(server, "SELECT changes, saved_at FROM library") == before
    f34_adjust(server, sid)
    assert call(server, f"/api/sessions/{sid}/archive")[1]["copia"]["mudou_depois"] is True
    assert call(server, "/api/sessions/s_nao_existe/archive")[0] == 404


def test_f34_change_while_the_file_is_written_is_not_called_copied(
    make_server, tmp_path, monkeypatch
):
    from fotolote import archive

    server, sid, _source, dest = f34_open(make_server, tmp_path)
    real = archive._write_new

    def meanwhile(*args):
        f34_adjust(server, sid)
        return real(*args)

    monkeypatch.setattr(archive, "_write_new", meanwhile)
    assert f34_copy(server, sid, dest)[1]["copia"]["mudou_depois"] is True


def test_f34_counter_and_decisions_come_from_the_same_picture_of_the_database(
    make_server, tmp_path, monkeypatch
):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    rev = server.get_session(sid)
    real, wrote = rev.source_scope, []

    def meanwhile():
        try:
            f34_query(server, "UPDATE sources SET is_exception = 1 - is_exception")
            wrote.append(True)
        except sqlite3.OperationalError:
            wrote.append(False)
        return real()

    monkeypatch.setattr(rev, "source_scope", meanwhile)
    body = f34_copy(server, sid, dest)[1]
    assert wrote and body["copia"]["mudou_depois"] is wrote[0]


def test_f34_copy_that_cannot_be_noted_still_exists_and_says_so(make_server, tmp_path):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    other = sqlite3.connect(server.db_path)
    other.execute("BEGIN IMMEDIATE")  # reading works, writing does not
    try:
        code, body = f34_copy(server, sid, dest)
    finally:
        other.rollback()
        other.close()
    assert code == 200 and body["anotada"] is False, body
    assert (dest / body["arquivo"]).exists() and "anotar" in body["texto"]
    assert body["copia"]["arquivo"] == body["arquivo"]
    assert call(server, f"/api/sessions/{sid}/archive")[1]["copia"] is None


def test_f34_locked_database_makes_no_copy(make_server, tmp_path):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    other = sqlite3.connect(server.db_path)
    other.execute("BEGIN EXCLUSIVE")
    try:
        code, body = f34_copy(server, sid, dest)
    finally:
        other.rollback()
        other.close()
    assert code == 503 and "cópia" in body["erro"], body
    assert str(tmp_path) not in body["erro"] and not list(dest.iterdir())


def test_f34_disk_full_answers_in_plain_text(make_server, tmp_path, monkeypatch):
    from fotolote import archive

    server, sid, _source, dest = f34_open(make_server, tmp_path)

    def full(_descriptor):
        raise OSError(28, "cheio", str(tmp_path))

    monkeypatch.setattr(archive.os, "fsync", full)
    code, body = f34_copy(server, sid, dest)
    assert code == 400 and "espaço" in body["erro"] and str(tmp_path) not in body["erro"]
    assert not list(dest.iterdir())
    assert call(server, f"/api/sessions/{sid}/archive")[1] == {"copia": None}


def test_f34_closing_without_a_copy_loses_nothing(tmp_path):
    db, cache = tmp_path / "db" / "r.sqlite", tmp_path / "cache"
    states = []
    for turn in (0, 1):
        server = web.create_server(db, cache, host="127.0.0.1", port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            if turn == 0:
                sid, _source = open_approved(server, tmp_path, approve=False)
                pid = f34_adjust(server, sid)
            photo = next(
                p for p in call(server, f"/api/sessions/{sid}")[1]["photos"] if p["id"] == pid
            )
            states.append(photo["controls"])
            assert call(server, f"/api/sessions/{sid}/archive")[1] == {"copia": None}
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    assert states[0] == states[1] and states[1]["exposure_ev"] == 0.4


def test_f34_pick_archive_route(make_server, tmp_path):
    from fotolote import folderpicker

    chosen = tmp_path / "c.json"
    answers = [str(chosen), None]

    def picker():
        if not answers:
            raise folderpicker.PickerUnavailable("x")
        return answers.pop(0)

    server = make_server(archive_picker=picker)
    assert request(f"{server.base_url}/api/pick-archive", "POST", None, {})[0] == 403
    assert call(server, "/api/pick-archive", "POST", {}) == (200, {"caminho": str(chosen)})
    assert call(server, "/api/pick-archive", "POST", {}) == (
        200,
        {"caminho": None, "cancelado": True},
    )
    body = call(server, "/api/pick-archive", "POST", {})[1]
    assert body["indisponivel"] is True and "arquivo" in body["texto"]
    server.picker_lock.acquire()
    try:
        assert call(server, "/api/pick-archive", "POST", {})[0] == 409
    finally:
        server.picker_lock.release()


def test_f34_inspect_reads_only(make_server, tmp_path):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    file = dest / f34_copy(server, sid, dest)[1]["arquivo"]
    before = f34_query(server, "SELECT COUNT(*) FROM sessions")
    code, body = call(server, "/api/archive/inspect", "POST", {"arquivo": str(file)})
    assert code == 200, body
    assert body == {
        "nome": "fotos_ensaio",
        "criado_em": json.loads(file.read_bytes())["criado_em"],
        "fotos": 6,
        "aviso_motor": None,
        "aviso_escopo": None,
    }
    assert f34_query(server, "SELECT COUNT(*) FROM sessions") == before
    document = json.loads(file.read_bytes())
    document["motor"]["versao"] = "outro"
    document["escopo"]["modo"] = "arquivos"
    document["ensaio"]["nome"] = "C:\\Users\\alguem\\segredo"
    file.write_text(json.dumps(document), encoding="utf-8")
    body = call(server, "/api/archive/inspect", "POST", {"arquivo": str(file)})[1]
    assert body["aviso_motor"] and body["nome"] == "segredo"
    assert "escolhidas" in body["aviso_escopo"]
    document["versao"] = 5
    file.write_text(json.dumps(document), encoding="utf-8")
    code, body = call(server, "/api/archive/inspect", "POST", {"arquivo": str(file)})
    assert code == 400 and "versão" in body["erro"] and str(tmp_path) not in body["erro"]
    for payload in ({}, {"arquivo": 5}, {"arquivo": str(tmp_path / "nao.json")}):
        code, body = call(server, "/api/archive/inspect", "POST", payload)
        assert code == 400 and "cópia" in body["erro"], (payload, body)


def test_f34_copy_of_a_session_of_chosen_photos_warns(make_server, tmp_path):
    server = make_server()
    source = build_folder(tmp_path)
    rev = server.open_new_session(source, members=["CAM1_00.jpg", "CAM1_01.jpg"], mode="arquivos")
    dest = tmp_path / "copias"
    dest.mkdir()
    file = dest / f34_copy(server, rev.session_id, dest)[1]["arquivo"]
    body = call(server, "/api/archive/inspect", "POST", {"arquivo": str(file)})[1]
    assert body["fotos"] == 2 and "2 fotos escolhidas" in body["aviso_escopo"]
    status = f34_restore(server, file, source)
    assert status["estado"] == "aplicada"
    assert server.get_session(status["sessao"]).source_scope()["modo"] == "arquivos"


def test_f34_restored_session_shows_only_when_whole(make_server, tmp_path, monkeypatch):
    from fotolote import session

    server, sid, source, dest = f34_open(make_server, tmp_path)
    f34_adjust(server, sid)
    file = dest / f34_copy(server, sid, dest)[1]["arquivo"]
    moved = tmp_path / "hd" / "fotos"
    moved.parent.mkdir()
    source.rename(moved)
    real, seen = session.ReviewSession.restore_overlay, {}

    def look(rev, *args, **kwargs):
        seen["id"] = rev.session_id
        seen["listed"] = f34_listed(server)
        seen["current"] = server.current_session_id()
        seen["latest"] = session.latest_session_id(server.db_path)
        seen["get"] = call(server, f"/api/sessions/{rev.session_id}")[0]
        seen["open"] = call(server, f"/api/library/{rev.session_id}/open", "POST", {})[0]
        seen["same"] = session.find_same_scope(server.db_path, moved, rev.source_scope()["membros"])
        return real(rev, *args, **kwargs)

    monkeypatch.setattr(session.ReviewSession, "restore_overlay", look)
    status = f34_restore(server, file, moved)
    assert status["estado"] == "aplicada", status
    new = status["sessao"]
    assert seen == {
        "id": new,
        "listed": [sid],
        "current": sid,
        "latest": sid,
        "get": 400,
        "open": 404,
        "same": None,
    }
    assert f34_listed(server)[0] == new and server.current_session_id() == sid
    state = call(server, f"/api/sessions/{new}")[1]
    assert 0.4 in [p["controls"]["exposure_ev"] for p in state["photos"] if p["readable"]]


F34_FAILURES = {
    "criacao": "CREATE TRIGGER quebra BEFORE INSERT ON recipe_revisions "
    "BEGIN SELECT RAISE(ABORT, 'x'); END",
    "decisoes": "CREATE TRIGGER quebra BEFORE INSERT ON recipe_revisions "
    "WHEN NEW.author = 'restaurada' BEGIN SELECT RAISE(ABORT, 'x'); END",
    "fim": "CREATE TRIGGER quebra BEFORE UPDATE OF incomplete ON library "
    "WHEN NEW.incomplete = 0 BEGIN SELECT RAISE(ABORT, 'x'); END",
}


@pytest.mark.parametrize("point", F34_FAILURES)
def test_f34_failed_restore_leaves_no_visible_session(make_server, tmp_path, point):
    server, sid, source, dest = f34_open(make_server, tmp_path)
    file = dest / f34_copy(server, sid, dest)[1]["arquivo"]
    f34_query(server, F34_FAILURES[point])
    status = f34_restore(server, file, source)
    assert status["estado"] == "falhou" and status["sessao"] is None, status
    assert f34_listed(server) == [sid] and server.current_session_id() == sid
    rows = f34_query(server, "SELECT session_id, incomplete FROM library ORDER BY incomplete")
    assert rows[0] == (sid, 0) and all(flag == 1 for _, flag in rows[1:])
    assert not f34_query(server, "SELECT 1 FROM recipe_revisions WHERE author = 'restaurada'")


F34_KILLED = """
import sys, time
from fotolote import archive, session

class NoFaces:
    available = True
    def detect(self, linear):
        return []

db, file, folder, point = sys.argv[1:]

def stop(*args, **kwargs):
    print("aqui", flush=True)
    time.sleep(120)

if point == "criacao":
    session.ReviewSession._insert_revision = stop
else:
    real = session.ReviewSession.restore_overlay
    def overlay(self, *args, **kwargs):
        if point == "criado":
            stop()
        session.ReviewSession._refresh_group_sample = stop
        return real(self, *args, **kwargs)
    session.ReviewSession.restore_overlay = overlay

manager = archive.RestoreManager(
    lambda pasta, **scope: session.create_session(db, pasta, detector=NoFaces(), **scope)
)
manager.start(file, folder)
time.sleep(120)
"""


@pytest.mark.parametrize("point", ["criacao", "criado", "decisoes"])
def test_f34_process_killed_during_restore_leaves_nothing_visible(tmp_path, point):
    from fotolote import archive, session

    source = build_folder(tmp_path)
    db = tmp_path / "db" / "r.sqlite"
    dest = tmp_path / "copias"
    dest.mkdir()
    with session.create_session(db, source) as rev:
        sid = rev.session_id
        file = archive.export_archive(rev, dest)
    child = subprocess.Popen(
        [sys.executable, "-c", F34_KILLED, str(db), str(file), str(source), point],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        text=True,
    )
    guard = threading.Timer(60, child.kill)
    guard.start()
    try:
        assert child.stdout.readline().strip() == "aqui"
    finally:
        child.kill()
        child.wait(30)
        child.stdout.close()
        guard.cancel()
    assert [i["id"] for i in session.list_library(db)] == [sid]
    assert session.latest_session_id(db) == sid
    members = [p.name for p in source.iterdir()]
    assert session.find_same_scope(db, source, members)["id"] == sid


def test_f34_cache_measure_that_fails_is_not_zero(make_server, tmp_path, monkeypatch):
    server = make_server()

    def fail():
        raise PermissionError(13, "negado", str(tmp_path))

    monkeypatch.setattr(server.cache, "stats", fail)
    code, body = call(server, "/api/cache")
    assert code == 200 and body["bytes"] is None and body["arquivos"] is None, body
    assert "medir" in body["texto"] and str(tmp_path) not in body["texto"]


def test_f34_cache_clear_tells_what_stayed(make_server, tmp_path, monkeypatch):
    server = make_server()
    result = {
        "arquivos_removidos": 1,
        "bytes_liberados": 2048,
        "nao_removidos": 2,
        "bytes_nao_removidos": 4096,
    }
    monkeypatch.setattr(server.cache, "clear", lambda: dict(result))
    code, body = call(server, "/api/cache/clear", "POST", {})
    assert code == 200 and "2 prévias não puderam ser removidas" in body["texto"], body

    def fail():
        raise PermissionError(13, "negado", str(tmp_path))

    monkeypatch.setattr(server.cache, "clear", fail)
    code, body = call(server, "/api/cache/clear", "POST", {})
    assert code == 400 and "Nada foi apagado" in body["erro"], body


# F34-END


# F34-BEGIN: review repairs over HTTP
def test_f34_inspect_of_broken_text_answers(make_server, tmp_path):
    server, sid, _source, dest = f34_open(make_server, tmp_path)
    file = dest / f34_copy(server, sid, dest)[1]["arquivo"]
    document = json.loads(file.read_bytes())
    document["ensaio"]["nome"] = chr(0xD800) + "x"
    file.write_text(json.dumps(document), encoding="ascii")
    code, body = call(server, "/api/archive/inspect", "POST", {"arquivo": str(file)})
    assert code == 200 and body["nome"] == "x", body


def test_f34_cancel_while_the_restored_session_is_prepared(make_server, tmp_path):
    server, sid, source, dest = f34_open(make_server, tmp_path)
    file = dest / f34_copy(server, sid, dest)[1]["arquivo"]
    entered, release = threading.Event(), threading.Event()

    class Held:
        available = True

        def detect(self, linear):
            entered.set()
            assert release.wait(20)
            return []

    server.detector = Held()
    payload = {"arquivo": str(file), "pasta": str(source)}
    assert call(server, "/api/archive/restore", "POST", payload)[0] == 202
    assert entered.wait(20)
    assert call(server, "/api/archive/restore/cancel", "POST", {})[1]["estado"] == "cancelada"
    release.set()
    server.restores.shutdown(20)
    assert call(server, "/api/archive/restore")[1]["estado"] == "cancelada"
    assert f34_listed(server) == [sid] and server.current_session_id() == sid


# F34-END
