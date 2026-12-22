"""F40 synthetic tests: private style map over F38 references."""

# F40-BEGIN
import functools
import hashlib
import io
import json
import os
import random
import re
import socket
import sqlite3
import statistics
from contextlib import closing

import numpy as np
import pytest
from PIL import Image, ImageCms

from photoqa import engine, pairing
from photoqa import style as style_map
from photoqa.__main__ import main
from photoqa.adapter import PendingPair
from photoqa.core import QAError
from photoqa.reference_intake import ReferenceStore

EID = "e001"


@functools.lru_cache(maxsize=1)  # the profile carries a creation time
def icc_bytes():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def rows_of(store, logical_like="%"):
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn:
        return conn.execute(
            "SELECT name,logical,eid,complete FROM objects WHERE logical LIKE ?", (logical_like,)
        ).fetchall()


def empty_store(tmp_path, eid=EID):
    repo = tmp_path / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    store = ReferenceStore(tmp_path / "private_store", repo)
    store.files.remember_grants(
        {
            eid: {
                "particao": "desenvolvimento",
                "permissions": ["medir"],
                "granted_at": "2026-12-21",
                "external_copy_limit_ack": True,
            }
        }
    )
    return store


# ---------------------------------------------------------------- storage extension (L10)


def test_storage_style_and_trial_prefixes_bound_to_owner(tmp_path):
    store = empty_store(tmp_path)
    files = store.files
    for prefix in ("style:e001", "trial:t001:e001"):
        files.save_managed_snapshot(prefix, "e001", b"one")
        files.save_managed_snapshot(prefix, "e001", b"two")
        assert files.load_managed_snapshot(prefix) == ("e001", b"two")
    with pytest.raises(QAError):
        files.save_managed_snapshot("style:e002", "e001", b"x")
    with pytest.raises(QAError):
        files.save_managed_snapshot("trial:t001:e002", "e001", b"x")
    for bad in ("style:../e001", "style:b001", "trial:e001", "other:e001"):
        with pytest.raises(QAError):
            files.save_managed_snapshot(bad, "e001", b"x")
    assert files.managed_prefixes("style") == [("style:e001", "e001")]
    assert files.managed_prefixes("trial") == [("trial:t001:e001", "e001")]
    assert files.managed_prefixes("batch") == []
    with pytest.raises(QAError):
        files.managed_prefixes("nada")


def test_storage_managed_file_is_openable_idempotent_and_discarded(tmp_path):
    store = empty_store(tmp_path)
    files = store.files
    logical = "trial:t001:e001:p001:a"
    name = files.save_managed_file(logical, "e001", b"jpeg-bytes")
    assert re.fullmatch(r"[a-f0-9]{32}\.jpg", name)
    assert (store.root / "objects" / name).read_bytes() == b"jpeg-bytes"
    assert files.save_managed_file(logical, "e001", b"jpeg-bytes") == name
    assert files.managed_file_name(logical, "e001") == name
    assert files.managed_file_name("trial:t001:e001:p001:b", "e001") is None
    digest = hashlib.sha256(b"jpeg-bytes").hexdigest()
    assert files.read_managed(logical, "e001", digest) == b"jpeg-bytes"
    with pytest.raises(QAError):
        files.save_managed_file(logical, "e001", b"other")
    for bad in ("trial:t001:e002:p001", "e001-p001-antes-JPEG", "a:000000000001", "x:..\\y"):
        with pytest.raises(QAError):
            files.save_managed_file(bad, "e001", b"x")
    with pytest.raises(QAError):
        files.save_managed_file("trial:t001:e001:p002", "e001", b"x", suffix=".exe")
    assert files.discard("e001") == 1
    assert not list((store.root / "objects").iterdir())


def test_storage_incomplete_file_is_cleaned_and_revoked_refused(tmp_path):
    store = empty_store(tmp_path)
    files = store.files
    logical = "trial:t001:e001:p001:a"
    name = files.save_managed_file(logical, "e001", b"abc")
    with closing(sqlite3.connect(store.root / "ownership.sqlite3")) as conn, conn:
        conn.execute("UPDATE objects SET complete=0 WHERE name=?", (name,))
    assert files.managed_file_name(logical, "e001") is None
    fresh = files.save_managed_file(logical, "e001", b"abc")
    assert fresh != name and not (store.root / "objects" / name).exists()
    assert [row[3] for row in rows_of(store)] == [1]
    files.mark_revoked("e001", "2026-12-22")
    with pytest.raises(QAError):
        files.save_managed_file("trial:t001:e001:p009", "e001", b"abc")
    with pytest.raises(QAError):
        files.save_managed_snapshot("style:e001", "e001", b"abc")


# ---------------------------------------------------------------- synthetic measures

MOTOR = "a" * 64
PERMISSIONS = ["receber", "manter", "inspecionar", "medir", "descartar"]
CONTROL_NAMES = ("exposure_ev", "shadows")


def record(
    *,
    base="jpeg_camera",
    pb=False,
    estado="identica",
    captura=None,
    dhash=None,
    familia="D750",
    iso=200,
    assunto=0.3,
    escuro=0.0,
    contraluz=0.0,
    dominante=(0.0, 0.0),
    valores=None,
    equivalente=0.5,
):
    values = {axis: 0.0 for axis in pairing.AXES}
    values["recorte"] = 1.0
    values.update(valores or {})
    incomparable = estado == "incomparavel"
    motive = "textura_insuficiente" if incomparable else None

    def comparison(name):
        result = {}
        for axis in pairing.AXES:
            value, reason = values[axis], None
            if incomparable:
                value, reason = None, motive
            elif pb and name != "auto_vs_base" and axis in ("calor", "matiz", "saturacao"):
                value, reason = None, "pb"
            result[axis] = {"valor": value, "motivo": reason}
        return result

    return {
        "metodo": pairing.METHOD_VERSION,
        "base": base,
        "pb": pb,
        "geometria": {
            "estado": estado,
            "motivo": motive,
            "correlacao": 0.9,
            "caixa": None if incomparable else [0.0, 0.0, 1.0, 1.0],
        },
        "entrada": {
            "familia_camera": familia,
            "iso": iso,
            "faixa_iso": "ate_400",
            "escuro": escuro,
            "contraluz": contraluz,
            "assunto": assunto,
            "assunto_parcela": 0.5,
            "estouro": 0.0,
            "dominante": list(dominante),
            "contraste": 2.0,
        },
        "privado": {"captura": captura, "dhash": dhash or "0" * 64},
        "comparacoes": {
            n: comparison(n) for n in ("final_vs_base", "auto_vs_base", "final_vs_auto")
        },
        "canais": None if incomparable else {"estouro": {"final_vs_base": [0.0, 0.0, 0.0]}},
        "percentis": None,
        "distancia_lab": None if incomparable else {"base": 4.0, "auto": 2.0},
        "fracao_valida": None,
        "fracao_local": None,
        "controles_auto": {
            "exposure_ev": 0.25,
            "shadows": 0.0,
            "wb": {"mode": "captura", "gains": [1.0, 1.0, 1.0]},
        },
        "equivalente": None
        if incomparable or equivalente is None
        else {
            "controles": {
                "exposure_ev": {"valor": equivalente, "faixa": [0.0, 1.0], "no_limite": False}
            },
            "residuo_ev": 0.1,
        },
    }


class Fake:
    """Stands in for the pair measurement and the engine signature."""

    def __init__(self, monkeypatch):
        self.records = {}
        self.calls = []
        self.motor = MOTOR
        self.hook = None
        self.counter = 0
        monkeypatch.setattr(pairing, "measure_pair", self.measure)
        monkeypatch.setattr(engine, "signature", lambda: {"assinatura": self.motor})

    def measure(self, before_blob, before_fmt, after_blob, *, max_pixels=0):
        digest = hashlib.sha256(after_blob).hexdigest()
        self.calls.append(digest)
        if self.hook:
            self.hook()
        outcome = self.records[digest]
        if isinstance(outcome, Exception):
            raise outcome
        return json.loads(json.dumps(outcome))


def jpeg(number, tag=0):
    out = io.BytesIO()
    # The comment keeps every synthetic file unique: flat colours may encode identically.
    Image.new("RGB", (16, 12), (number % 256, 80, tag)).save(
        out, "JPEG", quality=95, icc_profile=icc_bytes(), comment=f"{number}-{tag}".encode()
    )
    return out.getvalue()


@pytest.fixture
def fake(monkeypatch):
    return Fake(monkeypatch)


class World:
    def __init__(self, tmp_path, fake):
        self.tmp_path = tmp_path
        self.fake = fake
        self.repo = tmp_path / "repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        self.source = tmp_path / "segredo_joao_fontes"
        self.source.mkdir(parents=True, exist_ok=True)
        self.store = ReferenceStore(tmp_path / "private_store", self.repo)
        self.common = ["--destination", str(self.store.root), "--repository", str(self.repo)]

    def add(
        self,
        eid,
        outcomes,
        *,
        particao="desenvolvimento",
        permissions=PERMISSIONS,
        start=1,
        xmp=None,
    ):
        files = []
        for offset, outcome in enumerate(outcomes):
            pid = f"p{start + offset:03d}"
            self.fake.counter += 1
            for tag, role in enumerate(("antes", "depois")):
                blob = jpeg(self.fake.counter, tag * 200)
                name = f"segredo_joao_{eid}_{pid}_{role}.jpg"
                (self.source / name).write_bytes(blob)
                row = {
                    "ensaio_id": eid,
                    "pair_id": pid,
                    "role": role,
                    "path": name,
                    "size": len(blob),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "format": "JPEG",
                    "width": 16,
                    "height": 12,
                    "icc": hashlib.sha256(icc_bytes()).hexdigest(),
                }
                if xmp is not None and role == "depois":
                    side = self.source / f"{eid}_{pid}.xmp"
                    side.write_text(
                        f'<x xmlns:c="http://ns.adobe.com/camera-raw-settings/1.0/" '
                        f'c:Exposure2012="{xmp}"/>',
                        "utf-8",
                    )
                    row["xmp"] = side.name
                files.append(row)
                if role == "depois":
                    self.fake.records[row["sha256"]] = outcome
        grant = {
            "ensaio_id": eid,
            "particao": particao,
            "permissions": list(permissions),
            "granted_at": "2026-12-21",
            "external_copy_limit_ack": True,
        }
        self.store.intake(
            {
                "version": 1,
                "correspondencias_confirmadas": True,
                "ensaios": [grant],
                "arquivos": files,
            },
            self.source,
        )

    def cli(self, capsys, *argv):
        code = main(["style", *argv, *self.common])
        out = capsys.readouterr().out
        return code, json.loads(out), out

    def measure(self, capsys, eid=EID, *extra):
        return self.cli(capsys, "measure", "--ensaio", eid, *extra)

    def report(self, capsys, *extra):
        code, payload, _ = self.cli(capsys, "report", *extra)
        assert code == 0, payload
        return payload["data"]

    def labels(self, ensaios):
        path = self.tmp_path / "rotulos_privados.json"
        path.write_text(json.dumps({"version": 1, "ensaios": ensaios}), "utf-8")
        return str(path)


@pytest.fixture
def world(tmp_path, fake):
    return World(tmp_path, fake)


LABEL = {"trabalho": "palco", "ambiente": "interna", "luz": ["flash"]}


def spaced(index, **kwargs):
    """A record shot far from every other one (its own burst)."""
    kwargs.setdefault("captura", 1000.0 + 100 * index)
    return record(**kwargs)


def exposure(values, **kwargs):
    return [spaced(i, valores={"exposicao": v}, **kwargs) for i, v in enumerate(values)]


def labelled(world, capsys, ensaios, labels=LABEL):
    for eid, outcomes in ensaios.items():
        world.add(eid, outcomes)
        assert world.measure(capsys, eid)[0] == 0
    return world.report(capsys, "--labels", world.labels({e: labels for e in ensaios}))


def cell_axis(data, axis="exposicao"):
    assert len(data["celulas"]) == 1
    return data["celulas"][0]["eixos"][axis]


# ---------------------------------------------------------------- measure


def test_measure_resumes_without_redecoding_and_report_is_identical(world, fake, capsys):
    world.add("e001", exposure([0.5, 0.6, 0.4]))
    world.add("e002", exposure([0.5, 0.6, 0.4]))
    sources = {p.name: p.read_bytes() for p in world.source.iterdir()}
    managed = {p.name: p.read_bytes() for p in (world.store.root / "objects").iterdir()}

    code, payload, raw = world.measure(capsys, "e001", "--max-pairs", "2")
    assert code == 1 and payload["data"]["complete"] is False
    assert payload["data"]["counts"]["nao_medido"] == 1
    assert "privado" not in raw and "segredo" not in raw
    code, payload, _ = world.measure(capsys, "e001")
    assert code == 0 and payload["data"]["decoded_pairs"] == 1
    assert payload["data"]["cache_hits"] == 2
    code, payload, _ = world.measure(capsys, "e001")
    assert payload["data"]["decoded_pairs"] == 0 and payload["data"]["cache_hits"] == 3
    assert world.measure(capsys, "e002")[0] == 0
    first = world.cli(capsys, "report")[2]
    assert world.cli(capsys, "report")[2] == first

    # Same ensaio measured in a single run gives the same report byte for byte.
    other = World(world.tmp_path / "single_run", fake)
    fake.counter = 0
    other.add("e001", exposure([0.5, 0.6, 0.4]))
    other.add("e002", exposure([0.5, 0.6, 0.4]))
    assert other.measure(capsys, "e001")[0] == 0
    assert other.measure(capsys, "e002")[0] == 0
    assert other.cli(capsys, "report")[2] == first

    assert sources == {p.name: p.read_bytes() for p in world.source.iterdir()}
    now = {p.name: p.read_bytes() for p in (world.store.root / "objects").iterdir()}
    assert all(now[name] == blob for name, blob in managed.items())


def test_interrupt_signal_stops_between_pairs(world, fake, capsys):
    world.add("e001", exposure([0.1, 0.2, 0.3]))
    import signal

    fake.hook = lambda: signal.raise_signal(signal.SIGINT)
    code, payload, _ = world.measure(capsys)
    assert code == 1 and payload["data"]["interrupted"] is True
    assert payload["data"]["decoded_pairs"] == 1
    fake.hook = None
    assert world.measure(capsys)[1]["data"]["decoded_pairs"] == 2


def test_method_or_engine_change_and_manifest_change_invalidate(world, fake, capsys):
    world.add("e001", exposure([0.5, 0.5]))
    world.measure(capsys)
    fake.motor = "b" * 64
    data = world.report(capsys)
    assert data["alcance"]["pares"]["excluidos"] == {"medida_desatualizada": 2}
    assert data["alcance"]["ensaios_excluidos"] == {"medida_desatualizada": 1}
    assert any("medição" in n for n in data["avisos"])
    assert world.measure(capsys)[1]["data"]["decoded_pairs"] == 2
    assert world.report(capsys)["motor"] == "b" * 64
    # A new pair invalidates nothing else.
    world.add("e001", exposure([0.5]), start=3)
    assert world.report(capsys)["alcance"]["pares"]["excluidos"] == {"nao_medido": 1}
    assert world.measure(capsys)[1]["data"]["decoded_pairs"] == 1
    # A removed pair only invalidates itself.
    state = world.store._load()
    state["arquivos"] = {k: r for k, r in state["arquivos"].items() if r["pair_id"] != "p003"}
    world.store._save(state)
    result = world.measure(capsys)[1]["data"]
    assert result["counts"]["total"] == 2 and result["decoded_pairs"] == 0
    assert world.report(capsys)["alcance"]["pares"]["total"] == 2


def test_pending_error_pb_incomparable_and_denominators_close(world, fake, capsys):
    outcomes = [
        spaced(0, valores={"exposicao": 0.5}),
        spaced(1, valores={"exposicao": 0.5}),
        PendingPair("perfil_indeterminado"),
        QAError("falha sintética"),
        spaced(4, pb=True, valores={"exposicao": 0.5}),
        spaced(5, estado="incomparavel"),
        {"metodo": "outro"},
    ]
    world.add("e001", outcomes)
    code, payload, _ = world.measure(capsys)
    data = payload["data"]
    assert code == 2 and data["complete"] is False
    assert data["counts"] == {"total": 7, "ok": 4, "pendente": 1, "erro": 2, "nao_medido": 0}
    assert data["pendentes"]["p003"] == "perfil_indeterminado"
    report = world.report(capsys)
    pairs = report["alcance"]["pares"]
    assert pairs["total"] == pairs["elegiveis"] + sum(pairs["excluidos"].values()) == 7
    assert pairs["excluidos"] == {"erro": 2, "pendente": 1}
    assert sum(c["n_pares"] for c in report["celulas"]) == 4
    assert {c["cor"] for c in report["celulas"]} == {"cor", "pb"}
    for cell in report["celulas"]:
        for axis in cell["eixos"].values():
            assert axis["n_pares"] + sum(axis["excluidos"].values()) == axis["denominador"]
    colour = next(c for c in report["celulas"] if c["cor"] == "cor")
    assert colour["eixos"]["exposicao"]["excluidos"] == {"textura_insuficiente": 1}
    mono = next(c for c in report["celulas"] if c["cor"] == "pb")
    assert mono["eixos"]["calor"]["excluidos"] == {"pb": 1}
    scope = report["alcance"]["ensaios"][0]
    assert scope["pb"] == {"n": 1, "denominador": 4, "fracao": 0.25}
    assert scope["recorte"]["denominador"] == 3
    # Errors are retried, pending pairs are cached.
    assert world.measure(capsys)[1]["data"]["decoded_pairs"] == 2


def test_missing_before_and_corrupted_object(world, fake, capsys):
    world.add("e001", exposure([0.5, 0.5]))
    code, payload, _ = world.measure(capsys, "e001", "--before-source", "nef")
    assert code == 0 and payload["data"]["counts"]["pendente"] == 2 and not fake.calls
    assert world.measure(capsys)[0] == 0
    name = rows_of(world.store, "e001-p002-antes-JPEG")[0][0]
    (world.store.root / "objects" / name).write_bytes(b"corrompido")
    code, payload, raw = world.measure(capsys)
    assert code == 2 and payload["data"]["pendentes"] == {"p002": "erro_integridade"}
    assert str(world.store.root) not in raw


def test_reserve_refused_before_any_read(world, fake, capsys, monkeypatch):
    world.add("e001", exposure([0.5]))
    world.add("e101", exposure([0.5]), particao="reserva_cega")
    world.measure(capsys, "e001")
    # A forged style state for the reserve must never be read either.
    world.store.files.save_managed_snapshot("style:e101", "e101", b"forged")
    seen = []
    files = type(world.store.files)
    for name in (
        "read_resolved",
        "read_managed",
        "verify_managed",
        "resolve_managed",
        "load_managed_snapshot",
    ):
        original = getattr(files, name)

        def spy(self, *args, _original=original, _name=name, **kwargs):
            seen.append((_name, args))
            assert "e101" not in str(args)
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(files, name, spy)
    real_snapshot = ReferenceStore.ensaio_snapshot

    def snapshot(self, ensaio=None, **kwargs):
        assert ensaio != "e101"
        return real_snapshot(self, ensaio, **kwargs)

    monkeypatch.setattr(ReferenceStore, "ensaio_snapshot", snapshot)
    calls = len(fake.calls)
    code, payload, raw = world.measure(capsys, "e101")
    assert code == 2 and "Reserva cega" in payload["error"] and "p001" not in raw
    assert not seen and len(fake.calls) == calls
    data = world.report(capsys)
    assert data["alcance"]["ensaios_excluidos"] == {"reserva_cega": 1}
    assert "e101" not in json.dumps(data)
    assert seen
    code, payload, _ = world.cli(capsys, "report", "--ensaio", "e101")
    assert code == 2 and "Reserva cega" in payload["error"]


def test_revocation_and_permissions(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    world.add("e002", exposure([0.5]))
    world.add("e003", exposure([0.5]), permissions=["receber", "manter", "inspecionar"])
    world.measure(capsys, "e001")
    world.measure(capsys, "e002")
    assert world.measure(capsys, "e003")[0] == 2
    data = world.report(capsys)
    assert data["alcance"]["ensaios_excluidos"] == {"sem_permissao": 1}
    assert [s["ensaio_id"] for s in data["alcance"]["ensaios"]] == ["e001", "e002"]
    world.store.revoke("e002", "2026-12-22")
    assert not rows_of(world.store, "style:e002%")
    data = world.report(capsys)
    assert data["alcance"]["ensaios_excluidos"] == {"revogado": 1, "sem_permissao": 1}
    assert [s["ensaio_id"] for s in data["alcance"]["ensaios"]] == ["e001"]
    assert world.measure(capsys, "e002")[0] == 2
    assert world.cli(capsys, "report", "--ensaio", "e002")[0] == 2
    assert world.cli(capsys, "report", "--ensaio", "e999")[0] == 2


def test_revocation_during_measure_leaves_nothing(world, fake, capsys):
    world.add("e001", exposure([0.5, 0.5]))
    fake.hook = lambda: world.store.revoke("e001", "2026-12-22")
    code, _, _ = world.measure(capsys)
    assert code == 2 and len(fake.calls) == 1
    assert not rows_of(world.store, "style:%")


def test_lock_and_nothing_measured(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    code, payload, _ = world.cli(capsys, "report")
    assert code == 2 and "measure" in payload["error"]
    lock = world.store.root / "style-e001.lock"
    lock.write_bytes(b"")
    assert world.measure(capsys)[0] == 2
    lock.unlink()
    assert world.measure(capsys)[0] == 0
    assert not lock.exists()


def tamper(world, change):
    _, raw = world.store.files.load_managed_snapshot("style:e001")
    state = json.loads(raw)
    change(state)
    world.store.files.save_managed_snapshot("style:e001", "e001", json.dumps(state).encode())


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s.update(extra=1),
        lambda s: s.update(version=2),
        lambda s: s.update(particao="reserva_cega"),
        lambda s: s["pairs"]["p001"].update(status="bom"),
        lambda s: s["pairs"]["p001"].update(reason="texto livre /x"),
        lambda s: s["pairs"]["p001"].update(xmp={"Nome": "1"}),
        lambda s: s["pairs"]["p001"]["registro"].update(extra="segredo"),
        lambda s: s["pairs"]["p001"]["registro"]["entrada"].update(familia_camera="NIKON"),
        lambda s: s["pairs"]["p001"]["registro"]["entrada"].update(iso="200"),
        lambda s: s["pairs"]["p001"]["registro"]["privado"].update(dhash="x"),
        lambda s: s["pairs"]["p001"]["registro"]["comparacoes"]["final_vs_base"][
            "exposicao"
        ].update(valor=True),
        lambda s: s["pairs"]["p001"]["registro"]["controles_auto"].update(exposure_ev=[[[[[1]]]]]),
    ],
)
def test_tampered_state_is_refused(world, fake, capsys, change):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    tamper(world, change)
    for args in (("report",), ("measure", "--ensaio", "e001")):
        code, payload, raw = world.cli(capsys, *args)
        assert code == 2 and "inválido" in payload["error"]
        assert "segredo" not in raw


def test_record_from_another_method_is_discarded(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    tamper(world, lambda s: s["pairs"]["p001"].update(metodo="old-v0", registro={"x": 1}))
    assert world.report(capsys)["alcance"]["pares"]["excluidos"] == {"medida_desatualizada": 1}
    assert world.measure(capsys)[1]["data"]["decoded_pairs"] == 1


def test_cli_flags_are_specific_to_each_operation(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    for argv in (
        ("measure",),
        ("measure", "--ensaio", "e001", "--labels", "x"),
        ("report", "--max-pairs", "1"),
        ("measure", "--ensaio", "p1"),
        ("measure", "--ensaio", "e001", "--before-source", "raw"),
        ("measure", "--ensaio", "e001", "--max-pairs", "0"),
    ):
        assert world.cli(capsys, *argv)[0] == 2


# ---------------------------------------------------------------- report


def test_each_ensaio_weighs_the_same(world, fake, capsys):
    data = labelled(world, capsys, {"e001": exposure([-1.0]), "e002": exposure([1.0] * 30)})
    axis = cell_axis(data)
    assert axis["mediana"] == 0.0
    assert (axis["n_ensaios"], axis["n_pares"], axis["denominador"]) == (2, 31, 31)
    assert axis["estado"] == "exploratoria" and "sentidos_opostos" in axis["motivos"]
    assert axis["politica"] is None
    assert axis["incerteza"] == {"metodo": "deixar_um_ensaio_de_fora", "intervalo": [-1.0, 1.0]}


def test_long_burst_counts_as_one_unit(world, fake, capsys):
    burst = [record(captura=10.0 + i * 1.5, valores={"exposicao": -1.0}) for i in range(20)]
    loose = [spaced(i + 5, valores={"exposicao": 1.0}) for i in range(5)]
    data = labelled(world, capsys, {"e001": burst + loose})
    axis = cell_axis(data)
    assert (axis["n_pares"], axis["n_unidades"], axis["mediana"]) == (25, 6, 1.0)
    assert axis["estado"] == "exploratoria" and axis["motivos"] == ["um_ensaio", "poucos_dados"]
    assert axis["incerteza"] == {"metodo": "nenhuma", "intervalo": None}
    assert axis["excecoes"][0]["pair_id"] == "p001" and len(axis["excecoes"]) == 5


def test_bursts_without_time_use_the_picture_hash(world, fake, capsys):
    near = "0f" * 32
    also = "0f" * 31 + "0e"
    far = "f0" * 32
    outcomes = [record(dhash=h) for h in (near, also, far, "0" * 64, "0" * 64)]
    outcomes.append(record(dhash=near, familia="D7000"))
    data = labelled(world, capsys, {"e001": outcomes})
    assert cell_axis(data)["n_unidades"] == 5


@pytest.mark.parametrize(
    "first,second,policy",
    [
        ([0.0, 0.05, -0.05], [0.0, 0.0, 0.05], "preservar"),
        ([0.5, 0.55, 0.45], [0.5, 0.5, 0.55], "fixar"),
        ([0.2, 1.4, 0.3], [1.1, 0.25, 1.5], "deixar_manual"),
    ],
)
def test_policies(world, fake, capsys, first, second, policy):
    data = labelled(world, capsys, {"e001": exposure(first), "e002": exposure(second)})
    axis = cell_axis(data)
    assert axis["estado"] == "proposta", axis
    assert axis["politica"] == policy


def test_adapt_policy_names_the_variable(world, fake, capsys):
    def ensaio(offset):
        return [
            spaced(i, assunto=0.1 * (i + 1), valores={"exposicao": 1.2 - 0.2 * i + offset})
            for i in range(8)
        ]

    data = labelled(world, capsys, {"e001": ensaio(0.0), "e002": ensaio(0.05)})
    axis = cell_axis(data)
    assert axis["politica"] == "adaptar"
    assert axis["variavel"] == {"nome": "assunto", "sentido": "diminui"}


def test_bootstrap_uncertainty_and_contra_global(world, fake, capsys):
    ensaios = {f"e00{i}": exposure([0.4 + 0.02 * i]) for i in range(1, 6)}
    for eid, outcomes in ensaios.items():
        world.add(eid, outcomes)
        world.measure(capsys, eid)
    world.add("e009", exposure([-1.0]))
    world.measure(capsys, "e009")
    labels = world.labels({e: LABEL for e in ensaios})
    data = world.report(capsys, "--labels", labels)
    cell = next(c for c in data["celulas"] if c["trabalho"] == "palco")
    axis = cell["eixos"]["exposicao"]
    assert axis["incerteza"]["metodo"] == "reamostragem_de_ensaios"
    low, high = axis["incerteza"]["intervalo"]
    assert 0.42 <= low <= axis["mediana"] <= high <= 0.5
    assert axis["contra_global"]["celula"] < axis["contra_global"]["global"]
    unknown = next(c for c in data["celulas"] if c["trabalho"] == "desconhecido")
    other = unknown["eixos"]["exposicao"]
    assert other["motivos"] == ["um_ensaio", "poucos_dados", "rotulo_desconhecido"]
    assert other["contra_global"]["celula"] is None


def test_labels_override_uncertain_and_pending_suggestions(world, fake, capsys):
    outcomes = [
        spaced(0, contraluz=0.4, escuro=0.6, dominante=(1.0, -1.0)),
        spaced(1),
        spaced(2),
    ]
    world.add("e001", outcomes)
    world.add("e002", [spaced(0), spaced(1)])
    world.measure(capsys, "e001")
    world.measure(capsys, "e002")
    labels = world.labels(
        {
            "e001": {
                "trabalho": "palco",
                "ambiente": "interna",
                "pares": {
                    "p002": {"luz": ["flash"]},
                    "p003": {"luz": ["sol"], "incertos": ["luz"]},
                    "p999": {"luz": ["sol"]},
                },
            },
            "e002": {**LABEL, "incertos": ["trabalho"]},
            "e777": LABEL,
        }
    )
    data = world.report(capsys, "--labels", labels)
    assert data["alcance"]["rotulos_ignorados"] == 2
    pending = data["rotulos_pendentes"]
    assert [(p["pair_id"], p["motivo"]) for p in pending] == [
        ("p001", "luz_ausente"),
        ("p003", "luz_incerta"),
    ]
    assert pending[0]["sugestoes"] == [
        {"luz": "contraluz", "confianca": "alta"},
        {"luz": "baixa_luz", "confianca": "media"},
        {"luz": "refletor_colorido", "confianca": "alta"},
    ]
    cells = {(c["trabalho"], tuple(c["luz"])): c for c in data["celulas"]}
    assert cells[("palco", ("flash",))]["n_ensaios"] == 2
    assert "rotulo_incerto" in cells[("palco", ("flash",))]["eixos"]["exposicao"]["motivos"]
    missing = cells[("palco", ("desconhecido",))]["eixos"]["exposicao"]
    assert "rotulo_desconhecido" in missing["motivos"]
    assert "rotulo_incerto" in cells[("palco", ("sol",))]["eixos"]["calor"]["motivos"]
    assert {(e["dimensao"], e["valor"]) for e in data["eixos"]} >= {
        ("luz", "flash"),
        ("luz", "sol"),
        ("familia_camera", "D750"),
        ("faixa_iso", "ate_400"),
    }


def test_equivalent_automatic_and_xmp_summaries(world, fake, capsys):
    world.add("e001", exposure([0.5, 0.5], equivalente=0.75), xmp="0.5")
    world.add("e002", exposure([0.5], equivalente=None, base="nef_neutro"), xmp="1.0")
    world.add("e003", exposure([0.5], equivalente=0.75))
    for eid in ("e001", "e002", "e003"):
        world.measure(capsys, eid)
    data = world.report(capsys)
    assert {(c["ponto_de_partida"]) for c in data["celulas"]} == {"jpeg_camera", "nef_neutro"}
    camera = next(c for c in data["celulas"] if c["ponto_de_partida"] == "jpeg_camera")
    control = camera["equivalente"]["exposure_ev"]
    assert control["valor"]["mediana"] == 0.75
    assert control["diferenca_para_auto"]["mediana"] == 0.5
    assert control["valor"]["denominador"] == 3 and control["valor"]["n_ensaios"] == 2
    assert [p["ensaio_id"] for p in control["por_ensaio"]] == ["e001", "e003"]
    xmp = camera["documentado_xmp"]["campos"]["Exposure2012"]
    assert xmp == {"mediana": 0.5, "n_pares": 2, "n_ensaios": 1, "denominador": 3}
    auto = data["automatico_atual"]
    assert "preferência" in auto["aviso"] and len(auto["limites"]) == 2
    group = next(g for g in auto["grupos"] if g["ponto_de_partida"] == "jpeg_camera")
    assert group["distancia_lab"]["auto"]["mediana"] == 2.0
    assert group["auto_vs_base"]["exposicao"]["denominador"] == 3
    assert data["tolerancias"]["exposicao"] > 0


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"version": 2, "ensaios": {}}',
        '{"version": 1, "ensaios": {}, "x": 1}',
        '{"version": 1, "version": 1, "ensaios": {}}',
        '{"version": 1, "ensaios": {"joao_secreto": {}}}',
        '{"version": 1, "ensaios": {"e001": {"trabalho": "casamento_secreto"}}}',
        '{"version": 1, "ensaios": {"e001": {"ambiente": "rua"}}}',
        '{"version": 1, "ensaios": {"e001": {"luz": "flash"}}}',
        '{"version": 1, "ensaios": {"e001": {"luz": ["flash", "flash"]}}}',
        '{"version": 1, "ensaios": {"e001": {"incertos": ["pares"]}}}',
        '{"version": 1, "ensaios": {"e001": {"nota": "texto livre"}}}',
        '{"version": 1, "ensaios": {"e001": {"pares": {"nome": {}}}}}',
        '{"version": 1, "ensaios": {"e001": {"pares": {"p001": {"pares": {}}}}}}',
        '{"version": 1, "ensaios": {"e001": {"luz": NaN}}}',
        " " * (1024 * 1024) + '{"version": 1, "ensaios": {}}',
        b"\xff\xfe\x00",
        "[" * 100000,
    ],
)
def test_invalid_labels_are_refused_without_echo(world, fake, capsys, content):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    path = world.tmp_path / "nome_secreto.json"
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    code, payload, raw = world.cli(capsys, "report", "--labels", str(path))
    assert code == 2 and payload["error"] == "Arquivo de rótulos inválido."
    assert "secreto" not in raw


def test_labels_inside_repository_missing_or_link_refused(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    inside = world.repo / "rotulos.json"
    inside.write_text('{"version": 1, "ensaios": {}}', "utf-8")
    code, payload, _ = world.cli(capsys, "report", "--labels", str(inside))
    assert code == 2 and "repositório" in payload["error"]
    assert world.cli(capsys, "report", "--labels", str(world.tmp_path / "nada"))[0] == 2
    link = world.tmp_path / "link.json"
    try:
        link.symlink_to(world.labels({}))
    except OSError:
        pytest.skip("Windows sem permissão para criar link simbólico")
    assert world.cli(capsys, "report", "--labels", str(link))[0] == 2


def test_label_symlink_refused_even_without_privilege(world, fake, capsys, monkeypatch):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    path = world.labels({})
    monkeypatch.setattr(style_map.Path, "is_symlink", lambda self: self.name.startswith("rotulos"))
    assert world.cli(capsys, "report", "--labels", path)[0] == 2


def test_output_is_private_and_offline(world, fake, capsys, monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError("Rede proibida")

    monkeypatch.setattr(socket, "socket", forbid)
    monkeypatch.setattr(socket, "create_connection", forbid)
    world.add("e001", [record(captura=1234567.5, dhash="ab" * 32, familia="D7000")])
    measured = world.measure(capsys)[2]
    labels = world.labels({"e001": LABEL})
    raw = world.cli(capsys, "report", "--labels", labels)[2]
    for text in (measured, raw):
        for secret in (
            "segredo",
            "1234567",
            "ab" * 32,
            "NIKON",
            'captura":',
            "dhash",
            'privado"',
            "rotulos_privados",
            str(world.store.root),
            os.path.basename(world.tmp_path),
        ):
            assert secret not in text
    assert set(json.loads(raw)["data"]) == {
        "versao",
        "metodo",
        "motor",
        "avisos",
        "alcance",
        "global",
        "celulas",
        "eixos",
        "automatico_atual",
        "rotulos_pendentes",
        "tolerancias",
    }


# ---------------------------------------------------------------- real measure and engine


def textured(seed, gain=1.0):
    """Blocky linear scene with fine grain; `gain` is a known exposure change."""
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(0.03, 0.35, (15, 20, 1)).repeat(24, 0).repeat(24, 1)
    linear = np.clip(coarse * (1 + rng.normal(0, 0.08, (360, 480, 1))), 0, 1)
    linear = np.clip(linear.repeat(3, 2) * np.array([1.0, 0.9, 0.8]) * gain, 0, 1)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    out = io.BytesIO()
    Image.fromarray(np.rint(srgb * 255).astype(np.uint8)).save(
        out, "JPEG", quality=95, subsampling=0, icc_profile=icc_bytes()
    )
    return out.getvalue()


def add_real(world, eid, seeds, ev):
    files = []
    for number, seed in enumerate(seeds, 1):
        for role, gain in (("antes", 1.0), ("depois", 2.0**ev)):
            blob = textured(seed, gain)
            name = f"segredo_joao_{eid}_{number}_{role}.jpg"
            (world.source / name).write_bytes(blob)
            files.append(
                {
                    "ensaio_id": eid,
                    "pair_id": f"p{number:03d}",
                    "role": role,
                    "path": name,
                    "size": len(blob),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "format": "JPEG",
                    "width": 480,
                    "height": 360,
                    "icc": hashlib.sha256(icc_bytes()).hexdigest(),
                }
            )
    grant = {
        "ensaio_id": eid,
        "particao": "desenvolvimento",
        "permissions": PERMISSIONS,
        "granted_at": "2026-12-21",
        "external_copy_limit_ack": True,
    }
    world.store.intake(
        {"version": 1, "correspondencias_confirmadas": True, "ensaios": [grant], "arquivos": files},
        world.source,
    )


def test_real_measure_and_engine_end_to_end(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("FOTOLOTE_HOME", str(tmp_path / "home"))
    world = World(tmp_path, Fake.__new__(Fake))  # no synthetic stand-ins
    add_real(world, "e001", (1, 2, 5), 0.5)
    add_real(world, "e002", (3, 4, 6), 0.5)
    code, payload, _ = world.measure(capsys, "e001", "--max-pairs", "1")
    assert code == 1, payload
    for eid in ("e001", "e002"):
        code, payload, _ = world.measure(capsys, eid)
        assert code == 0, payload
        assert payload["data"]["counts"]["ok"] == 3
    assert world.measure(capsys, "e001")[1]["data"]["decoded_pairs"] == 0
    labels = world.labels({"e001": LABEL, "e002": LABEL})
    first = world.cli(capsys, "report", "--labels", labels)
    assert first[0] == 0, first[1]
    assert world.cli(capsys, "report", "--labels", labels)[2] == first[2]
    data = first[1]["data"]
    assert data["motor"] == engine.signature()["assinatura"]
    cell = data["celulas"][0]
    exposure_axis = cell["eixos"]["exposicao"]
    assert abs(exposure_axis["mediana"] - 0.5) < 0.1, exposure_axis
    assert exposure_axis["politica"] == "fixar", exposure_axis
    assert cell["eixos"]["recorte"]["politica"] == "preservar"
    assert cell["equivalente"]["exposure_ev"]["valor"]["mediana"] > 0.2
    assert data["automatico_atual"]["grupos"][0]["distancia_lab"]["base"]["n_pares"] == 6
    assert "segredo" not in first[2] and str(tmp_path) not in first[2]


# ---------------------------------------------------------------- review repair


def used_pairs(rng, units, related=False):
    used = []
    for eid in ("e001", "e002"):
        for i in range(units):
            entry = {
                "assunto": rng.random(),
                "escuro": rng.random(),
                "contraluz": rng.random(),
                "estouro": rng.random(),
                "contraste": rng.random(),
                "iso": rng.choice([100, 400, 1600, 3200, 6400]),
            }
            value = entry["assunto"] + rng.gauss(0, 0.05) if related else rng.gauss(0, 0.6)
            used.append(({"eid": eid, "unit": f"p{i}", "registro": {"entrada": entry}}, value))
    return used


@pytest.mark.parametrize("units", [8, 12, 30])
def test_adapting_variable_rarely_fires_on_noise(units):
    rng = random.Random(units)
    trials = 1500
    hits = sum(
        style_map._adapting_variable(used_pairs(rng, units)) is not None for _ in range(trials)
    )
    assert hits / trials <= 0.02, hits / trials


@pytest.mark.parametrize("units", [8, 12, 30])
def test_adapting_variable_still_finds_a_strong_relation(units):
    found = style_map._adapting_variable(used_pairs(random.Random(5), units, related=True))
    assert found == {"nome": "assunto", "sentido": "cresce"}


def test_adapting_variable_needs_eight_units():
    assert style_map._adapting_variable(used_pairs(random.Random(5), 7, related=True)) is None


@pytest.mark.parametrize(
    "first,second",
    [([0.5], [0.5]), ([0.5] * 30, [0.5]), ([0.5] * 2, [0.5] * 2)],
)
def test_thin_data_is_never_a_proposal(world, capsys, first, second):
    data = labelled(world, capsys, {"e001": exposure(first), "e002": exposure(second)})
    axis = cell_axis(data)
    assert axis["estado"] == "exploratoria" and "poucos_dados" in axis["motivos"]
    assert axis["politica"] is None
    group = data["automatico_atual"]["grupos"][0]
    assert "poucos_dados" in group["auto_vs_base"]["exposicao"]["motivos"]


def test_equivalent_carries_reasons_and_limit_count(world, fake, capsys):
    one = [spaced(i, equivalente=1.0) for i in range(3)]
    two = [spaced(i, equivalente=-1.0) for i in range(3)]
    one[0]["equivalente"]["controles"]["exposure_ev"]["no_limite"] = True
    world.add("e001", one, xmp="0.5")
    world.add("e002", two)
    world.measure(capsys, "e001")
    world.measure(capsys, "e002")
    cell = world.report(capsys)["celulas"][0]
    control = cell["equivalente"]["exposure_ev"]
    assert control["n_no_limite"] == 1
    for name in ("valor", "diferenca_para_auto"):
        assert control[name]["estado"] == "exploratoria"
        assert "rotulo_desconhecido" in control[name]["motivos"]
    assert "sentidos_opostos" in control["valor"]["motivos"]
    assert set(cell["documentado_xmp"]["campos"]["Exposure2012"]) == {
        "mediana",
        "n_pares",
        "n_ensaios",
        "denominador",
    }


def test_new_pairs_go_before_error_retries(world, fake, capsys):
    world.add("e001", [QAError("x"), spaced(1), spaced(2)])
    for _ in range(3):
        data = world.measure(capsys, "e001", "--max-pairs", "1")[1]["data"]
        assert data["decoded_pairs"] == 1
    assert data["counts"] == {"total": 3, "ok": 2, "pendente": 0, "erro": 1, "nao_medido": 0}


@pytest.mark.parametrize("error", [IndexError("C:/segredo"), MemoryError()])
def test_any_failure_of_one_pair_is_isolated(world, fake, capsys, error):
    world.add("e001", [spaced(0), error, spaced(2)])
    code, payload, raw = world.measure(capsys)
    assert code == 2 and "segredo" not in raw
    assert payload["data"]["pendentes"] == {"p002": "erro_execucao"}
    assert payload["data"]["counts"]["ok"] == 2


def test_huge_number_in_state_is_reported_as_invalid(world, fake, capsys):
    world.add("e001", exposure([0.5]))
    world.measure(capsys)
    tamper(world, lambda s: s["pairs"]["p001"]["registro"]["privado"].update(captura=10**400))
    code, payload, _ = world.cli(capsys, "report")
    assert code == 2 and "Estado das medidas" in payload["error"]


def test_resampling_draws_are_reused_and_unchanged():
    values = [0.1, 0.4, 0.2, 0.9, 0.3, 0.7]
    rng = random.Random(style_map.BOOTSTRAP_SEED)
    draws = sorted(
        statistics.median(rng.choices(values, k=len(values)))
        for _ in range(style_map.BOOTSTRAP_ROUNDS)
    )
    expected = [round(draws[50], 4), round(draws[-51], 4)]
    assert style_map._uncertainty(values)["intervalo"] == expected
    before = style_map._draws.cache_info().misses
    style_map._uncertainty(list(reversed(values)))
    assert style_map._draws.cache_info().misses == before


# F40-END
