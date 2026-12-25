"""F41 synthetic tests: the blind trial tool over F38 references."""

# F41-BEGIN
import functools
import hashlib
import io
import json
import locale
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms

from photoqa import engine, pairing
from photoqa.__main__ import main
from photoqa.adapter import PendingPair
from photoqa.reference_intake import ReferenceStore

DEV = "e001"
PROOF = ("e101", "e102", "e103")
TRIAL = "t001"
BASE_PERMISSIONS = ["receber", "manter", "inspecionar", "medir", "descartar"]
MOTOR = "a" * 64


@functools.lru_cache(maxsize=1)  # the profile carries a creation time
def icc_bytes():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def jpeg(tag):
    out = io.BytesIO()
    Image.new("RGB", (16, 12), (len(tag) % 256, 80, 40)).save(
        out, "JPEG", quality=95, icc_profile=icc_bytes(), comment=tag.encode()
    )
    return out.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Engine:
    """Stands in for the engine and the measures that need real pictures."""

    def __init__(self, monkeypatch):
        self.motor = MOTOR
        self.measures = {}  # sha of an original -> overrides of the automatic measures
        self.seeds = {}  # sha of an original -> thumbnail seed (equal seeds: near duplicates)
        self.broken = set()
        self.renders = []
        self.hook = None
        monkeypatch.setattr(engine, "signature", lambda: {"assinatura": self.motor})
        monkeypatch.setattr(engine, "automatic", self.automatic)
        monkeypatch.setattr(engine, "base_thumbnail", self.thumbnail)
        monkeypatch.setattr(engine, "render", self.render)
        monkeypatch.setattr(pairing, "control_distances", self.distances, raising=False)

    def automatic(self, blob, fmt):
        key = sha(blob)
        if key in self.broken:
            from photoqa.core import QAError

            raise QAError("falha sintética")
        measures = {"iso": 800, "dark": 0.1, "backlight": 0.1, "subject": 0.3}
        extra = dict(self.measures.get(key, {}))
        review = extra.pop("revisao", [])
        measures.update(extra)
        return {"controles": engine.neutral_controls(), "medidas": measures, "revisao": review}

    def thumbnail(self, blob, fmt, size=256):
        seed = self.seeds.get(sha(blob), int(sha(blob)[:12], 16))
        if seed == "flat":
            return np.full((48, 64, 3), 0.2, np.float32)
        rng = np.random.default_rng(seed)
        return rng.uniform(0.02, 0.6, (48, 64, 3)).astype(np.float32)

    def render(self, blob, fmt, controles, max_side=8192):
        if self.hook:
            self.hook()
        self.renders.append((sha(blob), controles["exposure_ev"]))
        return f"jpeg {sha(blob)} {json.dumps(controles, sort_keys=True)}".encode()

    def distances(self, before_blob, before_fmt, after_blob, controls, *, max_pixels=0):
        return {name: round(1.0 + c["exposure_ev"], 4) for name, c in controls.items()}


@pytest.fixture
def fake(monkeypatch):
    return Engine(monkeypatch)


def recipe(ev, name="Receita"):
    return {
        "esquema": "fotolote-modelo",
        "versao": 1,
        "modelo": {"nome": name, "controles": {"exposure_ev": {"op": "somar", "valor": ev}}},
    }


def config(**changes):
    value = {
        "version": 1,
        "desenvolvimento": [DEV],
        "prova": list(PROOF),
        "b": {"modelo": recipe(0.5, "Global"), "intensidade": 1.0},
        "c": [
            {
                "id": "r1",
                "quando": {"trabalho": "palco"},
                "modelo": recipe(1.0, "Palco"),
                "intensidade": 1.0,
            }
        ],
        "lado_maximo": 256,
    }
    value.update(changes)
    return value


def labels(ensaios=PROOF, **fields):
    base = {"trabalho": "palco", "ambiente": "interna", "luz": ["flash"], **fields}
    return {"version": 1, "ensaios": {e: dict(base) for e in ensaios}}


class World:
    def __init__(self, tmp_path):
        self.tmp_path = tmp_path
        self.repo = tmp_path / "repo"
        self.repo.mkdir(parents=True, exist_ok=True)
        self.source = tmp_path / "segredo_joao_fontes"
        self.source.mkdir(parents=True, exist_ok=True)
        self.store = ReferenceStore(tmp_path / "private_store", self.repo)
        self.common = ["--destination", str(self.store.root), "--repository", str(self.repo)]
        self.befores = {}  # (eid, pid) -> sha of the original
        self.afters = {}
        self.blobs = {}

    def add(self, eid, count=2, *, particao=None, permissions=None, before=None, start=1):
        particao = particao or ("desenvolvimento" if eid.startswith("e0") else "reserva_cega")
        if permissions is None:
            extra = "calibrar" if particao != "reserva_cega" else "copiar_trabalho"
            permissions = [*BASE_PERMISSIONS, extra]
        files = []
        for number in range(start, start + count):
            pid = f"p{number:03d}"
            for role in ("antes", "depois"):
                if before and role == "antes" and number - start < len(before):
                    blob = before[number - start]
                else:
                    blob = jpeg(f"{eid} {pid} {role}")
                name = f"segredo_joao_{eid}_{pid}_{role}.jpg"
                (self.source / name).write_bytes(blob)
                (self.befores if role == "antes" else self.afters)[eid, pid] = sha(blob)
                self.blobs[eid, pid, role] = blob
                files.append(
                    {
                        "ensaio_id": eid,
                        "pair_id": pid,
                        "role": role,
                        "path": name,
                        "size": len(blob),
                        "sha256": sha(blob),
                        "format": "JPEG",
                        "width": 16,
                        "height": 12,
                        "icc": sha(icc_bytes()),
                    }
                )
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

    def populate(self, count=2, proof=PROOF):
        self.add(DEV, 2)
        for eid in proof:
            self.add(eid, count)

    def write(self, name, value):
        path = self.tmp_path / name
        path.write_text(json.dumps(value), "utf-8")
        return str(path)

    def cli(self, capsys, *argv):
        code = main(["trial", *argv, *self.common])
        out = capsys.readouterr().out
        return code, json.loads(out), out

    def ok(self, capsys, *argv):
        code, payload, _ = self.cli(capsys, *argv)
        assert code == 0, payload
        return payload["data"]

    def refused(self, capsys, *argv, contains=None, syntax=False):
        code, payload, raw = self.cli(capsys, *argv)
        assert code == 2, payload
        assert syntax or "Argumentos" not in payload["error"], payload
        assert str(self.tmp_path) not in raw and "segredo" not in raw
        if contains:
            assert contains in payload["error"], payload
        return payload["error"]

    def freeze_args(self, cfg=None, marks=None, trial=TRIAL):
        args = ["freeze", trial, "--config", self.write("config.json", cfg or config())]
        marks = labels() if marks is None else marks
        if marks:
            args += ["--labels", self.write("rotulos.json", marks)]
        return args

    def freeze(self, capsys, cfg=None, marks=None, trial=TRIAL):
        return self.ok(capsys, *self.freeze_args(cfg, marks, trial))

    def state(self, eid, trial=TRIAL):
        loaded = self.store.files.load_managed_snapshot(f"trial:{trial}:{eid}")
        return None if loaded is None else json.loads(loaded[1])

    def tamper(self, eid, change):
        state = self.state(eid)
        change(state)
        self.store.files.save_managed_snapshot(
            f"trial:{TRIAL}:{eid}", eid, json.dumps(state).encode()
        )

    def objects(self):
        return {p.name: p.read_bytes() for p in (self.store.root / "objects").iterdir()}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def spy_reads(monkeypatch, world):
    """Record the logical names of every managed object whose bytes are read."""
    seen = []
    files = type(world.store.files)
    original = files.read_managed

    def read(self, logical, eid, digest):
        seen.append(logical)
        return original(self, logical, eid, digest)

    monkeypatch.setattr(files, "read_managed", read)
    return seen


def role_reads(seen, role, eids=PROOF):
    return [name for name in seen if name.split("-")[0] in eids and f"-{role}-" in name]


# ---------------------------------------------------------------- freeze


def test_freeze_saves_the_same_hash_everywhere_and_reads_no_picture(
    world, fake, capsys, monkeypatch
):
    world.populate()
    seen = spy_reads(monkeypatch, world)
    data = world.freeze(capsys)
    assert not seen
    states = {e: world.state(e) for e in (DEV, *PROOF)}
    assert {s["hash"] for s in states.values()} == {data["hash"]}
    assert len({json.dumps(s["config"], sort_keys=True) for s in states.values()}) == 1
    assert "sal" not in states[DEV] and len({states[e]["sal"] for e in PROOF}) == 1
    frozen = states[DEV]["config"]
    assert frozen["motor"]["assinatura"] == MOTOR
    assert frozen["compromisso"] == sha(bytes.fromhex(states["e101"]["sal"]))
    assert states["e101"]["rotulos"]["p001"]["trabalho"] == "palco"
    assert set(frozen["manifestos"]) == {DEV, *PROOF}
    assert data["ensaios_prova"] == 3 and data["pares_prova"] == 6
    canonical = json.dumps(frozen, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert sha(canonical.encode()) == data["hash"]


def test_freeze_is_idempotent_and_refuses_anything_different(world, fake, capsys):
    world.populate()
    first = world.freeze(capsys)
    before = world.objects()
    assert world.freeze(capsys) == first and world.objects() == before
    changed = config(b={"modelo": recipe(0.25), "intensidade": 1.0})
    world.refused(capsys, *world.freeze_args(changed), contains="diferente")
    world.refused(capsys, *world.freeze_args(marks=labels(trabalho="festa")), contains="diferente")
    fake.motor = "b" * 64
    world.refused(capsys, *world.freeze_args(), contains="diferente")
    assert world.objects() == before


def rule(**changes):
    value = dict(config()["c"][0])
    value.update(changes)
    return value


BAD_CONFIGS = [
    {"b": {"modelo": {**recipe(0.5), "versao": 4}, "intensidade": 1.0}},
    {"b": {"modelo": recipe(9.0), "intensidade": 1.0}},
    {"b": {"modelo": recipe(0.5), "intensidade": 1.5}},
    {"c": [rule(modelo={**recipe(0.5), "modelo": {"nome": "x", "controles": {"vinheta": {}}}})]},
    {"c": [rule(quando={"trabalho": "palco", "brilho_final": 0.5})]},
    {"c": [rule(quando={})]},
    {"c": [rule(quando={"escuro_min": 0.6, "escuro_max": 0.2})]},
    {"c": [rule(quando={"trabalho": "desconhecido"})]},
    {"c": [rule(quando={"familia_camera": "NIKON"})]},
    {"c": [rule(), rule()]},
    {"c": []},
    {"desenvolvimento": []},
    {"prova": ["e101", "e101"]},
    {"prova": [DEV]},
    {"lado_maximo": 0},
    {"extra": 1},
]


@pytest.mark.parametrize("change", BAD_CONFIGS)
def test_incompatible_recipe_or_config_is_refused_at_freeze(world, fake, capsys, change):
    world.populate(proof=("e101",))
    change = {"prova": ["e101"], **change}
    world.refused(capsys, *world.freeze_args(config(**change)))
    assert world.store.files.managed_prefixes("trial") == []


def test_freeze_requires_partitions_permissions_and_new_content(world, fake, capsys):
    world.populate()
    world.add("e002", 1, permissions=BASE_PERMISSIONS)  # no calibration
    world.add("e003", 1, particao="reserva_cega")
    world.add("e104", 1, particao="desenvolvimento", permissions=[*BASE_PERMISSIONS, "calibrar"])
    world.add("e105", 1, permissions=BASE_PERMISSIONS)  # no working copy
    world.add("e106", 1, before=[world.blobs[DEV, "p001", "antes"]])
    for change, text in (
        ({"desenvolvimento": ["e002"]}, "Permissão"),
        ({"desenvolvimento": ["e003"]}, "Reserva cega"),
        ({"prova": ["e101", "e104"]}, "Partição"),
        ({"prova": ["e101", "e105"]}, "Permissão"),
        ({"prova": ["e101", "e106"]}, "mesmo conteúdo"),
        ({"prova": ["e101", "e999"]}, None),
    ):
        world.refused(capsys, *world.freeze_args(config(**change)), contains=text)
    world.store.revoke("e103", "2026-12-22")
    world.refused(capsys, *world.freeze_args(), contains="bloqueada")
    assert world.store.files.managed_prefixes("trial") == []


def test_freeze_refuses_bad_ids_and_labels_inside_the_repository(world, fake, capsys):
    world.populate()
    world.refused(capsys, "freeze", "x1", "--config", world.write("c.json", config()))
    inside = world.repo / "rotulos.json"
    inside.write_text(json.dumps(labels()), "utf-8")
    world.refused(capsys, *world.freeze_args(marks={}), "--labels", str(inside))
    world.refused(capsys, "freeze", TRIAL, "--config", str(world.tmp_path / "falta.json"))


# ---------------------------------------------------------------- open


def read_state(world, eid):
    return world.state(eid)


def all_items(world, proof=PROOF):
    result = {}
    for eid in proof:
        state = world.state(eid)
        if state and state["itens"]:
            result.update({iid: {"eid": eid, **row} for iid, row in state["itens"].items()})
    return result


def analysis(world, eid="e101", pid="p001"):
    return world.state(eid)["analise"][pid]


def test_open_generates_three_versions_from_originals_only(world, fake, capsys, monkeypatch):
    world.populate(count=2)
    world.freeze(capsys)
    seen = spy_reads(monkeypatch, world)
    code, payload, raw = world.cli(capsys, "open", TRIAL)
    assert code == 0, payload
    data = payload["data"]
    assert data == {
        "prova_id": TRIAL,
        "pares": 6,
        "itens": 6,
        "gerados": 6,
        "gerados_agora": 6,
        "pendentes": 0,
        "completa": True,
        "interrompida": False,
    }
    assert not role_reads(seen, "depois") and role_reads(seen, "antes")
    items = all_items(world)
    assert sorted(items) == [f"i{n:03d}" for n in range(1, 7)]
    assert all(sorted(row["ordem"]) == ["A", "B", "C"] for row in items.values())
    names = [n for n in world.objects() if n.endswith(".jpg") and len(n) == 36]
    assert len(names) >= 18
    for leak in ("regra", "retorno", "r1", "ordem", "e101", "p001", '"A"', '"B"', '"C"'):
        assert leak not in raw, leak
    row = analysis(world)
    assert row["regra"] == "r1" and row["retorno"] is None
    assert row["controles"]["B"]["exposure_ev"] == 0.5
    assert row["controles"]["C"]["exposure_ev"] == 1.0
    again = world.ok(capsys, "open", TRIAL)
    assert again["gerados_agora"] == 0 and again["completa"]


def test_positions_are_counterbalanced_in_blocks_of_six_per_ensaio(world, fake, capsys):
    world.populate(count=7)
    world.freeze(capsys)
    world.ok(capsys, "open", TRIAL)
    items = all_items(world)
    assert len(items) == 21
    mixed = [items[iid]["eid"] for iid in sorted(items)]
    assert mixed != sorted(mixed)  # random order across ensaios
    for eid in PROOF:
        orders = ["".join(row["ordem"]) for _, row in sorted(items.items()) if row["eid"] == eid]
        assert len(set(orders[:6])) == 6 and len(orders) == 7


def version_hashes(world):
    states = {e: world.state(e) for e in PROOF}
    return {
        (e, iid): (row["pid"], row["ordem"], row["versoes"])
        for e, state in states.items()
        for iid, row in state["itens"].items()
    }


def test_interrupted_open_equals_a_single_run(tmp_path, fake, capsys, monkeypatch):
    from photoqa import trial

    monkeypatch.setattr(trial.secrets, "token_hex", lambda n: "5" * (2 * n))
    single, stepped = World(tmp_path / "um"), World(tmp_path / "dois")
    for world in (single, stepped):
        world.populate()
        world.freeze(capsys)
    single.ok(capsys, "open", TRIAL)
    code, payload, _ = stepped.cli(capsys, "open", TRIAL, "--max-items", "2")
    assert code == 1 and payload["data"]["gerados"] == 2 and not payload["data"]["completa"]
    import signal

    fake.hook = lambda: signal.raise_signal(signal.SIGINT)
    code, payload, _ = stepped.cli(capsys, "open", TRIAL)
    assert code == 1 and payload["data"]["interrompida"] and payload["data"]["gerados_agora"] == 1
    fake.hook = None
    assert stepped.ok(capsys, "open", TRIAL)["gerados"] == 6
    assert version_hashes(single) == version_hashes(stepped)


def fallback_world(world, capsys, fake, when, marks=None, measures=None, extra_rules=()):
    world.populate(count=1)
    if measures:
        fake.measures[world.befores["e101", "p001"]] = measures
    rules = [rule(quando=when), *extra_rules]
    world.freeze(capsys, config(c=rules), labels() if marks is None else marks)
    world.ok(capsys, "open", TRIAL)
    row = analysis(world)
    return row["regra"], row["retorno"], row["controles"]["C"]["exposure_ev"]


@pytest.mark.parametrize(
    "when,marks,measures,reason",
    [
        ({"trabalho": "palco"}, {}, None, "sem_rotulo"),
        ({"trabalho": "palco"}, labels(incertos=["trabalho"]), None, "sem_rotulo"),
        ({"luz": "flash"}, labels(luz=[]), None, "sem_rotulo"),
        ({"escuro_min": 0.05}, None, {"dark": None}, "sem_medida"),
        ({"iso_min": 100}, None, {"iso": None}, "sem_medida"),
        ({"familia_camera": "D750"}, None, None, "sem_medida"),
        ({"assunto_max": 0.9}, None, {"subject": None}, "sem_medida"),
        ({"assunto_max": 0.9}, None, {"revisao": [engine.UNSURE_SUBJECT]}, "sem_medida"),
        ({"trabalho": "festa"}, None, None, "sem_regra"),
        ({"iso_max": 400}, None, None, "sem_regra"),
    ],
)
def test_c_falls_back_to_a_without_trustworthy_context(
    world, fake, capsys, when, marks, measures, reason
):
    assert fallback_world(world, capsys, fake, when, marks, measures) == (None, reason, 0.0)


def test_c_conflicting_rules_fall_back_and_measured_rules_apply(world, fake, capsys):
    other = rule(id="r2", quando={"ambiente": "interna"}, modelo=recipe(2.0))
    found = fallback_world(world, capsys, fake, {"luz": ["flash"]}, extra_rules=[other])
    assert found == (None, "regras_conflitantes", 0.0)


def test_c_rule_with_measures_applies(world, fake, capsys):
    when = {"escuro_min": 0.05, "contraluz_max": 0.2, "assunto_min": 0.2, "iso_min": 400}
    assert fallback_world(world, capsys, fake, when) == ("r1", None, 1.0)


def test_near_duplicates_of_development_and_between_proof_ensaios_retire_ensaios(
    world, fake, capsys
):
    world.populate(proof=("e101", "e102", "e103", "e104", "e105"))
    fake.seeds[world.befores[DEV, "p002"]] = 7
    fake.seeds[world.befores["e101", "p001"]] = 7
    fake.seeds[world.befores["e102", "p001"]] = 9
    fake.seeds[world.befores["e103", "p002"]] = 9
    for key in (("e104", "p001"), ("e105", "p001"), (DEV, "p001")):
        fake.seeds[world.befores[key]] = "flat"
    proof = ["e101", "e102", "e103", "e104", "e105"]
    world.freeze(capsys, config(prova=proof), labels(proof))
    data = world.ok(capsys, "open", TRIAL)
    assert data["itens"] == 4 and data["pares"] == 10
    assert world.state("e101")["retirado"] == "quase_igual_desenvolvimento"
    assert world.state("e102")["retirado"] == "quase_igual_outra_prova"
    assert world.state("e103")["retirado"] == "quase_igual_outra_prova"
    assert world.state("e101")["itens"] == {} and world.state("e104")["retirado"] is None


def test_pairs_that_fail_to_open_stay_pending_in_the_denominator(world, fake, capsys):
    world.populate()
    fake.broken.add(world.befores["e101", "p001"])
    world.freeze(capsys)
    data = world.ok(capsys, "open", TRIAL)
    assert (data["pares"], data["itens"], data["pendentes"]) == (6, 5, 1)
    assert analysis(world)["status"] == "pendente" and analysis(world)["motivo"] == "erro_execucao"


def test_reserve_opened_in_another_trial_is_refused(world, fake, capsys):
    world.populate()
    world.freeze(capsys)
    world.freeze(capsys, trial="t002")
    world.ok(capsys, "open", TRIAL)
    world.refused(capsys, "open", "t002", contains="outra prova")
    world.refused(capsys, *world.freeze_args(trial="t003"), contains="outra prova")
    assert world.freeze(capsys)["prova_id"] == TRIAL  # its own reserve is still frozen


def test_open_refuses_engine_manifest_permission_revocation_and_lock(world, fake, capsys):
    world.populate()
    world.freeze(capsys)
    fake.motor = "b" * 64
    world.refused(capsys, "open", TRIAL, contains="Motor")
    fake.motor = MOTOR
    lock = world.store.root / f"trial-{TRIAL}.lock"
    lock.write_bytes(b"")
    world.refused(capsys, "open", TRIAL, contains="ocupada")
    lock.unlink()
    world.add("e101", 1, start=9)
    world.refused(capsys, "open", TRIAL, contains="mudaram")
    world.refused(capsys, "open", "t009", contains="desconhecida")
    world.refused(capsys, "open", TRIAL, "--max-items", "0")
    world.store.revoke(DEV, "2026-12-22")
    world.refused(capsys, "open", TRIAL, contains="desenvolvimento revogado")
    assert not fake.renders


def test_incomplete_freeze_is_repaired_with_the_same_key(world, fake, capsys):
    world.populate()
    first = world.freeze(capsys)
    salt = world.state("e101")["sal"]
    remove_snapshot(world, DEV)
    remove_snapshot(world, "e102")
    world.refused(capsys, "open", TRIAL, contains="incompleto")
    assert world.freeze(capsys) == first
    assert world.state("e102")["sal"] == salt and world.state(DEV)["hash"] == first["hash"]
    world.ok(capsys, "open", TRIAL)
    remove_snapshot(world, DEV)
    world.refused(capsys, "open", TRIAL, contains="inválido")
    world.refused(capsys, *world.freeze_args(), contains="inválido")


def remove_snapshot(world, eid):
    files = world.store.files
    with files.connection() as conn:
        rows = [r for r in files.rows(conn) if r[1].startswith(f"trial:{TRIAL}:{eid}:")]
        for row in rows:
            (world.store.root / "objects" / row[0]).unlink()
            conn.execute("DELETE FROM objects WHERE name=?", (row[0],))


@pytest.mark.parametrize(
    "eid,change",
    [
        ("e101", lambda s: s.update(hash="0" * 64)),
        ("e101", lambda s: s["config"].update(lado_maximo=64)),
        ("e101", lambda s: s.update(sal="1" * 64)),
        (DEV, lambda s: s.update(extra=1)),
        ("e101", lambda s: s["analise"]["p001"].update(retorno="texto /x")),
        ("e101", lambda s: next(iter(s["itens"].values())).update(ordem=["A", "A", "C"])),
        ("e101", lambda s: next(iter(s["itens"].values())).update(ordem=["segredo"])),
        ("e101", lambda s: next(iter(s["itens"].values())).update(pid="p999")),
    ],
)
def test_tampered_state_is_refused(world, fake, capsys, eid, change):
    opened(world, capsys, proof=("e101",))
    world.tamper(eid, change)
    world.refused(capsys, "open", TRIAL, contains="inválido")


def test_swapped_key_order_is_refused(world, fake, capsys):
    world.populate(count=1)
    world.freeze(capsys)
    world.ok(capsys, "open", TRIAL)

    def swap(state):
        row = next(iter(state["itens"].values()))
        row["ordem"] = row["ordem"][::-1]

    world.tamper("e101", swap)
    world.refused(capsys, "open", TRIAL, contains="inválido")


# ---------------------------------------------------------------- next and rate

LEAKS = ('"A"', '"B"', '"C"', "regra", "retorno", "ordem", "r1", "e101", "e102", "e103")


def rating(item, version, verdicts=("aceito", "aceito", "aceito"), seconds=30, *extra):
    luz, cor, detalhe = verdicts
    return [
        "rate",
        TRIAL,
        "--item",
        item,
        "--version",
        version,
        "--luz",
        luz,
        "--cor",
        cor,
        "--detalhe",
        detalhe,
        "--ativos",
        str(seconds),
        *extra,
    ]


def opened(world, capsys, count=2, proof=PROOF):
    """Freeze and open; tests about a single item use one proof ensaio to stay fast."""
    world.populate(count=count, proof=proof)
    world.freeze(capsys, config(prova=list(proof)), labels(proof))
    world.ok(capsys, "open", TRIAL)


def test_next_shows_managed_names_only_and_advances(world, fake, capsys):
    opened(world, capsys, count=1)
    code, payload, raw = world.cli(capsys, "next", TRIAL)
    assert code == 0, payload
    data = payload["data"]
    assert data["item"] == "i001" and (data["posicao"], data["total"]) == (1, 3)
    assert sorted(data["versoes"]) == ["V1", "V2", "V3"]
    objects = world.objects()
    order = all_items(world)["i001"]["ordem"]
    assert [sha(objects[data["versoes"][v]]) for v in ("V1", "V2", "V3")] == (
        all_items(world)["i001"]["versoes"]
    )
    assert len(order) == 3
    for leak in LEAKS:
        assert leak not in raw, leak
    for version in ("V1", "V2"):
        code, payload, raw = world.cli(capsys, *rating("i001", version))
        assert code == 0, payload
        for leak in LEAKS:
            assert leak not in raw, leak
    half = world.ok(capsys, "next", TRIAL)
    assert half["item"] == "i001" and half["avaliadas"] == ["V1", "V2"]
    world.ok(capsys, *rating("i001", "V3"))
    assert world.ok(capsys, "next", TRIAL)["item"] == "i002"
    for item in ("i002", "i003"):
        for version in ("V1", "V2", "V3"):
            last = world.ok(capsys, *rating(item, version))
    assert last == {"prova_id": TRIAL, "item": "i003", "version": "V3", "avaliados": 3, "itens": 3}
    assert world.ok(capsys, "next", TRIAL) == {"prova_id": TRIAL, "fim": True, "total": 3}


def test_notes_are_refused_without_changing_anything(world, fake, capsys):
    opened(world, capsys, count=1)
    world.ok(capsys, *rating("i001", "V1", seconds=12.5))
    before = world.objects()
    bad = [
        rating("i001", "V1"),
        rating("i999", "V1"),
        rating("i001", "V4"),
        rating("i001", "V2", ("bom", "aceito", "aceito")),
        rating("i001", "V2", seconds=-1),
        rating("i001", "V2", seconds=86401),
        rating("i001", "V2", seconds="nan"),
        rating("i001", "V2", seconds="inf"),
        rating("i001", "V2", ("aceito",) * 3, 3, "--espera", "-1"),
        rating("i001", "V2", ("aceito",) * 3, 3, "--grave", "feio"),
    ]
    for argv in bad:
        world.refused(capsys, *argv)
    world.refused(capsys, *rating("i001", "V2")[:-2], syntax=True)
    fake.motor = "b" * 64
    world.refused(capsys, "next", TRIAL, contains="Motor")
    world.refused(capsys, *rating("i001", "V2"), contains="Motor")
    assert world.objects() == before


def note_of(world, item, version):
    row = all_items(world)[item]
    return world.state(row["eid"])["itens"][item]["notas"][version]


def test_notes_keep_time_wait_severe_reasons_and_revisions(world, fake, capsys):
    opened(world, capsys, count=1, proof=("e101",))
    world.ok(capsys, *rating("i001", "V1", seconds=40))
    assert note_of(world, "i001", "V1") == {
        "luz": "aceito",
        "cor": "aceito",
        "detalhe": "aceito",
        "ativos": 40.0,
        "espera": None,
        "graves": [],
        "revisoes": 0,
    }
    fixed = rating(
        "i001",
        "V1",
        ("refazer", "ajuste_leve", "aceito"),
        55,
        "--corrigir",
        "--espera",
        "0",
        "--grave",
        "artefato",
        "--grave",
        "cor_errada",
        "--grave",
        "artefato",
    )
    world.ok(capsys, *fixed)
    note = note_of(world, "i001", "V1")
    assert (note["revisoes"], note["espera"], note["graves"]) == (
        1,
        0.0,
        ["artefato", "cor_errada"],
    )


@pytest.mark.parametrize(
    "change",
    [
        {"ativos": -1},
        {"ativos": True},
        {"luz": "otimo"},
        {"graves": ["nada"]},
        {"revisoes": "1"},
        {"extra": 1},
    ],
)
def test_tampered_note_is_refused(world, fake, capsys, change):
    opened(world, capsys, count=1, proof=("e101",))
    world.ok(capsys, *rating("i001", "V1"))
    eid = all_items(world)["i001"]["eid"]
    world.tamper(eid, lambda s: s["itens"]["i001"]["notas"]["V1"].update(change))
    world.refused(capsys, "next", TRIAL, contains="inválido")


def test_next_refuses_an_altered_version_file_and_an_unopened_trial(world, fake, capsys):
    world.populate(count=1)
    world.freeze(capsys)
    world.refused(capsys, "next", TRIAL, contains="abert")
    world.refused(capsys, *rating("i001", "V1"))
    assert world.cli(capsys, "open", TRIAL, "--max-items", "1")[0] == 1
    name = world.ok(capsys, "next", TRIAL)["versoes"]["V2"]
    for version in ("V1", "V2", "V3"):
        world.ok(capsys, *rating("i001", version))
    world.refused(capsys, "next", TRIAL, contains="incompleta")
    world.refused(capsys, *rating("i002", "V1"))
    world.store.files.check_root()
    (world.store.root / "objects" / name).write_bytes(b"outra")
    world.tamper(all_items(world)["i001"]["eid"], lambda s: s["itens"]["i001"]["notas"].pop("V1"))
    world.refused(capsys, "next", TRIAL)


# ---------------------------------------------------------------- close


def rate_all(world, capsys, verdicts=None, seconds=None, extra=None, items=None, proof=PROOF):
    """Rate by the hidden key, so each alternative gets a chosen verdict and time."""
    for iid, row in sorted(all_items(world, proof).items()):
        if items and iid not in items:
            continue
        for index, letters in enumerate(row.get("grupos") or row["ordem"]):
            version, letter = f"V{index + 1}", letters[0]
            world.ok(
                capsys,
                *rating(
                    iid,
                    version,
                    (verdicts or {}).get(letter, ("aceito",) * 3),
                    (seconds or {}).get(letter, 30),
                    *(extra or {}).get(letter, ()),
                ),
            )


def test_finals_are_read_only_at_close(world, fake, capsys, monkeypatch):
    world.populate(count=1)
    world.freeze(capsys)
    seen = spy_reads(monkeypatch, world)
    world.ok(capsys, "open", TRIAL)
    world.ok(capsys, "next", TRIAL)
    rate_all(world, capsys)
    assert not role_reads(seen, "depois")
    data = world.ok(capsys, "close", TRIAL)
    assert data == {
        "prova_id": TRIAL,
        "encerrada": True,
        "parcial": False,
        "itens": 3,
        "comparaveis": 3,
        "interrompida": False,
    }
    assert len(role_reads(seen, "depois")) == 3
    row = all_items(world)["i001"]
    assert row["distancia"] == {"valores": {"A": 1.0, "B": 1.5, "C": 2.0}, "motivo": None}
    seen.clear()
    assert world.ok(capsys, "close", TRIAL) == data and not seen


def test_close_needs_every_note_unless_partial_and_then_locks_notes(world, fake, capsys):
    world.populate(count=1)
    world.freeze(capsys)
    world.refused(capsys, "close", TRIAL, contains="open")
    world.ok(capsys, "open", TRIAL)
    rate_all(world, capsys, items={"i001", "i002"})
    world.refused(capsys, "close", TRIAL, contains="parcial")
    assert world.ok(capsys, "close", TRIAL, "--parcial")["parcial"] is True
    world.refused(capsys, *rating("i003", "V1"), contains="encerrada")
    world.refused(capsys, *rating("i001", "V1", seconds=1), "--corrigir", contains="encerrada")
    world.refused(capsys, "open", TRIAL, contains="encerrada")
    world.refused(capsys, "next", TRIAL, contains="encerrada")


def test_interrupted_close_resumes_and_incomparable_pair_keeps_the_reason(
    world, fake, capsys, monkeypatch
):
    import signal

    opened(world, capsys, count=1)
    rate_all(world, capsys)
    calls = []

    def distances(before_blob, before_fmt, after_blob, controls, **_):
        calls.append(sha(after_blob))
        if len(calls) == 1:
            signal.raise_signal(signal.SIGINT)
        if sha(after_blob) == world.afters["e102", "p001"]:
            raise PendingPair("geometria_nao_validada")
        return fake.distances(before_blob, before_fmt, after_blob, controls)

    monkeypatch.setattr(pairing, "control_distances", distances)
    code, payload, _ = world.cli(capsys, "close", TRIAL)
    assert code == 1 and payload["data"]["interrompida"] and not payload["data"]["encerrada"]
    world.refused(capsys, *rating("i001", "V1"), "--corrigir", contains="encerra")
    data = world.ok(capsys, "close", TRIAL)
    assert data["encerrada"] and (data["itens"], data["comparaveis"]) == (3, 2)
    assert len(calls) == 3
    bad = next(r for r in all_items(world).values() if r["eid"] == "e102")
    assert bad["distancia"] == {"valores": None, "motivo": "geometria_nao_validada"}


def test_a_revoked_proof_ensaio_does_not_block_closing_the_others(world, fake, capsys):
    opened(world, capsys, count=1)
    rate_all(world, capsys)
    world.store.revoke("e102", "2026-12-22")
    data = world.ok(capsys, "close", TRIAL)
    assert data["encerrada"] and data["itens"] == 2


# ---------------------------------------------------------------- decision (pure)


def note(verdict="aceito", seconds=30, graves=(), dims=None):
    dims = dims or (verdict,) * 3
    return {
        "luz": dims[0],
        "cor": dims[1],
        "detalhe": dims[2],
        "ativos": None if seconds is None else float(seconds),
        "espera": None,
        "graves": list(graves),
        "revisoes": 0,
    }


def fabricated(ensaios=3, per_ensaio=4, a=None, b=None, c=None, light="flash", rule_id="r1"):
    """C takes a third of the time of A and B; override per alternative."""
    items = []
    for number in range(1, ensaios + 1):
        for pair in range(1, per_ensaio + 1):
            items.append(
                {
                    "ensaio_id": f"e10{number}",
                    "pair_id": f"p{pair:03d}",
                    "luz": [light],
                    "regra": rule_id,
                    "retorno": None if rule_id else "sem_regra",
                    "notas": {
                        "A": note(**(a or {"seconds": 60})),
                        "B": note(**(b or {"seconds": 60})),
                        "C": note(**(c or {"seconds": 20})),
                    },
                }
            )
    return items


def decided(items, contexto="palco"):
    from photoqa import trial

    result = trial.decide(contexto, items, trial.criteria())
    return result["decisao"], result["motivos_de_veto"], result


def change(items, ensaio, pair, alternative, **fields):
    for item in items:
        if (item["ensaio_id"], item["pair_id"]) == (ensaio, pair):
            item["notas"][alternative] = note(**fields)
    return items


def test_a_clean_gain_on_three_ensaios_proposes_a_pilot():
    decision, vetos, result = decided(fabricated())
    assert (decision, vetos) == ("propor_piloto", [])
    gain = result["diferencas"]["C_menos_A"]
    assert gain["mediana_minutos_por_100"] == round((20 - 60) * 100 / 60, 4)
    assert gain["metodo"] == "amplitude_entre_ensaios" and gain["intervalo"][1] < 0
    assert result["cobertura"]["ensaios_com_regra"] == 3
    one = result["ensaios"][0]["por_alternativa"]["C"]
    assert one["minutos_por_100"] == round(20 * 100 / 60, 4) and one["espera_por_100"] is None
    assert one["aceitacao"] == 1.0 and one["refacoes"] == 0


@pytest.mark.parametrize("other,key", [("B", "a"), ("A", "b")])
def test_time_must_drop_against_each_of_a_and_b(other, key):
    decision, vetos, _ = decided(fabricated(**{key: {"seconds": 20}}))
    against = "A" if key == "a" else "B"
    assert decision == "manter_a" and vetos == [f"contra_{against}:tempo_sem_reducao"]


def test_one_more_redo_in_a_single_ensaio_vetoes():
    items = fabricated(
        a={"seconds": 60, "verdict": "ajuste_leve"},
        b={"seconds": 60, "verdict": "ajuste_leve"},
        c={"seconds": 20, "verdict": "ajuste_leve"},
    )
    change(items, "e102", "p002", "C", verdict="refazer", seconds=20)
    decision, vetos, _ = decided(items)
    assert decision == "manter_a"
    assert "contra_A:mais_refacoes" in vetos and "contra_B:mais_refacoes" in vetos
    assert not any("aceitacao" in v for v in vetos)


def test_less_acceptance_in_a_single_ensaio_vetoes():
    items = change(fabricated(), "e103", "p001", "C", verdict="ajuste_leve", seconds=20)
    decision, vetos, _ = decided(items)
    assert decision == "manter_a" and "contra_A:menos_aceitacao" in vetos
    assert not any("refacoes" in v for v in vetos)


def test_a_new_severe_failure_in_any_picture_vetoes_and_an_old_one_does_not():
    items = change(fabricated(), "e101", "p003", "C", seconds=20, graves=["artefato"])
    decision, vetos, _ = decided(items)
    assert decision == "manter_a"
    assert sorted(vetos) == ["contra_A:falha_grave_nova", "contra_B:falha_grave_nova"]
    change(items, "e101", "p003", "A", seconds=60, graves=["artefato"])
    change(items, "e101", "p003", "B", seconds=60, graves=["artefato", "cor_errada"])
    assert decided(items)[:2] == ("propor_piloto", [])


def test_a_worse_rare_scene_vetoes_even_with_a_better_average():
    items = fabricated(
        per_ensaio=8,
        a={"seconds": 60, "verdict": "refazer"},
        b={"seconds": 60, "verdict": "refazer"},
    )
    rare = next(i for i in items if i["pair_id"] == "p008" and i["ensaio_id"] == "e102")
    rare["luz"] = ["contraluz"]
    rare["notas"] = {
        "A": note("aceito", 60),
        "B": note("aceito", 60),
        "C": note("refazer", 20),
    }
    decision, vetos, result = decided(items)
    assert decision == "manter_a"
    assert sorted(vetos) == ["contra_A:grupo_de_luz_pior", "contra_B:grupo_de_luz_pior"]
    per = result["ensaios"][1]["por_alternativa"]
    assert per["C"]["aceitacao"] > per["A"]["aceitacao"]


@pytest.mark.parametrize(
    "items,veto",
    [
        (fabricated(ensaios=2), "menos_de_tres_ensaios_com_regra"),
        (fabricated(c={"seconds": None}), "sem_tempo"),
        (fabricated(rule_id=None, c={"seconds": 20}), "menos_de_tres_ensaios_com_regra"),
    ],
)
def test_coverage_vetoes(items, veto):
    decision, vetos, _ = decided(items)
    assert decision == "manter_a" and veto in vetos


def test_partial_evaluation_and_unknown_context_keep_a():
    items = fabricated()
    items[0]["notas"]["B"] = None
    decision, vetos, result = decided(items)
    assert decision == "manter_a" and vetos == ["avaliacao_incompleta"]
    assert result["cobertura"]["completos"] == 11 and result["cobertura"]["pares"] == 12
    assert decided(fabricated(), "desconhecido")[1] == ["contexto_desconhecido"]


def test_unstable_results_keep_a_with_five_or_more_ensaios():
    items = fabricated(ensaios=5)
    for ensaio in ("e104", "e105"):
        for pair in range(1, 5):
            change(items, ensaio, f"p{pair:03d}", "C", seconds=75)
    decision, vetos, result = decided(items)
    gain = result["diferencas"]["C_menos_A"]
    assert gain["mediana_minutos_por_100"] < 0 and gain["metodo"] == "reamostragem_de_ensaios"
    assert decision == "manter_a" and "contra_A:reducao_instavel" in vetos
    assert decided(fabricated(ensaios=5))[0] == "propor_piloto"
    assert decided(items)[2] == result  # deterministic


# ---------------------------------------------------------------- report


FAST = {"A": 60, "B": 60, "C": 20}


def closed(world, capsys, **options):
    opened(world, capsys, count=1)
    rate_all(world, capsys, seconds=FAST, **options)
    world.ok(capsys, "close", TRIAL)


def test_progress_before_closing_says_nothing_about_the_key(world, fake, capsys):
    world.populate()
    world.freeze(capsys)
    assert world.ok(capsys, "report", TRIAL) == {
        "prova_id": TRIAL,
        "estado": "congelada",
        "itens": 0,
        "avaliados": 0,
        "faltantes": 0,
        "revogados": 0,
    }
    world.ok(capsys, "open", TRIAL)
    for version in ("V1", "V2", "V3"):
        world.ok(capsys, *rating("i001", version))
    code, payload, raw = world.cli(capsys, "report", TRIAL)
    assert code == 0
    assert payload["data"] == {
        "prova_id": TRIAL,
        "estado": "aberta",
        "itens": 6,
        "avaliados": 1,
        "faltantes": 5,
        "revogados": 0,
    }
    for leak in LEAKS:
        assert leak not in raw, leak


def test_report_after_closing_reveals_the_key_and_the_decision(world, fake, capsys):
    closed(world, capsys, extra={"A": ["--espera", "12"]})
    first = world.cli(capsys, "report", TRIAL)
    assert first[0] == 0, first[1]
    assert world.cli(capsys, "report", TRIAL)[2] == first[2]
    data = first[1]["data"]
    assert data["estado"] == "encerrada" and data["compromisso_conferido"] is True
    assert data["motor_atual_difere"] is False and data["parcial"] is False
    assert "não ativa" in data["aviso"] and "não é aceite" in data["aviso"]
    assert len(data["chave"]) == 3
    row = data["chave"][0]
    assert sorted(row[v] for v in ("V1", "V2", "V3")) == ["A", "B", "C"]
    assert row["regra_c"] == "r1" and row["retorno_c"] is None
    (context,) = data["contextos"]
    assert context["contexto"] == "palco" and context["decisao"] == "propor_piloto"
    assert context["motivos_de_veto"] == [] and context["retorno_a"] == {}
    assert context["distancia_tecnica"]["C"] == {"mediana": 2.0, "comparaveis": 3}
    assert context["ensaios"][0]["por_alternativa"]["A"]["espera_por_100"] == 20.0
    assert [e["situacao"] for e in data["ensaios"]] == ["incluido"] * 3
    assert data["dados_faltantes"]["itens_sem_avaliacao"] == 0
    for secret in ("segredo", str(world.tmp_path), "captura", "2026-12"):
        assert secret not in first[2]


def test_report_lists_revoked_retired_pending_and_partial(world, fake, capsys):
    world.populate(proof=("e101", "e102", "e103", "e104"))
    fake.seeds[world.befores["e104", "p001"]] = fake.seeds.setdefault(
        world.befores[DEV, "p001"], 11
    )
    fake.broken.add(world.befores["e101", "p001"])
    proof = ["e101", "e102", "e103", "e104"]
    world.freeze(capsys, config(prova=proof), labels(proof))
    world.ok(capsys, "open", TRIAL)
    items = all_items(world, proof)
    # The order is drawn for each trial: the unrated item must be in an ensaio that stays.
    unrated = next(iid for iid, row in items.items() if row["eid"] == "e102")
    rate_all(world, capsys, seconds=FAST, items=set(items) - {unrated}, proof=proof)
    world.ok(capsys, "close", TRIAL, "--parcial")
    world.store.revoke("e103", "2026-12-22")
    data = world.ok(capsys, "report", TRIAL)
    status = {e["ensaio_id"]: e for e in data["ensaios"]}
    assert status["e103"] == {"ensaio_id": "e103", "situacao": "revogado"}
    assert status["e104"]["situacao"] == "retirado"
    assert status["e104"]["motivo"] == "quase_igual_desenvolvimento"
    assert status["e101"]["pendentes"] == {"erro_execucao": 1}
    missing = data["dados_faltantes"]
    assert missing["ensaios_revogados"] == 1 and missing["ensaios_retirados"] == 1
    assert data["parcial"] is True and data["contextos"][0]["decisao"] == "manter_a"
    assert "avaliacao_incompleta" in data["contextos"][0]["motivos_de_veto"]
    assert all(row["ensaio_id"] in ("e101", "e102") for row in data["chave"])


def test_a_closed_trial_of_another_engine_recommends_nothing(world, fake, capsys):
    closed(world, capsys)
    fake.motor = "b" * 64
    data = world.ok(capsys, "report", TRIAL)
    assert data["motor_atual_difere"] is True
    assert [c["decisao"] for c in data["contextos"]] == ["prova_de_outro_motor"]
    world.refused(capsys, "close", TRIAL, contains="Motor")


# ---------------------------------------------------------------- revocation


def journal_owners(world):
    files = world.store.files
    with files.connection() as conn:
        return {row[0]: row[2] for row in files.rows(conn)}


@pytest.mark.parametrize("stage", ["opened", "closed"])
def test_revoked_development_invalidates_every_operation_without_numbers(
    world, fake, capsys, stage
):
    opened(world, capsys, count=1)
    if stage == "closed":
        rate_all(world, capsys)
        world.ok(capsys, "close", TRIAL)
    world.store.revoke(DEV, "2026-12-22")
    for argv in (
        ["report", TRIAL],
        ["next", TRIAL],
        rating("i001", "V1"),
        ["close", TRIAL],
        ["open", TRIAL],
    ):
        code, payload, _ = world.cli(capsys, *argv)
        assert code == 2 and "data" not in payload, payload
        assert "desenvolvimento revogado" in payload["error"]
    world.refused(capsys, *world.freeze_args(), contains="bloqueada")


def test_revoked_proof_ensaio_leaves_no_version_or_note_on_disk(world, fake, capsys):
    opened(world, capsys, count=1)
    rate_all(world, capsys)
    versions = set(next(r for r in all_items(world).values() if r["eid"] == "e102")["versoes"])
    assert versions <= {sha(data) for data in world.objects().values()}
    world.store.revoke("e102", "2026-12-22")
    assert "e102" not in journal_owners(world).values()
    assert set(world.objects()) == set(journal_owners(world)) | set()
    assert not versions & {sha(data) for data in world.objects().values()}
    progress = world.ok(capsys, "report", TRIAL)
    assert (progress["itens"], progress["avaliados"], progress["revogados"]) == (2, 2, 1)
    assert world.ok(capsys, "next", TRIAL) == {"prova_id": TRIAL, "fim": True, "total": 2}


def test_revoked_without_discard_is_still_ignored(world, fake, capsys):
    world.add(DEV, 1)
    world.add("e101", 1)
    world.add(
        "e102", 1, permissions=["receber", "manter", "inspecionar", "medir", "copiar_trabalho"]
    )
    world.freeze(capsys, config(prova=["e101", "e102"]), labels(["e101", "e102"]))
    world.ok(capsys, "open", TRIAL)
    world.store.revoke("e102", "2026-12-22")
    assert world.ok(capsys, "report", TRIAL)["itens"] == 1
    assert world.ok(capsys, "next", TRIAL)["total"] == 1


def test_revocation_during_open_stops_and_keeps_nothing_of_that_ensaio(world, fake, capsys):
    world.populate(count=1)
    world.freeze(capsys)

    def revoke():
        fake.hook = None
        world.store.revoke("e102", "2026-12-22")

    fake.hook = revoke
    code, _, _ = world.cli(capsys, "open", TRIAL)
    owners = journal_owners(world)
    assert "e102" not in owners.values()
    assert code in (0, 2)
    assert world.ok(capsys, "open", TRIAL)["completa"]
    assert world.ok(capsys, "next", TRIAL)["total"] == 2


def test_with_every_proof_ensaio_revoked_the_report_says_so(world, fake, capsys):
    opened(world, capsys, count=1)
    for eid in PROOF:
        world.store.revoke(eid, "2026-12-22")
    progress = world.ok(capsys, "report", TRIAL)
    assert progress["estado"] == "sem_ensaios_de_prova" and progress["revogados"] == 3
    world.refused(capsys, "close", TRIAL, contains="revogados")


# ---------------------------------------------------------------- command line


def test_output_is_private_and_the_cli_is_strict(world, fake, capsys):
    world.populate(count=1)
    outputs = []

    def run(*argv):
        outputs.append(world.cli(capsys, *argv)[2])

    run(*world.freeze_args())
    run("open", TRIAL)
    run("next", TRIAL)
    run(*rating("i001", "V1"))
    run("report", TRIAL)
    rate_all(world, capsys, items={"i002", "i003"})
    for version in ("V2", "V3"):
        run(*rating("i001", version))
    run("close", TRIAL)
    run("report", TRIAL)
    text = "".join(outputs)
    for secret in ("segredo", str(world.tmp_path), "rotulos", "2026-12", "D750", "captura"):
        assert secret not in text, secret
    for argv in (
        ["open"],
        ["open", TRIAL, "--parcial"],
        ["rate", TRIAL, "--item", "i001"],
        ["next", TRIAL, "--max-items", "1"],
        ["close", TRIAL, "--parc"],
    ):
        world.refused(capsys, *argv, syntax=True)


def textured(seed, gain=1.0):
    """Blocky linear scene with fine grain; `gain` is a known exposure change."""
    rng = np.random.default_rng(seed)
    coarse = rng.uniform(0.03, 0.35, (12, 16, 1)).repeat(24, 0).repeat(24, 1)
    linear = np.clip(coarse * (1 + rng.normal(0, 0.08, (288, 384, 1))), 0, 1)
    linear = np.clip(linear.repeat(3, 2) * np.array([1.0, 0.9, 0.8]) * gain, 0, 1)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * linear ** (1 / 2.4) - 0.055)
    out = io.BytesIO()
    Image.fromarray(np.rint(srgb * 255).astype(np.uint8)).save(
        out, "JPEG", quality=95, subsampling=0, icc_profile=icc_bytes()
    )
    return out.getvalue()


def test_control_distances_measure_each_recipe_against_the_final():
    before, after = textured(1), textured(1, 2**0.5)
    neutral = engine.neutral_controls()
    found = pairing.control_distances(
        before, "JPEG", after, {"A": neutral, "B": {**neutral, "exposure_ev": 0.5}}
    )
    assert found["B"] < found["A"]
    with pytest.raises(PendingPair):
        pairing.control_distances(before, "JPEG", textured(2), {"A": neutral})


def test_control_distances_ignore_manual_detail(monkeypatch):
    before, after = textured(1), textured(1, 2**0.5)
    neutral = engine.neutral_controls()
    detail = {"luma": {"amount": 1.0}, "sharpen": {"amount": 1.0}}
    applied, real = [], engine.apply
    monkeypatch.setattr(engine, "apply", lambda x, c: applied.append(c) or real(x, c))
    found = pairing.control_distances(
        before, "JPEG", after, {"A": neutral, "B": {**neutral, "detail": detail}}
    )
    assert found["A"] == found["B"]
    assert applied and all("detail" not in recipe for recipe in applied)


def detailed(name, **families):
    """A version 2 recipe: the same light, only the detail changes."""
    spec = {f"detail_{k}": {"op": "definir", "valor": {"amount": v}} for k, v in families.items()}
    model = {"nome": name, "controles": spec}
    return {"esquema": "fotolote-modelo", "versao": 2, "modelo": model}


def test_recipes_with_manual_detail_go_through_the_whole_trial(world, capsys, monkeypatch):
    monkeypatch.setenv("FOTOLOTE_HOME", str(world.tmp_path / "home"))
    for seed, eid in enumerate((DEV, "e101"), 1):
        args = real_intake(world, eid, seed)
        world.store.intake(json.loads(Path(args[1]).read_text(encoding="utf-8")), args[3])
    changes = {
        "b": {"modelo": detailed("Global", luma=1.0), "intensidade": 1.0},
        "c": [rule(modelo=detailed("Palco", sharpen=1.0))],
    }
    marks = labels(("e101",))
    world.freeze(capsys, config(prova=["e101"], lado_maximo=384, **changes), marks)
    world.ok(capsys, "open", TRIAL)
    controls = world.state("e101")["analise"]["p001"]["controles"]
    assert "detail" not in controls["A"]
    assert set(controls["B"]["detail"]) == {"v", "luma"}
    assert set(controls["C"]["detail"]) == {"v", "sharpen"}
    row = all_items(world, ("e101",))["i001"]
    assert sorted(row["grupos"]) == ["A", "B", "C"] and len(set(row["versoes"])) == 3
    rate_all(world, capsys)
    assert world.ok(capsys, "close", TRIAL)["comparaveis"] == 1
    values = all_items(world, ("e101",))["i001"]["distancia"]["valores"]
    assert values["A"] == values["B"] == values["C"]  # a thumbnail cannot judge detail


def real_intake(world, eid, seed):
    """Source folder and manifest of one ensaio with real pictures."""
    source = world.tmp_path / f"segredo_joao_{eid}"
    source.mkdir()
    files = []
    for role, gain in (("antes", 1.0), ("depois", 2.0**0.5)):
        blob = textured(seed, gain)
        name = f"segredo_joao_{role}.jpg"
        (source / name).write_bytes(blob)
        files.append(
            {
                "ensaio_id": eid,
                "pair_id": "p001",
                "role": role,
                "path": name,
                "size": len(blob),
                "sha256": sha(blob),
                "format": "JPEG",
                "width": 384,
                "height": 288,
                "icc": sha(icc_bytes()),
            }
        )
    proof = not eid.startswith("e0")
    grant = {
        "ensaio_id": eid,
        "particao": "reserva_cega" if proof else "desenvolvimento",
        "permissions": [*BASE_PERMISSIONS, "copiar_trabalho" if proof else "calibrar"],
        "granted_at": "2026-12-21",
        "external_copy_limit_ack": True,
    }
    manifest = {
        "version": 1,
        "correspondencias_confirmadas": True,
        "ensaios": [grant],
        "arquivos": files,
    }
    return ["--manifest", world.write(f"manifesto_{eid}.json", manifest), "--source", str(source)]


KILL_AT_SECOND_RENDER = """
import os, sys
from photoqa import engine
from photoqa.__main__ import main
real, calls = engine.render, []
def render(*args, **kwargs):
    calls.append(1)
    if len(calls) == 5:
        os._exit(9)
    return real(*args, **kwargs)
engine.render = render
sys.exit(main(sys.argv[1:]))
"""


def test_end_to_end_by_subprocess_with_a_killed_open(world, capsys, monkeypatch):
    monkeypatch.setenv("FOTOLOTE_HOME", str(world.tmp_path / "home"))
    root = str(Path(__file__).resolve().parents[1])
    transcript = []

    def process(*argv, expect=0, script=None):
        head = [sys.executable, "-c", script] if script else [sys.executable, "-m", "photoqa"]
        done = subprocess.run(
            [*head, *argv, *world.common],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            encoding=locale.getpreferredencoding(False),  # what the child writes with
            timeout=120,
        )
        assert done.returncode == expect, (done.stdout, done.stderr)
        transcript.append(done.stdout)
        return json.loads(done.stdout)["data"] if done.stdout else None

    proof = ["e101", "e102", "e103"]
    for seed, eid in enumerate([DEV, *proof], 1):
        process("references", "intake", *real_intake(world, eid, seed))
    process("style", "measure", "--ensaio", DEV)
    assert process("style", "report")["celulas"]
    rules = [rule(modelo=recipe(1.0, "Palco"))]  # differs from B: three versions
    path = world.write("config.json", config(c=rules, lado_maximo=384))
    marks = world.write("rotulos.json", labels())
    process("trial", "freeze", TRIAL, "--config", path, "--labels", marks)
    process("trial", "open", TRIAL, script=KILL_AT_SECOND_RENDER, expect=9)
    lock = world.store.root / f"trial-{TRIAL}.lock"
    assert lock.exists()
    lock.unlink()  # the operator checks the interruption and removes the lock
    done = process("trial", "open", TRIAL)
    assert done["completa"] and (done["gerados"], done["gerados_agora"]) == (3, 2)
    items = all_items(world)
    assert process("trial", "next", TRIAL)["item"] == "i001"
    for item in sorted(items):
        for index, letters in enumerate(items[item]["grupos"]):
            version = f"V{index + 1}"
            seconds = 20 if letters == "C" else 60
            argv = rating(item, version, seconds=seconds)
            if (item, version) == ("i001", "V1"):
                process("trial", *argv)
            else:
                world.ok(capsys, *argv)
    assert process("trial", "next", TRIAL)["fim"]
    assert process("trial", "close", TRIAL)["comparaveis"] == 3
    before = world.objects()
    data = process("trial", "report", TRIAL)
    assert world.objects() == before
    (context,) = data["contextos"]
    assert context["decisao"] == "propor_piloto", context["motivos_de_veto"]
    assert context["distancia_tecnica"]["C"]["comparaveis"] == 3
    text = "".join(transcript)
    assert "segredo" not in text and str(world.tmp_path) not in text
    assert not (world.tmp_path / "home").exists()


# ---------------------------------------------------------------- repair: identical versions


def fallback_opened(world, capsys, count=6, **changes):
    """One proof ensaio where no rule applies, so C is the same recipe as A."""
    world.populate(count=count, proof=("e101",))
    cfg = config(prova=["e101"], c=[rule(quando={"trabalho": "festa"})], **changes)
    world.freeze(capsys, cfg, labels(("e101",)))
    world.ok(capsys, "open", TRIAL)


def versions_on_disk(world, item, row):
    files = world.store.files
    names = [
        files.managed_file_name(f"trial:{TRIAL}:{row['eid']}:{item}:v{n}", row["eid"])
        for n in range(1, len(row["versoes"]) + 1)
    ]
    objects = world.objects()
    return [sha(objects[name]) for name in names]


@pytest.mark.parametrize(
    "changes,groups",
    [
        ({}, ["AC", "B"]),
        ({"b": {"modelo": recipe(0.5), "intensidade": 0.0}}, ["ABC"]),
    ],
)
def test_alternatives_with_the_same_recipe_are_shown_once(world, fake, capsys, changes, groups):
    fallback_opened(world, capsys, **changes)
    items = all_items(world, ("e101",))
    for iid, row in items.items():
        assert sorted(row["grupos"]) == groups
        assert len(row["versoes"]) == len(set(row["versoes"])) == len(groups)
        assert versions_on_disk(world, iid, row) == row["versoes"]
    assert len(fake.renders) == 6 * len(groups)
    if len(groups) == 2:  # one block of six: each side half of the time
        assert [row["grupos"][0] for row in items.values()].count("AC") == 3
    data = world.ok(capsys, "next", TRIAL)
    assert sorted(data["versoes"]) == ["V1", "V2"][: len(groups)]
    world.refused(capsys, *rating("i001", f"V{len(groups) + 1}"), contains="Versão")
    for version in data["versoes"]:
        last = world.ok(capsys, *rating("i001", version))
    assert last["avaliados"] == 1
    assert world.ok(capsys, "next", TRIAL)["item"] == "i002"


def test_b_equal_to_c_is_one_version_and_b_equal_to_a_too(world, fake, capsys):
    world.populate(count=1, proof=("e101",))
    same = {"modelo": recipe(1.0, "Palco"), "intensidade": 1.0}
    world.freeze(capsys, config(prova=["e101"], b=same), labels(("e101",)))
    world.ok(capsys, "open", TRIAL)
    assert sorted(all_items(world, ("e101",))["i001"]["grupos"]) == ["A", "BC"]


def test_different_recipes_with_the_same_bytes_are_one_version(world, fake, capsys, monkeypatch):
    monkeypatch.setattr(engine, "render", lambda blob, fmt, controls, max_side=0: blob)
    opened(world, capsys, count=1, proof=("e101",))
    row = all_items(world, ("e101",))["i001"]
    assert row["grupos"] == ["ABC"] and len(row["versoes"]) == 1


def test_one_note_counts_for_every_alternative_of_the_version(world, fake, capsys):
    fallback_opened(world, capsys, count=2)
    rate_all(world, capsys, seconds={"A": 40, "B": 80, "C": 1})
    world.ok(capsys, "close", TRIAL)
    data = world.ok(capsys, "report", TRIAL)
    assert {(row["V1"], row["V2"]) for row in data["chave"]} <= {("AC", "B"), ("B", "AC")}
    assert all("V3" not in row for row in data["chave"])
    ensaio = data["contextos"][0]["ensaios"][0]
    assert ensaio["diferencas"]["C_menos_A"]["minutos_por_100"] == 0
    assert ensaio["por_alternativa"]["C"] == ensaio["por_alternativa"]["A"]


@pytest.mark.parametrize(
    "change",
    [
        lambda row: row.update(grupos=["A", "B", "C"]),
        lambda row: row.update(grupos=row["grupos"][::-1]),
        lambda row: row.update(grupos=["AC"]),
        lambda row: row.update(versoes=row["versoes"] + ["0" * 64]),
        lambda row: row["notas"].update(V3=note()),
        lambda row: row.update(grupos=None),
    ],
)
def test_tampered_groups_are_refused(world, fake, capsys, change):
    fallback_opened(world, capsys, count=1)
    world.tamper("e101", lambda s: change(s["itens"]["i001"]))
    world.refused(capsys, "next", TRIAL, contains="inválido")


def test_identical_versions_with_the_real_engine(world, capsys, monkeypatch):
    monkeypatch.setenv("FOTOLOTE_HOME", str(world.tmp_path / "home"))
    for seed, eid in enumerate((DEV, "e101"), 1):
        args = real_intake(world, eid, seed)
        world.store.intake(json.loads(Path(args[1]).read_text(encoding="utf-8")), args[3])
    world.freeze(capsys, config(prova=["e101"], lado_maximo=384), {})
    world.ok(capsys, "open", TRIAL)
    row = all_items(world, ("e101",))["i001"]
    assert sorted(row["grupos"]) == ["AC", "B"]
    shas = versions_on_disk(world, "i001", row)
    assert len(set(shas)) == len(shas) == 2


# ---------------------------------------------------------------- repair: decision


class Stored:
    """The parts of a loaded trial that the report collects from."""

    def __init__(self, ensaios=3, pairs=10):
        self.proof = [f"e10{n}" for n in range(1, ensaios + 1)]
        self.revoked = set()
        self.states = {}
        number = 0
        for eid in self.proof:
            rows, items, marks = {}, {}, {}
            for index in range(pairs):
                pid, applied = f"p{index + 1:03d}", index == 0
                number += 1
                rows[pid] = {
                    "motivo": None,
                    "regra": "r1" if applied else None,
                    "retorno": None if applied else "sem_regra",
                }
                groups = ["A", "B", "C"] if applied else ["AC", "B"]
                items[f"i{number:03d}"] = {
                    "pid": pid,
                    "ordem": "ABC",
                    "grupos": groups,
                    "falha": None,
                    "versoes": ["0" * 64] * len(groups),
                    "distancia": None,
                    "notas": {
                        f"V{n}": note(seconds=90 if "B" in letters else 60)
                        for n, letters in enumerate(groups, 1)
                    },
                }
                marks[pid] = {"trabalho": "palco", "luz": ["flash"], "incertos": []}
            self.states[eid] = {"retirado": None, "analise": rows, "itens": items, "rotulos": marks}


def test_a_rule_that_covers_one_picture_in_ten_and_gains_nothing_is_not_proposed():
    from photoqa import trial

    _, contexts, _, _, _ = trial._collect(Stored())
    result = trial.decide("palco", contexts["palco"], trial.criteria())
    assert result["decisao"] == "manter_a"
    assert result["motivos_de_veto"] == ["contra_A:tempo_sem_reducao"]
    assert result["diferencas"]["C_menos_A"]["mediana_minutos_por_100"] == 0


def test_an_ensaio_without_the_rule_does_not_count_in_the_gain():
    items = fabricated()
    for number in range(4, 8):
        for pair in fabricated(ensaios=1, rule_id=None, c={"seconds": 60}):
            items.append({**pair, "ensaio_id": f"e10{number}"})
    decision, vetos, result = decided(items)
    assert (decision, vetos) == ("propor_piloto", [])
    assert result["diferencas"]["C_menos_A"]["n_ensaios"] == 3


def test_an_interval_that_touches_zero_is_not_a_reduction():
    items = fabricated()
    for pair in range(1, 5):
        change(items, "e103", f"p{pair:03d}", "C", seconds=60)
    decision, vetos, result = decided(items)
    assert result["diferencas"]["C_menos_A"]["intervalo"][1] == 0
    assert decision == "manter_a" and "contra_A:reducao_instavel" in vetos


def test_a_pair_that_failed_has_its_own_veto():
    items = fabricated()
    items.append(
        {
            **items[0],
            "pair_id": "p009",
            "pendente": True,
            "regra": None,
            "notas": dict.fromkeys("ABC"),
        }
    )
    assert decided(items)[1] == ["par_pendente"]


def test_frozen_resampling_that_differs_from_the_code_is_refused():
    from photoqa import trial
    from photoqa.core import QAError

    for name in ("rodadas", "semente", "reamostragem_a_partir_de"):
        with pytest.raises(QAError):
            trial.decide("palco", fabricated(ensaios=5), {**trial.criteria(), name: 7})


# ---------------------------------------------------------------- repair: closed trial


def test_a_participant_revoked_after_closing_vetoes_every_context(world, fake, capsys):
    proof = ("e101", "e102", "e103", "e104")
    opened(world, capsys, count=1, proof=proof)
    rate_all(world, capsys, seconds=FAST, proof=proof)
    world.ok(capsys, "close", TRIAL)
    assert world.state("e101")["encerramento"]["participantes"] == list(proof)
    assert world.ok(capsys, "report", TRIAL)["contextos"][0]["decisao"] == "propor_piloto"
    world.store.revoke("e104", "2026-12-22")
    context = world.ok(capsys, "report", TRIAL)["contextos"][0]
    assert context["decisao"] == "manter_a"
    assert context["motivos_de_veto"] == ["ensaio_revogado_apos_encerramento"]


def test_revoked_before_closing_only_leaves_the_count(world, fake, capsys):
    proof = ("e101", "e102", "e103", "e104")
    opened(world, capsys, count=1, proof=proof)
    rate_all(world, capsys, seconds=FAST, proof=proof)
    world.store.revoke("e104", "2026-12-22")
    world.ok(capsys, "close", TRIAL)
    context = world.ok(capsys, "report", TRIAL)["contextos"][0]
    assert context["decisao"] == "propor_piloto", context["motivos_de_veto"]


def test_report_states_the_limits_of_the_automatic_edit(world, fake, capsys):
    from photoqa import style

    closed(world, capsys)
    assert world.ok(capsys, "report", TRIAL)["limites"] == list(style.AUTOMATIC_LIMITS)


def test_another_tool_version_refuses_and_recommends_nothing(world, fake, capsys, monkeypatch):
    from photoqa import trial

    found = trial.tool_signature()
    assert sorted(found["fontes_sha256"]) == ["adapter", "engine", "pairing", "style", "trial"]
    opened(world, capsys, count=1)
    assert world.state("e101")["config"]["ferramenta"] == found
    other = {**found, "assinatura": "c" * 64}
    monkeypatch.setattr(trial, "tool_signature", lambda: other)
    for argv in (["next", TRIAL], rating("i001", "V1"), ["close", TRIAL], ["open", TRIAL]):
        world.refused(capsys, *argv, contains="Ferramenta")
    monkeypatch.setattr(trial, "tool_signature", lambda: found)
    rate_all(world, capsys, seconds=FAST)
    world.ok(capsys, "close", TRIAL)
    monkeypatch.setattr(trial, "tool_signature", lambda: other)
    data = world.ok(capsys, "report", TRIAL)
    assert data["ferramenta_atual_difere"] is True and data["motor_atual_difere"] is False
    assert [c["decisao"] for c in data["contextos"]] == ["prova_de_outra_ferramenta"]


def test_the_report_uses_the_frozen_criteria(world, fake, capsys, monkeypatch):
    from photoqa import trial

    closed(world, capsys)
    monkeypatch.setattr(trial, "MIN_ENSAIOS", 99)
    assert world.ok(capsys, "report", TRIAL)["contextos"][0]["decisao"] == "propor_piloto"


def test_near_duplicates_use_the_frozen_distance(world, fake, capsys, monkeypatch):
    from photoqa import trial

    world.populate(count=1, proof=("e101",))
    fake.seeds[world.befores[DEV, "p001"]] = fake.seeds[world.befores["e101", "p001"]] = 5
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    monkeypatch.setattr(trial, "LEAK_DHASH_BITS", -1)
    assert world.ok(capsys, "open", TRIAL)["itens"] == 0


def test_revocation_while_reporting_lets_nothing_out(world, fake, capsys, monkeypatch):
    from photoqa import trial

    closed(world, capsys)
    real = trial.decide

    def decide(*args):
        world.store.revoke("e102", "2026-12-22")
        return real(*args)

    monkeypatch.setattr(trial, "decide", decide)
    code, payload, _ = world.cli(capsys, "report", TRIAL)
    assert code == 2 and "data" not in payload


def test_every_version_is_rendered_at_the_frozen_size(world, fake, capsys, monkeypatch):
    sizes = []

    def render(blob, fmt, controls, max_side=8192):
        sizes.append(max_side)
        return fake.render(blob, fmt, controls)

    monkeypatch.setattr(engine, "render", render)
    opened(world, capsys, count=1, proof=("e101",))
    assert sizes == [256, 256, 256]


# ---------------------------------------------------------------- repair: storage and reads


@pytest.mark.parametrize("particao", ["reserva_cega", "desenvolvimento", "calibracao"])
def test_proof_content_elsewhere_in_the_storage_is_refused(world, fake, capsys, particao):
    world.populate(count=1, proof=("e101",))
    cfg = config(prova=["e101"])
    world.freeze(capsys, cfg, labels(("e101",)))
    final = world.blobs["e101", "p001", "depois"]
    world.add("e900", 1, particao=particao, before=[final])
    error = world.refused(capsys, "open", TRIAL, contains="outro ensaio do armazenamento")
    assert "e900" not in error and "e101" not in error
    world.refused(
        capsys,
        *world.freeze_args(cfg, labels(("e101",)), "t002"),
        contains="outro ensaio do armazenamento",
    )
    assert world.state("e101")["aberta"] is False


def test_manifests_of_every_participant_are_frozen_and_checked(world, fake, capsys):
    world.populate(count=1, proof=("e101",))
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    assert sorted(world.state(DEV)["config"]["manifestos"]) == [DEV, "e101"]
    world.add(DEV, 1, start=7)
    world.refused(capsys, "open", TRIAL, contains="mudaram")


def test_labels_stay_only_in_their_own_ensaio(world, fake, capsys):
    proof = ["e101", "e102"]
    world.populate(count=1, proof=tuple(proof))
    marks = labels(proof)
    marks["ensaios"]["e102"]["trabalho"] = "gestante"
    world.freeze(capsys, config(prova=proof), marks)
    assert world.state("e102")["rotulos"]["p001"]["trabalho"] == "gestante"
    world.store.revoke("e102", "2026-12-22")
    for eid in (DEV, "e101"):
        assert "gestante" not in json.dumps(world.state(eid))
    world.ok(capsys, "open", TRIAL)
    world.tamper("e101", lambda s: s["rotulos"]["p001"].update(trabalho="festa"))
    world.refused(capsys, "next", TRIAL, contains="inválido")


def test_an_unreadable_development_original_refuses_the_opening(world, fake, capsys):
    world.populate(count=1, proof=("e101",))
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    target = world.befores[DEV, "p001"]
    path = next(n for n, data in world.objects().items() if sha(data) == target)
    (world.store.root / "objects" / path).write_bytes(b"outra")
    world.refused(capsys, "open", TRIAL)
    assert world.state("e101")["aberta"] is False and not fake.renders


def test_a_development_original_that_only_fails_to_decode_is_ignored(world, fake, capsys):
    world.populate(count=1, proof=("e101",))
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    real = fake.thumbnail

    def thumbnail(blob, fmt, size=256):
        if sha(blob) == world.befores[DEV, "p001"]:
            raise PendingPair("perfil_indeterminado")
        return real(blob, fmt, size)

    engine.base_thumbnail = thumbnail  # restored by the engine fixture's monkeypatch
    assert world.ok(capsys, "open", TRIAL)["itens"] == 1


def test_a_revoked_original_is_not_read_between_two_pairs(world, fake, capsys, monkeypatch):
    world.add(DEV, 1)
    world.add(
        "e101", 2, permissions=["receber", "manter", "inspecionar", "medir", "copiar_trabalho"]
    )
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    seen = spy_reads(monkeypatch, world)
    files = type(world.store.files)
    real = files.save_managed_snapshot

    def save(self, prefix, eid, content):
        out = real(self, prefix, eid, content)
        if json.loads(content)["analise"] and not self.is_revoked("e101"):
            seen.append("revogado")
            world.store.revoke("e101", "2026-12-22")
        return out

    monkeypatch.setattr(files, "save_managed_snapshot", save)
    world.cli(capsys, "open", TRIAL)
    assert not role_reads(seen[seen.index("revogado") + 1 :], "antes")


def test_rate_authorizes_the_item_ensaio_right_before_saving(world, fake, capsys, monkeypatch):
    from photoqa import trial

    opened(world, capsys, count=1)
    events = []
    authorize = trial._authorize
    files = type(world.store.files)
    save = files.save_managed_snapshot
    monkeypatch.setattr(
        trial, "_authorize", lambda s, eid, role: events.append(eid) or authorize(s, eid, role)
    )
    monkeypatch.setattr(
        files,
        "save_managed_snapshot",
        lambda self, p, eid, c: events.append(("save", eid)) or save(self, p, eid, c),
    )
    eid = all_items(world)["i001"]["eid"]
    world.ok(capsys, *rating("i001", "V1"))
    assert events[-2:] == [eid, ("save", eid)]


def test_one_valid_rule_and_one_that_cannot_be_judged_return_to_a(world, fake, capsys):
    other = rule(id="r2", quando={"ambiente": "externa"})
    marks = labels(("e101",))
    del marks["ensaios"]["e101"]["ambiente"]
    found = fallback_world(world, capsys, fake, {"trabalho": "palco"}, marks, extra_rules=[other])
    assert found == (None, "sem_rotulo", 0.0)


def test_a_rule_already_false_by_a_known_condition_is_not_uncertain(world, fake, capsys):
    other = rule(id="r2", quando={"ambiente": "externa", "trabalho": "festa"})
    marks = labels(("e101",))
    del marks["ensaios"]["e101"]["ambiente"]
    found = fallback_world(world, capsys, fake, {"trabalho": "palco"}, marks, extra_rules=[other])
    assert found == ("r1", None, 1.0)


def test_the_opening_lock_has_its_own_message(world, fake, capsys):
    world.populate(count=1, proof=("e101",))
    world.freeze(capsys, config(prova=["e101"]), labels(("e101",)))
    (world.store.root / "trial-abertura.lock").write_bytes(b"")
    world.refused(capsys, "open", TRIAL, contains="abertura")


def test_the_method_version_changed():
    from photoqa import trial

    assert trial.TRIAL_METHOD == "photoqa-trial-v2"


# F41-END
