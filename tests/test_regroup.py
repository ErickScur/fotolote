"""F31: "juntar grupos de luz parecidos", server side. Synthetic photos only."""

import json
import shutil
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import numpy as np
import pytest
from PIL import Image

from fotolote import features, groups, regroup, web

MARK = 96, 64


def make_photo(path, second, level=120, camera="NIKON D750"):
    exif = Image.Exif()
    exif[271] = "NIKON CORPORATION"
    exif[272] = camera
    sub = exif.get_ifd(34665)
    sub.update(
        {
            36867: f"2026:07:01 10:{second // 60:02d}:{second % 60:02d}",
            34855: 400,
            33434: 0.01,
            33437: 4.0,
            37385: 0,
            40961: 1,
            42033: f"SN-{camera}",
        }
    )
    pixels = np.empty((MARK[1], MARK[0], 3), dtype=np.uint8)
    pixels[:] = (level, level - 4, level - 8)
    pixels[: 8 + second % 16, :8] = level - 20  # every file is different
    Image.fromarray(pixels, "RGB").save(path, "JPEG", exif=exif, quality=94, subsampling=0)


def fixed_boundaries(monkeypatch, *starts):
    """Open with groups starting at these positions of each camera: the light is what the
    photos say, the division is the one the test wants to start from."""

    def propose(stream, _items, _features):
        order = stream["order"]
        return [order[i] for i in (0, *starts) if i < len(order)], {}

    monkeypatch.setattr(groups, "propose", propose)


@pytest.fixture
def make_server(tmp_path):
    started = []

    def factory():
        server = web.create_server(
            tmp_path / "local_db" / "revisao.sqlite",
            tmp_path / "local_cache",
            host="127.0.0.1",
            port=0,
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


def call(server, path, payload=None, *, method=None, token="ok", host=None):
    headers = {}
    if token is not None:
        headers["X-Fotolote-Token"] = server.token if token == "ok" else token
    if host is not None:
        headers["Host"] = host
    data = None if payload is None else json.dumps(payload).encode()
    if data is not None:
        headers["Content-Type"] = "application/json"
    method = method or ("GET" if payload is None else "POST")
    request = urllib.request.Request(
        server.base_url + path, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def open_shoot(server, tmp_path, photos):
    """`photos`: (name, second, level, camera). Returns (session id, state, source folder)."""
    source = tmp_path / "ensaio"
    source.mkdir(exist_ok=True)
    for name, second, level, camera in photos:
        make_photo(source / name, second, level, camera)
    code, state = call(server, "/api/sessions", {"source_dir": str(source), "esperar": True})
    assert code == 201, state
    return state["session_id"], state, source


def same_light(count, level=120, camera="NIKON D750", start=0, prefix="A"):
    return [(f"{prefix}{i:02d}.jpg", start + 5 * i, level, camera) for i in range(count)]


def url(sid, tail=""):
    return f"/api/sessions/{sid}/regroup{tail}"


def finish(server, sid):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        code, body = call(server, url(sid))
        assert code == 200, body
        if body["estado"] != "calculando":
            return body
        time.sleep(0.02)
    raise AssertionError("o cálculo não terminou")


def preview(server, sid, cameras=False):
    code, body = call(server, url(sid), {"cameras": cameras})
    assert code == 202, body
    return finish(server, sid)


def state_of(server, sid):
    code, state = call(server, f"/api/sessions/{sid}")
    assert code == 200
    return state


def decisions(state):
    """Everything about the photos and groups that a union and its undo must respect."""
    return (
        [{k: v for k, v in g.items()} for g in state["groups"]],
        {p["id"]: {k: v for k, v in p.items() if k != "neighbors"} for p in state["photos"]},
    )


def per_photo(state):
    keys = (
        "controls",
        "recipe_revision_id",
        "approval",
        "left_out",
        "is_exception",
        "pilha",
        "avisos_dispensados",
        "geometria",
        "modelo",
        "adaptacao",
    )
    return {p["id"]: {k: p[k] for k in keys} for p in state["photos"]}


def undo_entries(server, sid):
    return (
        server.get_session(sid)
        ._conn.execute("SELECT COUNT(*) FROM undo_entries WHERE session_id = ?", (sid,))
        .fetchone()[0]
    )


def three_groups(server, tmp_path, monkeypatch):
    fixed_boundaries(monkeypatch, 3, 6)
    sid, state, source = open_shoot(server, tmp_path, same_light(9))
    assert [len(g["member_ids"]) for g in state["groups"]] == [3, 3, 3]
    return sid, state, source


def test_opening_compares_nothing_and_the_get_says_so(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    code, body = call(server, url(sid))
    assert code == 200
    assert body == {
        "estado": "nenhuma",
        "feitas": 0,
        "total": 0,
        "texto": "Ainda não comparei os grupos deste ensaio.",
        "previa": None,
    }


def test_preview_describes_the_union_and_changes_nothing(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, before, _ = three_groups(server, tmp_path, monkeypatch)
    body = preview(server, sid)
    assert body["estado"] == "pronta", body
    assert (body["feitas"], body["total"]) == (9, 9)
    found = body["previa"]
    assert isinstance(found["plano"], str) and found["plano"]
    assert (found["grupos_antes"], found["grupos_depois"]) == (3, 1)
    assert (found["sozinhas_antes"], found["sozinhas_depois"]) == (0, 0)
    assert found["sem_medida"] == 0
    (union,) = found["unioes"]
    assert union["fotos"] == 9
    assert union["de"] == [
        {"id": g["id"], "numero": n, "fotos": 3} for n, g in enumerate(before["groups"], 1)
    ]
    assert union["motivo"] == "Mesma luz em grupos vizinhos"
    ids = {p["id"] for p in before["photos"]}
    assert union["tipica"] in ids
    assert union["escura"] is None or union["escura"] in ids
    assert union["clara"] is None or union["clara"] in ids
    assert union["cameras"] == ["NIKON D750"]
    assert "de 3 grupos ficaria 1" in body["texto"]
    after = state_of(server, sid)
    assert decisions(after) == decisions(before)
    assert after["summary"] == before["summary"]


def test_apply_is_one_undo_step_that_keeps_every_photo_decision(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, state, _ = three_groups(server, tmp_path, monkeypatch)
    first, second = state["groups"][1]["member_ids"][:2]
    revision = {p["id"]: p["recipe_revision_id"] for p in state["photos"]}
    code, _ = call(
        server,
        f"/api/sessions/{sid}/photos/{first}/approval",
        {"status": "approved", "recipe_revision_id": revision[first]},
    )
    assert code == 200
    code, _ = call(server, f"/api/sessions/{sid}/photos/{second}/left-out", {"fora": True})
    assert code == 200
    before = state_of(server, sid)
    steps = undo_entries(server, sid)
    plan = preview(server, sid)["previa"]["plano"]

    code, body = call(server, url(sid, "/apply"), {"plano": plan})
    assert code == 200, body
    assert body["texto"] == "Grupos juntados: agora é 1. Use Desfazer para voltar."
    after = body["state"]
    (group,) = after["groups"]
    assert group["id"] == before["groups"][0]["id"]
    assert group["reference_source_id"] == before["groups"][0]["reference_source_id"]
    assert group["camera_label"] == "NIKON D750"
    assert group["member_ids"] == [i for g in before["groups"] for i in g["member_ids"]]
    assert per_photo(after) == per_photo(before)
    assert undo_entries(server, sid) == steps + 1
    assert call(server, url(sid))[1]["estado"] == "nenhuma"

    code, undone = call(server, f"/api/sessions/{sid}/undo", {})
    assert code == 200
    assert decisions(undone) == decisions(before)

    plan_again = preview(server, sid)["previa"]["plano"]  # and it can be done again
    assert plan_again != plan
    code, body = call(server, url(sid, "/apply"), {"plano": plan_again})
    assert code == 200 and len(body["state"]["groups"]) == 1


def test_different_light_is_not_joined(make_server, tmp_path, monkeypatch):
    fixed_boundaries(monkeypatch, 3)
    server = make_server()
    photos = same_light(3, 50) + same_light(3, 210, start=15, prefix="B")
    sid, state, _ = open_shoot(server, tmp_path, photos)
    steps = undo_entries(server, sid)
    body = preview(server, sid)
    found = body["previa"]
    assert found["unioes"] == [] and found["grupos_antes"] == found["grupos_depois"] == 2
    assert (
        body["texto"] == "Não foi possível encontrar grupos vizinhos com a mesma luz para juntar."
    )
    code, answer = call(server, url(sid, "/apply"), {"plano": found["plano"]})
    assert code == 200 and answer["texto"] == "Não havia grupos para juntar. Nada mudou."
    assert decisions(answer["state"]) == decisions(state)
    assert undo_entries(server, sid) == steps


def test_a_split_made_by_hand_stays(make_server, tmp_path, monkeypatch):
    server = make_server()
    fixed_boundaries(monkeypatch, 3)
    sid, state, _ = open_shoot(server, tmp_path, same_light(9))
    second = state["groups"][1]
    code, state = call(
        server,
        f"/api/sessions/{sid}/groups/split",
        {"group_id": second["id"], "at_source_id": second["member_ids"][3]},
    )
    assert code == 200
    sizes = [len(g["member_ids"]) for g in state["groups"]]
    assert sizes == [3, 3, 3]
    (union,) = preview(server, sid)["previa"]["unioes"]
    assert [part["numero"] for part in union["de"]] == [1, 2]


def test_when_every_boundary_may_be_manual_it_says_why(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, state, _ = open_shoot(server, tmp_path, same_light(9))
    (group,) = state["groups"]
    for at in (3, 6):
        code, state = call(
            server,
            f"/api/sessions/{sid}/groups/split",
            {"group_id": state["groups"][-1]["id"], "at_source_id": group["member_ids"][at]},
        )
        assert code == 200
    body = preview(server, sid)
    assert body["previa"]["unioes"] == []
    assert "mantenho as separações" in body["texto"]


def test_groups_of_a_restored_copy_can_join_again(make_server, tmp_path, monkeypatch):
    """Its groups have the same kind of id as a split by hand, but start where the automatic
    division starts them; a split of hers inside it still stays."""
    server = make_server()
    fixed_boundaries(monkeypatch, 3, 6)
    sid, _, _ = open_shoot(server, tmp_path, same_light(12))
    conn = server.get_session(sid)._conn
    with conn:
        conn.execute("PRAGMA defer_foreign_keys = ON")
        conn.execute("UPDATE sources SET group_id = 'g_' || group_id WHERE group_id IS NOT NULL")
        conn.execute("UPDATE groups SET id = 'g_' || id")
    last = state_of(server, sid)["groups"][2]
    code, _ = call(
        server,
        f"/api/sessions/{sid}/groups/split",
        {"group_id": last["id"], "at_source_id": last["member_ids"][3]},
    )
    assert code == 200
    ready = preview(server, sid)
    (union,) = ready["previa"]["unioes"]
    assert [part["numero"] for part in union["de"]] == [1, 2, 3]
    assert "1 separação feita à mão foi mantida." in ready["texto"]


def test_cancel_stops_the_comparison_itself(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    entered, left = threading.Event(), threading.Event()

    def endless(*_args, check=None, **_kwargs):
        entered.set()
        try:
            for _ in range(2000):
                check()
                time.sleep(0.01)
        except regroup._Stopped:
            left.set()
            raise

    monkeypatch.setattr(groups, "join_similar", endless)
    call(server, url(sid), {})
    assert entered.wait(10)
    call(server, url(sid, "/cancel"), {})
    assert left.wait(2)
    assert call(server, url(sid))[1]["estado"] == "nenhuma"


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE sources SET sha256 = 'outro' WHERE position = 0",
        "UPDATE sources SET readable = 0 WHERE position = 0",
        "UPDATE groups SET camera_label = 'outra' WHERE position = 0",
        "UPDATE groups SET reference_source_id = (SELECT MIN(id) FROM sources s WHERE s.id <> groups.reference_source_id) WHERE position = 0",
    ],
)
def test_the_plan_notices_every_change_of_what_it_describes(
    make_server, tmp_path, monkeypatch, change
):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    plan = preview(server, sid)["previa"]["plano"]
    rev = server.get_session(sid)
    conn = rev._conn
    with rev._lock, conn:  # the program is still working in the background
        conn.execute(change)
    before = [tuple(r) for r in conn.execute("SELECT id, position FROM groups ORDER BY id")]
    assert call(server, url(sid, "/apply"), {"plano": plan})[0] == 409
    assert before == [tuple(r) for r in conn.execute("SELECT id, position FROM groups ORDER BY id")]


def test_groups_after_a_union_are_numbered_without_holes(make_server, tmp_path, monkeypatch):
    server = make_server()
    fixed_boundaries(monkeypatch, 4, 8)
    photos = same_light(8) + same_light(4, level=30, start=40, prefix="B")
    sid, state, _ = open_shoot(server, tmp_path, photos)
    assert len(state["groups"]) == 3
    plan = preview(server, sid)["previa"]["plano"]
    code, _ = call(server, url(sid, "/apply"), {"plano": plan})
    assert code == 200
    rows = server.get_session(sid)._conn.execute("SELECT position FROM groups ORDER BY position")
    assert [r[0] for r in rows] == [0, 1]


def test_nothing_starts_after_the_program_is_closing(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    server.regroups.shutdown()
    code, body = call(server, url(sid), {})
    assert code == 400 and "encerrado" in body["erro"]


def test_two_cameras_join_only_when_asked(make_server, tmp_path, monkeypatch):
    server = make_server()
    photos = [(f"A{i:02d}.jpg", 10 * i, 120, "NIKON D750") for i in range(5)]
    photos += [(f"B{i:02d}.jpg", 10 * i + 4, 120, "NIKON D7000") for i in range(5)]
    sid, state, _ = open_shoot(server, tmp_path, photos)
    assert len(state["groups"]) == 2
    assert preview(server, sid)["previa"]["unioes"] == []
    found = preview(server, sid, cameras=True)["previa"]
    (union,) = found["unioes"]
    assert union["motivo"] == "Mesma luz nas duas câmeras"
    assert union["cameras"] == ["NIKON D7000", "NIKON D750"]
    code, body = call(server, url(sid, "/apply"), {"plano": found["plano"]})
    assert code == 200, body
    (group,) = body["state"]["groups"]
    names = {p["id"]: p["filename"] for p in body["state"]["photos"]}
    ordered = [names[i] for i in group["member_ids"]]
    assert ordered == [name for name, *_ in sorted(photos, key=lambda p: p[1])]
    assert group["camera_label"] not in {g["camera_label"] for g in state["groups"]}
    code, undone = call(server, f"/api/sessions/{sid}/undo", {})
    assert decisions(undone) == decisions(state)


@pytest.mark.parametrize("damage", ["quebrada", "alterada"])
def test_a_photo_that_cannot_be_measured_only_keeps_its_group_apart(
    make_server, tmp_path, monkeypatch, damage
):
    server = make_server()
    sid, _, source = three_groups(server, tmp_path, monkeypatch)
    if damage == "quebrada":
        (source / "A07.jpg").write_bytes(b"corrupt")
    else:
        make_photo(source / "A07.jpg", 35, 122)
    body = preview(server, sid)
    found = body["previa"]
    assert body["estado"] == "pronta" and body["feitas"] == 9
    assert found["sem_medida"] == 1
    (union,) = found["unioes"]
    assert [part["numero"] for part in union["de"]] == [1, 2]
    assert "1 foto não pôde ser lida ou mudou" in body["texto"]


def test_two_photos_that_cannot_be_measured(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, source = three_groups(server, tmp_path, monkeypatch)
    (source / "A07.jpg").write_bytes(b"corrupt")
    (source / "A08.jpg").unlink()
    body = preview(server, sid)
    assert "2 fotos não puderam ser lidas ou mudaram" in body["texto"]


def test_without_the_photo_folder_it_does_not_start(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, source = three_groups(server, tmp_path, monkeypatch)
    shutil.move(source, tmp_path / "outro_lugar")
    code, body = call(server, url(sid), {"cameras": False})
    assert code == 400 and "Não foi possível encontrar a pasta" in body["erro"]
    assert str(tmp_path) not in body["erro"]


def test_the_source_folder_is_only_read(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, source = three_groups(server, tmp_path, monkeypatch)
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in source.iterdir()}
    plan = preview(server, sid)["previa"]["plano"]
    assert call(server, url(sid, "/apply"), {"plano": plan})[0] == 200
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in source.iterdir()} == before


def test_a_plan_of_groups_that_changed_is_refused(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, state, _ = three_groups(server, tmp_path, monkeypatch)
    plan = preview(server, sid)["previa"]["plano"]
    code, merged = call(
        server,
        f"/api/sessions/{sid}/groups/merge",
        {"first_group_id": state["groups"][1]["id"], "second_group_id": state["groups"][2]["id"]},
    )
    assert code == 200
    steps = undo_entries(server, sid)
    code, body = call(server, url(sid, "/apply"), {"plano": plan})
    assert code == 409
    assert body == {
        "erro": "Os grupos mudaram depois desta conferência. Confira de novo antes de juntar."
    }
    assert decisions(state_of(server, sid)) == decisions(merged)
    assert undo_entries(server, sid) == steps
    assert call(server, url(sid))[1]["estado"] == "nenhuma"


def test_an_old_or_unknown_plan_is_refused(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, state, _ = three_groups(server, tmp_path, monkeypatch)
    assert call(server, url(sid, "/apply"), {"plano": "inventado"})[0] == 409
    old = preview(server, sid)["previa"]["plano"]
    preview(server, sid)
    assert call(server, url(sid, "/apply"), {"plano": old})[0] == 409
    assert decisions(state_of(server, sid)) == decisions(state)


@pytest.mark.parametrize(
    ("tail", "payload"),
    [("", {"cameras": "sim"}), ("", {"cameras": 1}), ("/apply", {}), ("/apply", {"plano": 3})],
)
def test_bad_requests(make_server, tmp_path, monkeypatch, tail, payload):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    code, body = call(server, url(sid, tail), payload)
    assert code == 400 and body["erro"]
    assert call(server, url(sid))[1]["estado"] == "nenhuma"


def test_routes_check_token_host_and_session(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    for tail, payload in (("", None), ("", {}), ("/cancel", {}), ("/apply", {"plano": "x"})):
        assert call(server, url(sid, tail), payload, token=None)[0] == 403
        assert call(server, url(sid, tail), payload, token="errado")[0] == 403
        assert call(server, url(sid, tail), payload, host="outro.example")[0] == 403
        code, body = call(server, url("s_nao_existe", tail), payload)
        assert (code, body) == (404, {"erro": "Ensaio não encontrado."})
    assert call(server, url(sid, "/apply"))[0] == 404
    assert call(server, url(sid))[1]["estado"] == "nenhuma"


class Gate:
    """Measuring stops here until released, so a calculation can be caught in the middle."""

    def __init__(self, monkeypatch):
        self.release, self.entered = threading.Event(), threading.Event()
        real = features.measure

        def measure(*args, **kwargs):
            self.entered.set()
            assert self.release.wait(15), "gate nunca liberado"
            return real(*args, **kwargs)

        monkeypatch.setattr(features, "measure", measure)


def worker_threads():
    return [t for t in threading.enumerate() if t.name.startswith("fotolote-regroup")]


def test_second_request_while_calculating_and_cancel(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, state, _ = three_groups(server, tmp_path, monkeypatch)
    gate = Gate(monkeypatch)
    code, body = call(server, url(sid), {})
    assert code == 202
    assert body["estado"] == "calculando" and body["total"] == 9 and body["previa"] is None
    assert gate.entered.wait(10)
    assert call(server, url(sid))[1]["texto"].startswith("Comparando a luz das fotos: 0 de 9")
    code, refused = call(server, url(sid), {"cameras": True})
    assert (code, refused) == (409, {"erro": "Os grupos deste ensaio já estão sendo comparados."})
    assert call(server, url(sid, "/apply"), {"plano": "x"})[0] == 409
    code, cancelled = call(server, url(sid, "/cancel"), {})
    assert code == 200 and cancelled["estado"] == "nenhuma"
    assert call(server, url(sid, "/cancel"), {})[1]["estado"] == "nenhuma"
    gate.release.set()
    assert preview(server, sid)["estado"] == "pronta"
    for thread in worker_threads():
        thread.join(10)
    assert not worker_threads()
    assert decisions(state_of(server, sid)) == decisions(state)


def test_closing_the_program_in_the_middle_leaves_no_thread(tmp_path, monkeypatch):
    server = web.create_server(
        tmp_path / "local_db" / "revisao.sqlite", tmp_path / "local_cache", port=0
    )
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args))
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)
    gate = Gate(monkeypatch)
    assert call(server, url(sid), {})[0] == 202
    assert gate.entered.wait(10)
    server.shutdown()
    threading.Timer(0.3, gate.release.set).start()
    server.server_close()
    serving.join(5)
    assert not worker_threads() and not errors


def test_a_calculation_that_fails_says_so_without_details(make_server, tmp_path, monkeypatch):
    server = make_server()
    sid, _, _ = three_groups(server, tmp_path, monkeypatch)

    def broken(*_args, **_kwargs):
        raise RuntimeError(str(tmp_path))

    monkeypatch.setattr(groups, "join_similar", broken)
    body = preview(server, sid)
    assert body["estado"] == "falhou" and body["previa"] is None
    assert body["texto"] == "Não foi possível comparar os grupos. Nada mudou. Tente de novo."
    assert call(server, url(sid, "/apply"), {"plano": "x"})[0] == 409


@pytest.mark.parametrize(
    ("failure", "status"),
    [(sqlite3.OperationalError("disk I/O error"), 503), (RuntimeError("x"), None)],
)
def test_a_failed_write_in_the_middle_changes_nothing(
    make_server, tmp_path, monkeypatch, failure, status
):
    server = make_server()
    fixed_boundaries(monkeypatch, 3, 6, 9)
    photos = same_light(6, 50) + same_light(6, 210, start=30, prefix="B")
    sid, state, _ = open_shoot(server, tmp_path, photos)
    found = preview(server, sid)["previa"]
    assert len(found["unioes"]) == 2
    steps = undo_entries(server, sid)
    rev = server.get_session(sid)
    real, seen = rev._refresh_group_sample, []

    def second_time_fails(*args):
        seen.append(args)
        if len(seen) == 2:
            raise failure
        real(*args)

    monkeypatch.setattr(rev, "_refresh_group_sample", second_time_fails)
    if status is None:
        with pytest.raises(RuntimeError):
            server.regroups.apply(rev, found["plano"])
    else:
        code, body = call(server, url(sid, "/apply"), {"plano": found["plano"]})
        assert code == status and body["nao_salvo"] is True
    assert len(seen) == 2
    assert decisions(state_of(server, sid)) == decisions(state)
    assert undo_entries(server, sid) == steps
    monkeypatch.setattr(rev, "_refresh_group_sample", real)
    code, body = call(server, url(sid, "/apply"), {"plano": found["plano"]})
    assert code == 200 and len(body["state"]["groups"]) == 2
