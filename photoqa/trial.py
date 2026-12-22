"""F41 blind trial of recipes: freeze, open, rate, close and report.

The frozen configuration is copied into the private state of every participating ensaio, so
revoking one ensaio removes what belongs to it. Nothing printed before the trial is closed says
which version is A, B or C. This tool activates nothing and trains nothing.
"""

# F41-BEGIN
import functools
import hashlib
import inspect
import json
import math
import os
import re
import secrets
import statistics
from contextlib import contextmanager
from itertools import permutations
from pathlib import Path
from random import Random

from photoqa import engine, pairing, style
from photoqa.adapter import PendingPair
from photoqa.batch import _build_manifest_pairs, _select_before, resolve_store
from photoqa.core import QAError, positive_integer
from photoqa.reference_intake import neutral

STATE_VERSION = 1
CONFIG_VERSION = 1
TRIAL_METHOD = "photoqa-trial-v2"
TRIAL_RE = re.compile(r"t[0-9]{3,12}")
RULE_RE = re.compile(r"[a-z0-9_-]{1,32}")
MAX_RULES = 50
MAX_ENSAIOS = 100
MAX_SIDE = engine.MAX_SIDE
MAX_CONFIG_BYTES = 256 * 1024
DEV_PURPOSES = ("inspecionar", "medir", "calibrar")
PROOF_PURPOSES = ("inspecionar", "medir", "copiar_trabalho")
CONFIG_KEYS = ("version", "desenvolvimento", "prova", "b", "c")
LABEL_CONDITIONS = ("trabalho", "ambiente", "luz")
FAMILY_VALUES = ("D7000", "D750", "outra")
RANGE_CONDITIONS = ("escuro", "contraluz", "assunto")

# Decision criteria, frozen with the configuration.
MIN_ENSAIOS = 3
RESAMPLE_FROM = style.BOOTSTRAP_ENSAIOS
ROUNDS = style.BOOTSTRAP_ROUNDS
SEED = style.BOOTSTRAP_SEED
SEVERE = (
    "pele_estourada",
    "branco_sem_detalhe",
    "cor_errada",
    "sombra_perdida",
    "artefato",
)
LEAK_DHASH_BITS = 10
NOTICE = (
    "Este relatório não ativa perfil, não treina modelo e não é aceite; a distância técnica "
    "não decide nada."
)

ALTERNATIVES = ("A", "B", "C")
VERSIONS = ("V1", "V2", "V3")
ORDERS = tuple("".join(order) for order in permutations(ALTERNATIVES))
RETURN_REASONS = ("sem_rotulo", "sem_medida", "sem_regra", "regras_conflitantes")
RETIRE_REASONS = ("quase_igual_desenvolvimento", "quase_igual_outra_prova")
DIMENSIONS = ("luz", "cor", "detalhe")
VERDICTS = ("aceito", "ajuste_leve", "refazer")
MAX_SECONDS = 86_400


def criteria():
    return {
        "min_ensaios": MIN_ENSAIOS,
        "reamostragem_a_partir_de": RESAMPLE_FROM,
        "rodadas": ROUNDS,
        "semente": SEED,
        "falhas_graves": list(SEVERE),
        "quase_igual_bits": LEAK_DHASH_BITS,
        "contra": ["A", "B"],
    }


TOOL_SOURCES = ("adapter", "engine", "pairing", "trial")
STYLE_FUNCTIONS = ("_uncertainty", "_draws", "_round", "_labels_for", "load_labels")


@functools.lru_cache(maxsize=1)
def _tool_json():
    folder = Path(__file__).parent
    sources = {
        name: engine.source_hash((folder / f"{name}.py").read_bytes()) for name in TOOL_SOURCES
    }
    text = "".join(inspect.getsource(getattr(style, name)) for name in STYLE_FUNCTIONS)
    text += repr((style.FLAT_DHASH_BITS, style.BOOTSTRAP_ENSAIOS, style.BOOTSTRAP_ROUNDS))
    text += repr(style.BOOTSTRAP_SEED)
    sources["style"] = engine.source_hash(text.encode("utf-8"))
    record = {"fontes_sha256": sources}
    record["assinatura"] = _digest(sources)
    return json.dumps(record, sort_keys=True)


def tool_signature():
    """The code of this tool that decides a result, frozen next to the engine's signature."""
    return json.loads(_tool_json())


def _canonical(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def trial_id_of(value):
    if not isinstance(value, str) or not TRIAL_RE.fullmatch(value):
        raise QAError("Identificador neutro de prova inválido.")
    return value


def _repository(repository):
    if repository is not None:
        return repository
    return os.environ.get("PHOTOQA_REPOSITORY") or str(Path.cwd())


# ---------------------------------------------------------------- configuration


def _read_config(path):
    try:
        source = Path(path)
        if source.is_symlink() or not source.is_file():
            raise ValueError
        with source.open("rb") as stream:
            raw = stream.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError
        return json.loads(
            raw.decode("utf-8-sig"),
            object_pairs_hook=style._no_duplicates,
            parse_constant=style._reject_constant,
        )
    except (OSError, ValueError, RecursionError):
        raise QAError("Arquivo de configuração da prova inválido.") from None


def _ensaio_list(value):
    if not isinstance(value, list) or not value or len(value) > MAX_ENSAIOS:
        raise ValueError
    names = [neutral(item) for item in value]
    if len(set(names)) != len(names):
        raise ValueError
    return sorted(names)


def _recipe(value):
    """A model document the engine accepts, with its intensity; refused here, not at open."""
    document, intensity = value["modelo"], value["intensidade"]
    model = engine.validate_recipe(document)
    engine.resolve_recipe(engine.neutral_controls(), model, intensity, 800)
    return {"modelo": document, "intensidade": intensity}


def _condition(name, value):
    if name == "trabalho":
        return value in style.TRABALHOS and value != "desconhecido"
    if name == "ambiente":
        return value in style.AMBIENTES and value != "desconhecido"
    if name == "luz":
        values = value if isinstance(value, list) else [value]
        return bool(values) and all(item in style.LUZES for item in values)
    if name == "familia_camera":
        return value in FAMILY_VALUES
    if name in ("iso_min", "iso_max"):
        return type(value) is int and value > 0
    if name.endswith(("_min", "_max")) and name[:-4] in RANGE_CONDITIONS:
        return type(value) in (int, float) and 0 <= value <= 1
    return False


def _rule(value):
    style._keys(value, "id", "quando", "modelo", "intensidade")
    when = value["quando"]
    if not isinstance(value["id"], str) or not RULE_RE.fullmatch(value["id"]):
        raise ValueError
    if not isinstance(when, dict) or not when:
        raise ValueError
    if not all(_condition(name, item) for name, item in when.items()):
        raise ValueError
    for name in ("iso", *RANGE_CONDITIONS):
        low, high = when.get(f"{name}_min"), when.get(f"{name}_max")
        if low is not None and high is not None and low > high:
            raise ValueError
    return {"id": value["id"], "quando": when, **_recipe(value)}


def _parse_config(document):
    try:
        if not isinstance(document, dict) or set(document) - {"lado_maximo"} != set(CONFIG_KEYS):
            raise ValueError
        if type(document["version"]) is not int or document["version"] != CONFIG_VERSION:
            raise ValueError
        development = _ensaio_list(document["desenvolvimento"])
        proof = _ensaio_list(document["prova"])
        if set(development) & set(proof):
            raise ValueError
        rules = document["c"]
        if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_RULES:
            raise ValueError
        rules = [_rule(item) for item in rules]
        if len({item["id"] for item in rules}) != len(rules):
            raise ValueError
        side = document.get("lado_maximo", MAX_SIDE)
        if type(side) is not int or not 1 <= side <= MAX_SIDE:
            raise ValueError
        style._keys(document["b"], "modelo", "intensidade")
        return {
            "desenvolvimento": development,
            "prova": proof,
            "b": _recipe(document["b"]),
            "c": rules,
            "lado_maximo": side,
        }
    except QAError:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        raise QAError("Configuração da prova inválida.") from None


# ---------------------------------------------------------------- private state


@contextmanager
def _lock(store, name, busy="Prova ocupada; verificar interrupção antes de remover trava."):
    store.files.check_root()
    lock = store.root / f"trial-{name}.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise QAError(busy) from None
    stat = os.fstat(fd)
    os.close(fd)
    try:
        yield
    finally:
        store.files.check_root()
        if os.path.lexists(lock):
            store.files.check_owned(lock, stat.st_dev, stat.st_ino)
            lock.unlink()


def _copies(store, trial_id):
    """Every readable copy of one trial; copies of revoked ensaios are never read."""
    result = {}
    for prefix, eid in store.files.managed_prefixes("trial"):
        if prefix != f"trial:{trial_id}:{eid}" or store.files.is_revoked(eid):
            continue
        loaded = store.files.load_managed_snapshot(prefix)
        if loaded is None:
            continue
        try:
            state = json.loads(loaded[1].decode("utf-8"))
            if (
                state["version"] != STATE_VERSION
                or state["prova_id"] != trial_id
                or state["ensaio_id"] != eid
                or _digest(state["config"]) != state["hash"]
                or state["config"]["prova_id"] != trial_id
                or eid
                not in state["config"]["prova" if state["papel"] == "prova" else "desenvolvimento"]
            ):
                raise ValueError
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
            raise QAError("Estado da prova inválido ou corrompido.") from None
        result[eid] = state
    if len({state["hash"] for state in result.values()}) > 1:
        raise QAError("Estado da prova inválido ou corrompido.")
    return result


def _save(store, state):
    eid = state["ensaio_id"]
    store.files.save_managed_snapshot(f"trial:{state['prova_id']}:{eid}", eid, _canonical(state))


def _refuse_opened_elsewhere(store, trial_id, proof):
    """A reserve that was opened in one trial is never blind again."""
    for prefix, eid in store.files.managed_prefixes("trial"):
        if eid not in proof or prefix == f"trial:{trial_id}:{eid}" or store.files.is_revoked(eid):
            continue
        loaded = store.files.load_managed_snapshot(prefix)
        try:
            opened = loaded is not None and json.loads(loaded[1])["aberta"] is not False
        except (KeyError, ValueError, TypeError):
            raise QAError("Estado de outra prova inválido.") from None
        if opened:
            raise QAError("Reserva cega já aberta em outra prova.")


def _refuse_content_elsewhere(store, proof_manifests):
    """A reserve picture already kept under another ensaio is not blind. Manifests only."""
    owners = {
        row["sha256"]: eid
        for eid, pairs in proof_manifests.items()
        for entry in pairs.values()
        for _, row in (*entry["antes"].values(), entry["depois"])
    }
    for row in store.status()["manifest"]:
        if "role" in row and owners.get(row["sha256"], row["ensaio_id"]) != row["ensaio_id"]:
            raise QAError(
                "Conteúdo de um ensaio de prova já existe em outro ensaio do armazenamento."
            )


def _recipe_groups(controls):
    """Alternatives with the same controls, as strings of letters."""
    groups = {}
    for letter in ALTERNATIVES:
        groups.setdefault(_canonical(controls[letter]), []).append(letter)
    return ["".join(letters) for letters in groups.values()]


def _version_order(groups, ordem):
    """Each version sits where its representative (lowest letter) sits in the item's order."""
    return sorted(groups, key=lambda group: ordem.index(group[0]))


def _done(item):
    return item["versoes"] is not None and len(item["notas"]) == len(item["versoes"])


def _need(condition):
    if not condition:
        raise ValueError


def _check_row(row):
    """One analyzed pair: a ready row carries the three recipes, a pending one only why."""
    style._keys(row, "status", "motivo", "dhash", "controles", "regra", "retorno")
    if row["status"] == "pendente":
        _need(style._code(row["motivo"]) is not None)
        _need(all(row[name] is None for name in ("dhash", "controles", "regra", "retorno")))
        return
    _need(row["status"] == "pronto" and row["motivo"] is None)
    _need(style.HEX_RE.fullmatch(row["dhash"]))
    for controls in style._keys(row["controles"], *ALTERNATIVES).values():
        style._plain(controls)
    if row["regra"] is None:
        _need(row["retorno"] in RETURN_REASONS)
    else:
        _need(RULE_RE.fullmatch(row["regra"]) and row["retorno"] is None)


def _check_item(item, row):
    style._keys(item, "pid", "ordem", "grupos", "versoes", "falha", "notas", "distancia")
    _need(row["status"] == "pronto")
    _need(isinstance(item["ordem"], str) and item["ordem"] in ORDERS)
    style._code(item["falha"])
    shown = 0
    if item["versoes"] is None:
        _need(item["grupos"] is None)
    else:
        groups, digests = item["grupos"], item["versoes"]
        _need(isinstance(groups, list) and isinstance(digests, list))
        shown = len(digests)
        _need(len(groups) == shown and len(set(digests)) == shown)
        _need(all(style.HEX_RE.fullmatch(value) for value in digests))
        _need(all(group and group == "".join(sorted(group)) for group in groups))
        _need(sorted("".join(groups)) == list(ALTERNATIVES))
        for same in _recipe_groups(row["controles"]):
            _need(any(set(same) <= set(group) for group in groups))
        _need(groups == _version_order(groups, item["ordem"]))
    _need(set(item["notas"]) <= set(VERSIONS[:shown]))
    for note in item["notas"].values():
        _check_note(note)
    if item["distancia"] is None:
        return
    distance = style._keys(item["distancia"], "valores", "motivo")
    if distance["valores"] is None:
        _need(style._code(distance["motivo"]) is not None)
    else:
        _need(distance["motivo"] is None)
        for value in style._keys(distance["valores"], *ALTERNATIVES).values():
            style._finite(value)


def _seconds(value):
    _need(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= MAX_SECONDS)


def _check_note(note):
    style._keys(note, *DIMENSIONS, "ativos", "espera", "graves", "revisoes")
    _need(all(note[name] in VERDICTS for name in DIMENSIONS))
    _seconds(note["ativos"])
    if note["espera"] is not None:
        _seconds(note["espera"])
    _need(isinstance(note["graves"], list) and set(note["graves"]) <= set(SEVERE))
    _need(type(note["revisoes"]) is int and note["revisoes"] >= 0)


def _item_key(salt, eid, pid):
    """Random but reproducible order of the items, derived from the secret salt."""
    return hashlib.sha256(f"{salt}:item:{eid}:{pid}".encode()).hexdigest()


def _positions(salt, eid, count):
    """A, B and C counterbalanced: blocks of six with the six orders shuffled."""
    result = []
    block = 0
    while len(result) < count:
        seed = hashlib.sha256(f"{salt}:posicoes:{eid}:{block}".encode()).hexdigest()
        orders = list(ORDERS)
        Random(seed).shuffle(orders)
        result += orders
        block += 1
    return result[:count]


def _check_state(state, role):
    base = ("version", "prova_id", "ensaio_id", "papel", "config", "hash")
    if role == "desenvolvimento":
        style._keys(state, *base)
        return
    own = ("sal", "rotulos", "aberta", "retirado", "analise", "itens", "encerramento")
    style._keys(state, *base, *own)
    salt = state["sal"]
    _need(style.HEX_RE.fullmatch(salt))
    _need(hashlib.sha256(bytes.fromhex(salt)).hexdigest() == state["config"]["compromisso"])
    sealed = state["config"]["rotulos_sha256"][state["ensaio_id"]]
    _need(_digest([salt, state["rotulos"]]) == sealed)
    _need(set(state["analise"]) <= set(state["rotulos"]))
    _need(type(state["aberta"]) is bool)
    _need(state["retirado"] in (None, *RETIRE_REASONS))
    if state["encerramento"] is not None:
        closing = style._keys(state["encerramento"], "parcial", "concluido", "participantes")
        _need(all(type(closing[name]) is bool for name in ("parcial", "concluido")))
        taking = closing["participantes"]
        _need(isinstance(taking, list) and state["ensaio_id"] in taking)
        _need(taking == sorted(set(taking)) and set(taking) <= set(state["config"]["prova"]))
    for pid, row in state["analise"].items():
        neutral(pid)
        _check_row(row)
    if state["itens"] is None:
        return
    items = sorted(state["itens"].items())
    _need(all(re.fullmatch(r"i[0-9]{3,6}", iid) for iid, _ in items))
    pids = [item["pid"] for _, item in items]
    _need(len(set(pids)) == len(pids))
    orders = _positions(salt, state["ensaio_id"], len(items))
    for (_, item), order in zip(items, orders, strict=True):
        _check_item(item, state["analise"][item["pid"]])
        _need(item["ordem"] == order)


def _check_order(states):
    """Item ids must follow the salted order across every ensaio."""
    items = sorted(
        (iid, _item_key(state["sal"], eid, item["pid"]))
        for eid, state in states.items()
        if state["papel"] == "prova" and state["itens"]
        for iid, item in state["itens"].items()
    )
    _need(len({iid for iid, _ in items}) == len(items))
    keys = [key for _, key in sorted(items, key=lambda item: int(item[0][1:]))]
    _need(keys == sorted(keys))


class Loaded:
    """A validated trial: configuration and the readable state of each participant."""

    def __init__(self, store, trial_id):
        self.store, self.trial_id = store, trial_id
        self.states = _copies(store, trial_id)
        if not self.states:
            raise QAError("Prova desconhecida ou revogada.")
        first = next(iter(self.states.values()))
        self.config, self.digest = first["config"], first["hash"]
        try:
            self.development = list(self.config["desenvolvimento"])
            self.proof = list(self.config["prova"])
            roles = self.roles()
            self.revoked = {eid for eid in roles if store.files.is_revoked(eid)}
            if self.revoked & set(self.development):
                raise QAError("Ensaio de desenvolvimento revogado: a prova inteira ficou inválida.")
            for eid, state in self.states.items():
                _need(state["papel"] == roles[eid])
                _check_state(state, roles[eid])
            _check_order(self.states)
        except QAError:
            raise
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
            raise QAError("Estado da prova inválido ou corrompido.") from None
        if set(roles) - self.revoked - set(self.states):
            if self.opened():
                raise QAError("Estado da prova inválido ou corrompido.")
            raise QAError("Congelamento incompleto; repita freeze.")
        for eid, role in roles.items():
            if eid not in self.revoked:
                _authorize(store, eid, role)

    def roles(self):
        return {
            **dict.fromkeys(self.proof, "prova"),
            **dict.fromkeys(self.development, "desenvolvimento"),
        }

    def proofs(self):
        """(ensaio, state) of the proof ensaios that were not revoked."""
        return [(eid, self.states[eid]) for eid in self.proof if eid not in self.revoked]

    def opened(self):
        return any(state.get("aberta") for state in self.states.values())

    def items(self):
        found = [
            (iid, eid, item)
            for eid, state in self.proofs()
            for iid, item in (state["itens"] or {}).items()
        ]
        return sorted(found, key=lambda entry: int(entry[0][1:]))

    def same_engine(self):
        return engine.signature()["assinatura"] == self.config["motor"]["assinatura"]

    def same_tool(self):
        return tool_signature()["assinatura"] == self.config["ferramenta"]["assinatura"]

    def require_engine(self):
        """Engine and tool must be the frozen ones for anything that compares."""
        if not self.same_engine():
            raise QAError("Motor diferente do congelado na prova; comparação recusada.")
        if not self.same_tool():
            raise QAError("Ferramenta diferente da congelada na prova; comparação recusada.")

    def manifest(self, eid):
        """Manifest of one participant, only if it is still the frozen one."""
        pairs, digest = _manifest(self.store, eid, self.roles()[eid])
        if digest != self.config["manifestos"][eid]:
            raise QAError("Os arquivos de um ensaio mudaram depois do congelamento.")
        return pairs


def _load(trial_id, destination, repository):
    store = resolve_store(destination, _repository(repository))
    return store, trial_id_of(trial_id)


# ---------------------------------------------------------------- permissions


def _authorize(store, eid, role):
    """Permission, revocation and partition of one participant, checked at every use."""
    purposes = PROOF_PURPOSES if role == "prova" else DEV_PURPOSES
    particao = store.ensaio_snapshot(eid, purposes=purposes)["particao"]
    if (particao == "reserva_cega") != (role == "prova"):
        raise QAError("Partição incompatível com a prova.")


def _manifest(store, eid, role):
    purposes = PROOF_PURPOSES if role == "prova" else DEV_PURPOSES
    snapshot = store.ensaio_snapshot(eid, purposes=purposes)
    return _build_manifest_pairs(snapshot["arquivos"]), snapshot["manifest_sha256"]


# ---------------------------------------------------------------- freeze


def freeze(trial_id, config, *, labels=None, destination=None, repository=None):
    trial_id = trial_id_of(trial_id)
    repo = _repository(repository)
    store = resolve_store(destination, repo)
    wanted = _parse_config(_read_config(config))
    names = style.load_labels(labels, repo) if labels is not None else {}
    development, proof = wanted["desenvolvimento"], wanted["prova"]
    roles = {**dict.fromkeys(proof, "prova"), **dict.fromkeys(development, "desenvolvimento")}
    for eid, role in roles.items():
        # The partition comes first, so the refusal says why.
        _authorize_partition_first(store, eid, role)

    with _lock(store, trial_id):
        _refuse_opened_elsewhere(store, trial_id, proof)
        manifests, hashes, seen = {}, {}, {}
        for eid, role in roles.items():
            manifests[eid], hashes[eid] = _manifest(store, eid, role)
            for entry in manifests[eid].values():
                for _, row in (*entry["antes"].values(), entry["depois"]):
                    if seen.setdefault(row["sha256"], eid) != eid:
                        raise QAError("O mesmo conteúdo aparece em dois ensaios da prova.")
        _refuse_content_elsewhere(store, {eid: manifests[eid] for eid in proof})
        present = _copies(store, trial_id)
        salts = {state["sal"] for state in present.values() if state["papel"] == "prova"}
        if present and len(salts) != 1:
            raise QAError("Estado da prova inválido ou corrompido.")
        salt = salts.pop() if salts else secrets.token_hex(32)
        marks = {
            eid: {pid: _frozen_label(names, eid, pid) for pid in sorted(manifests[eid])}
            for eid in proof
        }
        frozen = {
            "prova_id": trial_id,
            **wanted,
            "criterios": criteria(),
            "motor": engine.signature(),
            "ferramenta": tool_signature(),
            "metodo": TRIAL_METHOD,
            # Only a salted hash: the labels live in the state of their own ensaio.
            "rotulos_sha256": {eid: _digest([salt, marks[eid]]) for eid in proof},
            "manifestos": hashes,
            "compromisso": hashlib.sha256(bytes.fromhex(salt)).hexdigest(),
        }
        digest = _digest(frozen)
        if present and next(iter(present.values()))["hash"] != digest:
            raise QAError("Esta prova já foi congelada de modo diferente.")
        if any(state.get("aberta") for state in present.values()) and set(present) != set(roles):
            raise QAError("Estado da prova inválido ou corrompido.")
        # Proof copies first: they keep the salt that a repeated freeze needs.
        for eid, role in roles.items():
            if eid in present:
                continue
            state = {
                "version": STATE_VERSION,
                "prova_id": trial_id,
                "ensaio_id": eid,
                "papel": role,
                "config": frozen,
                "hash": digest,
            }
            if role == "prova":
                state.update(
                    sal=salt,
                    rotulos=marks[eid],
                    aberta=False,
                    retirado=None,
                    analise={},
                    itens=None,
                    encerramento=None,
                )
            _save(store, state)
    return 0, {
        "prova_id": trial_id,
        "hash": digest,
        "ensaios_desenvolvimento": len(development),
        "ensaios_prova": len(proof),
        "pares_prova": sum(len(manifests[eid]) for eid in proof),
    }


def _authorize_partition_first(store, eid, role):
    partition = store.require(eid, "inspecionar")["particao"]
    if (partition == "reserva_cega") != (role == "prova"):
        if role == "prova":
            raise QAError("Partição incompatível: a prova usa somente reserva cega.")
        raise QAError("Reserva cega não entra no desenvolvimento da prova.")
    _authorize(store, eid, role)


def _frozen_label(names, eid, pid):
    label = style._labels_for(names, eid, pid)
    return {**label, "luz": list(label["luz"]), "incertos": list(label["incertos"])}


# ---------------------------------------------------------------- open


def _read(store, eid, item):
    key, row = item
    return store.files.read_managed(key, eid, row["sha256"])


def _matches(rule, label, entry):
    """True, False, or the reason why the rule cannot be judged."""
    unknown = None
    for name, wanted in rule["quando"].items():
        if name in LABEL_CONDITIONS:
            if name == "luz":
                have = label["luz"]
                missing = have == ["desconhecido"]
            else:
                have = label[name]
                missing = have == "desconhecido"
            if missing or name in label["incertos"]:
                unknown = "sem_rotulo"
                continue
            if name == "luz":
                ok = set(wanted if isinstance(wanted, list) else [wanted]) <= set(have)
            else:
                ok = have == wanted
        else:
            base = name.removesuffix("_min").removesuffix("_max")
            value = entry[base]
            if value is None:
                unknown = unknown or "sem_medida"
                continue
            if name.endswith("_min"):
                ok = value >= wanted
            elif name.endswith("_max"):
                ok = value <= wanted
            else:
                ok = value == wanted
        if not ok:
            return False
    return unknown or True


def _choose(rules, label, entry):
    """(rule, None) when exactly one rule is valid; otherwise (None, why C returns to A)."""
    results = [(rule, _matches(rule, label, entry)) for rule in rules]
    valid = [rule for rule, result in results if result is True]
    if len(valid) > 1:
        return None, "regras_conflitantes"
    # A rule that cannot be judged might also apply, even next to a valid one.
    for reason in ("sem_rotulo", "sem_medida"):
        if any(result == reason for _, result in results):
            return None, reason
    return (valid[0], None) if valid else (None, "sem_regra")


def _entry(measured, blob):
    """Input measures a rule may use; unknown is None, never a guess."""
    family = pairing.camera_family(blob)
    subject = measured.get("subject")
    if engine.UNSURE_SUBJECT in measured["revisao"]:
        subject = None
    return {
        "familia_camera": None if family == "desconhecida" else family,
        "iso": measured.get("iso") or None,
        "escuro": measured.get("dark"),
        "contraluz": measured.get("backlight"),
        "assunto": subject,
    }


def _empty_row(reason):
    return {
        "status": "pendente",
        "motivo": reason,
        "dhash": None,
        "controles": None,
        "regra": None,
        "retorno": None,
    }


def _analyze(loaded, eid, pid, pair):
    """The three recipes of one original. The final is never touched here."""
    before = _select_before(pair["antes"], "auto")
    if before is None:
        return _empty_row("fonte_antes_ausente")
    try:
        blob = _read(loaded.store, eid, before)
    except QAError:
        return _empty_row("erro_integridade")
    fmt = before[1]["format"]
    try:
        automatic = engine.automatic(blob, fmt)
        base = automatic["controles"]
        measured = {**automatic["medidas"], "revisao": automatic["revisao"]}
        entry = _entry(measured, blob)
        iso = entry["iso"]

        def resolve(recipe):
            model = engine.validate_recipe(recipe["modelo"])
            return engine.resolve_recipe(base, model, recipe["intensidade"], iso)

        label = loaded.states[eid]["rotulos"][pid]
        rule, reason = _choose(loaded.config["c"], label, entry)
        row = {
            "status": "pronto",
            "motivo": None,
            "dhash": pairing.picture_hash(blob, fmt),
            "controles": {
                "A": base,
                "B": resolve(loaded.config["b"]),
                "C": base if rule is None else resolve(rule),
            },
            "regra": None if rule is None else rule["id"],
            "retorno": reason,
        }
        row = json.loads(_canonical(row))
        _check_row(row)
    except PendingPair as pending:
        return _empty_row(pending.reason)
    except (QAError, KeyError, ValueError, TypeError, AttributeError):
        return _empty_row("erro_execucao")
    return row


def _structured(digest):
    ones = int(digest, 16).bit_count()
    return min(ones, 256 - ones) > style.FLAT_DHASH_BITS


def _near(first, second, bits):
    return (
        _structured(first)
        and _structured(second)
        and (int(first, 16) ^ int(second, 16)).bit_count() <= bits
    )


def _development_hashes(loaded):
    hashes = []
    for eid in loaded.development:
        _authorize(loaded.store, eid, "desenvolvimento")
        pairs = loaded.manifest(eid)
        for _, pair in sorted(pairs.items()):
            before = _select_before(pair["antes"], "auto")
            if before is None:
                continue
            blob = _read(loaded.store, eid, before)  # unreadable or altered: refuse
            try:
                hashes.append(pairing.picture_hash(blob, before[1]["format"]))
            except (PendingPair, QAError):
                continue  # an original that cannot be decoded taught no rule
    return hashes


def _retirements(loaded):
    """Proof ensaios with a picture too close to another side of the trial leave it whole."""
    development = loaded.development_hashes
    bits = loaded.config["criterios"]["quase_igual_bits"]
    hashes = {
        eid: [row["dhash"] for row in state["analise"].values() if row["dhash"]]
        for eid, state in loaded.proofs()
    }
    retired = {}
    for eid, own in hashes.items():
        if any(_near(a, b, bits) for a in own for b in development):
            retired[eid] = "quase_igual_desenvolvimento"
        elif any(
            _near(a, b, bits)
            for other, theirs in hashes.items()
            if other != eid
            for a in own
            for b in theirs
        ):
            retired[eid] = "quase_igual_outra_prova"
    return retired


def _assign(loaded):
    retired = _retirements(loaded)
    ready = sorted(
        (
            (eid, pid)
            for eid, state in loaded.proofs()
            if eid not in retired
            for pid, row in state["analise"].items()
            if row["status"] == "pronto"
        ),
        key=lambda pair: _item_key(loaded.states[pair[0]]["sal"], *pair),
    )
    ids = {pair: f"i{number:03d}" for number, pair in enumerate(ready, 1)}
    for eid, state in loaded.proofs():
        mine = sorted((iid, pid) for (owner, pid), iid in ids.items() if owner == eid)
        mine.sort(key=lambda entry: int(entry[0][1:]))
        orders = _positions(state["sal"], eid, len(mine))
        state["retirado"] = retired.get(eid)
        state["itens"] = {
            iid: {
                "pid": pid,
                "ordem": order,
                "grupos": None,
                "versoes": None,
                "falha": None,
                "notas": {},
                "distancia": None,
            }
            for (iid, pid), order in zip(mine, orders, strict=True)
        }
        _save(loaded.store, state)


def _logical(trial_id, eid, iid, index):
    return f"trial:{trial_id}:{eid}:{iid}:{VERSIONS[index].lower()}"


def _generate(loaded, eid, iid, item, pairs):
    """One version per distinct picture, written in version order, never in A/B/C order."""
    state = loaded.states[eid]
    controls = state["analise"][item["pid"]]["controles"]
    before = _select_before(pairs[item["pid"]]["antes"], "auto")
    shown = {}  # content hash -> [letters, picture]: equal bytes are one version too
    try:
        blob = _read(loaded.store, eid, before)
        for group in _version_order(_recipe_groups(controls), item["ordem"]):
            data = engine.render(
                blob,
                before[1]["format"],
                controls[group[0]],
                max_side=loaded.config["lado_maximo"],
            )
            entry = shown.setdefault(hashlib.sha256(data).hexdigest(), ["", data])
            entry[0] = "".join(sorted(entry[0] + group))
    except PendingPair as pending:
        item["falha"] = pending.reason
        return False
    except (QAError, KeyError, ValueError, TypeError):
        item["falha"] = "erro_execucao"
        return False
    groups = _version_order([letters for letters, _ in shown.values()], item["ordem"])
    by_group = {letters: (digest, data) for digest, (letters, data) in shown.items()}
    for index, group in enumerate(groups):
        logical = _logical(loaded.trial_id, eid, iid, index)
        loaded.store.files.save_managed_file(logical, eid, by_group[group][1])
    item["grupos"] = groups
    item["versoes"] = [by_group[group][0] for group in groups]
    return True


def _start_opening(store, trial_id):
    """Mark the reserve as opened before any of its pictures is read."""
    busy = "Trava de abertura ocupada; verificar interrupção antes de remover a trava de abertura."
    with _lock(store, "abertura", busy):
        loaded = Loaded(store, trial_id)
        loaded.require_engine()
        if any(state["encerramento"] for _, state in loaded.proofs()):
            raise QAError("Prova já encerrada.")
        _refuse_opened_elsewhere(store, trial_id, loaded.proof)
        _refuse_content_elsewhere(store, {eid: loaded.manifest(eid) for eid, _ in loaded.proofs()})
        for eid in loaded.development:
            loaded.manifest(eid)
        if any(state["itens"] is None for _, state in loaded.proofs()):
            loaded.development_hashes = _development_hashes(loaded)
        for _, state in loaded.proofs():
            if not state["aberta"]:
                state["aberta"] = True
                _save(store, state)
    return loaded


def open_trial(trial_id, *, max_items=None, destination=None, repository=None):
    store, trial_id = _load(trial_id, destination, repository)
    if max_items is not None:
        positive_integer(max_items, 100_000)
    with _lock(store, trial_id):
        loaded = _start_opening(store, trial_id)
        generated = 0
        with style._graceful_signals() as cancel:
            interrupted = False
            try:
                for eid, state in loaded.proofs():
                    pairs = loaded.manifest(eid)
                    for pid, pair in sorted(pairs.items()):
                        if pid in state["analise"] or cancel.is_set():
                            continue
                        _authorize(store, eid, "prova")
                        state["analise"][pid] = _analyze(loaded, eid, pid, pair)
                        _save(store, state)
                analyzed = not cancel.is_set()
                if analyzed and any(state["itens"] is None for _, state in loaded.proofs()):
                    _assign(loaded)
                manifests = {eid: loaded.manifest(eid) for eid, _ in loaded.proofs()}
                for iid, eid, item in loaded.items() if analyzed else []:
                    if item["versoes"] is not None or item["falha"] is not None:
                        continue
                    if cancel.is_set() or (max_items is not None and generated >= max_items):
                        break
                    _authorize(store, eid, "prova")
                    generated += _generate(loaded, eid, iid, item, manifests[eid])
                    _save(store, loaded.states[eid])
            except KeyboardInterrupt:
                interrupted = True
            interrupted = interrupted or cancel.is_set()
        data = _opening_summary(loaded)
    data.update(gerados_agora=generated, interrompida=interrupted)
    return 0 if data["completa"] and not interrupted else 1, data


def _opening_summary(loaded):
    total = analyzed = pending = 0
    for eid, state in loaded.proofs():
        total += len(loaded.manifest(eid))
        analyzed += len(state["analise"])
        pending += sum(row["status"] == "pendente" for row in state["analise"].values())
    items = loaded.items()
    failed = sum(item["falha"] is not None for _, _, item in items)
    generated = sum(item["versoes"] is not None for _, _, item in items)
    assigned = all(state["itens"] is not None for _, state in loaded.proofs())
    return {
        "prova_id": loaded.trial_id,
        "pares": total,
        "itens": len(items),
        "gerados": generated,
        "gerados_agora": 0,
        "pendentes": pending + failed,
        "completa": analyzed == total and assigned and generated + failed == len(items),
        "interrompida": False,
    }


# ---------------------------------------------------------------- rate


def _ratable(loaded):
    """Items that have versions to look at, or will have; a failed render has none."""
    loaded.require_engine()
    if any(state["encerramento"] for _, state in loaded.proofs()):
        raise QAError("Prova já encerrada; não aceita avaliações.")
    if not loaded.opened() or any(state["itens"] is None for _, state in loaded.proofs()):
        raise QAError("Prova ainda não aberta; execute open.")
    return [entry for entry in loaded.items() if entry[2]["falha"] is None]


def _rated(items):
    return sum(_done(item) for _, _, item in items)


def next_item(trial_id, *, destination=None, repository=None):
    store, trial_id = _load(trial_id, destination, repository)
    with _lock(store, trial_id):
        items = _ratable(Loaded(store, trial_id))
        for position, (iid, eid, item) in enumerate(items, 1):
            if _done(item):
                continue
            if item["versoes"] is None:
                raise QAError("Abertura incompleta; execute open novamente.")
            names = {}
            for index, version in enumerate(VERSIONS[: len(item["versoes"])]):
                logical = _logical(trial_id, eid, iid, index)
                store.files.verify_managed(logical, eid, item["versoes"][index])
                names[version] = store.files.managed_file_name(logical, eid)
            return 0, {
                "prova_id": trial_id,
                "item": iid,
                "posicao": position,
                "total": len(items),
                "versoes": names,
                "avaliadas": sorted(item["notas"]),
            }
    return 0, {"prova_id": trial_id, "fim": True, "total": len(items)}


def rate(
    trial_id,
    *,
    item,
    version,
    luz,
    cor,
    detalhe,
    ativos,
    espera=None,
    grave=None,
    corrigir=False,
    destination=None,
    repository=None,
):
    store, trial_id = _load(trial_id, destination, repository)
    note = {
        "luz": luz,
        "cor": cor,
        "detalhe": detalhe,
        "ativos": ativos,
        "espera": espera,
        "graves": sorted(set(grave or [])),
        "revisoes": 0,
    }
    try:
        _check_note(note)
    except (ValueError, TypeError):
        raise QAError("Avaliação inválida: confira notas, tempos e falhas graves.") from None
    if version not in VERSIONS:
        raise QAError("Versão desconhecida.")
    with _lock(store, trial_id):
        loaded = Loaded(store, trial_id)
        items = _ratable(loaded)
        found = [(eid, row) for iid, eid, row in items if iid == item]
        if not found or found[0][1]["versoes"] is None:
            raise QAError("Item desconhecido ou ainda não gerado.")
        eid, row = found[0]
        if version not in VERSIONS[: len(row["versoes"])]:
            raise QAError("Versão desconhecida neste item.")
        previous = row["notas"].get(version)
        if previous is not None:
            if not corrigir:
                raise QAError("Versão já avaliada; use --corrigir para mudar a nota.")
            note["revisoes"] = previous["revisoes"] + 1
        _authorize(store, eid, "prova")
        row["notas"][version] = note
        _save(store, loaded.states[eid])
        return 0, {
            "prova_id": trial_id,
            "item": item,
            "version": version,
            "avaliados": _rated(items),
            "itens": len(items),
        }


# ---------------------------------------------------------------- close


def _is_closed(loaded):
    states = [state for _, state in loaded.proofs()]
    return bool(states) and all(
        state["encerramento"] and state["encerramento"]["concluido"] for state in states
    )


def _is_incomplete(loaded):
    """Whether some item was not generated or lacks one of its three notes."""
    return any(not _done(item) for _, _, item in loaded.items() if item["falha"] is None)


def _distance(loaded, eid, item, pairs):
    pair = pairs[item["pid"]]
    before = _select_before(pair["antes"], "auto")
    try:
        blobs = [_read(loaded.store, eid, entry) for entry in (before, pair["depois"])]
        controls = loaded.states[eid]["analise"][item["pid"]]["controles"]
        values = pairing.control_distances(blobs[0], before[1]["format"], blobs[1], controls)
        values = {letter: style._finite(values[letter]) for letter in ALTERNATIVES}
    except PendingPair as pending:
        return {"valores": None, "motivo": pending.reason}
    except (QAError, KeyError, ValueError, TypeError):
        return {"valores": None, "motivo": "erro_execucao"}
    return {"valores": values, "motivo": None}


def close(trial_id, *, parcial=False, destination=None, repository=None):
    store, trial_id = _load(trial_id, destination, repository)
    interrupted = False
    with _lock(store, trial_id):
        loaded = Loaded(store, trial_id)
        loaded.require_engine()
        if not loaded.proofs():
            raise QAError("Todos os ensaios de prova foram revogados.")
        if not loaded.opened() or any(state["itens"] is None for _, state in loaded.proofs()):
            raise QAError("Prova ainda não aberta; execute open.")
        if not _is_closed(loaded):
            _start_closing(loaded, parcial)
            with style._graceful_signals() as cancel:
                try:
                    manifests = {eid: loaded.manifest(eid) for eid, _ in loaded.proofs()}
                    for _, eid, item in loaded.items():
                        if item["versoes"] is None or item["distancia"] is not None:
                            continue
                        if cancel.is_set():
                            break
                        _authorize(store, eid, "prova")
                        item["distancia"] = _distance(loaded, eid, item, manifests[eid])
                        _save(store, loaded.states[eid])
                except KeyboardInterrupt:
                    interrupted = True
                interrupted = interrupted or cancel.is_set()
            if not interrupted:
                for _, state in loaded.proofs():
                    state["encerramento"]["concluido"] = True
                    _save(store, state)
        items = [item for _, _, item in loaded.items() if item["versoes"] is not None]
        data = {
            "prova_id": trial_id,
            "encerrada": _is_closed(loaded),
            "parcial": any(state["encerramento"]["parcial"] for _, state in loaded.proofs()),
            "itens": len(items),
            "comparaveis": sum(
                bool(item["distancia"] and item["distancia"]["valores"]) for item in items
            ),
            "interrompida": interrupted,
        }
    return 1 if interrupted else 0, data


def _start_closing(loaded, parcial):
    """From here on no note is accepted: the finals are about to be read."""
    states = [state for _, state in loaded.proofs()]
    started = [state["encerramento"] for state in states if state["encerramento"]]
    if started:
        partial = any(entry["parcial"] for entry in started)
    else:
        partial = _is_incomplete(loaded)
        if partial and not parcial:
            raise QAError("Há avaliações faltando; avalie tudo ou use --parcial.")
    if started:  # resumed: the ensaios that took part when the notes were locked
        taking = started[0]["participantes"]
    else:
        taking = sorted(eid for eid, _ in loaded.proofs())
    for state in states:
        if state["encerramento"] is None:
            state["encerramento"] = {
                "parcial": partial,
                "concluido": False,
                "participantes": taking,
            }
            _save(loaded.store, state)


# ---------------------------------------------------------------- decision


def _metrics(notes):
    """One alternative in one ensaio, over pictures with the three notes of all alternatives."""
    times = [note["ativos"] for note in notes]
    waits = [note["espera"] for note in notes if note["espera"] is not None]
    accepted = sum(all(note[name] == "aceito" for name in DIMENSIONS) for note in notes)
    return {
        "itens": len(notes),
        "minutos_por_100": None
        if not times or None in times
        else statistics.fmean(times) * 100 / 60,
        "espera_por_100": statistics.fmean(waits) * 100 / 60 if waits else None,
        "aceitos": accepted,
        "aceitacao": accepted / len(notes) if notes else None,
        "refacoes": sum(any(note[name] == "refazer" for name in DIMENSIONS) for note in notes),
        "falhas_graves": sum(len(note["graves"]) for note in notes),
    }


def _interval(values, criteria_):
    """Amplitude with few ensaios; whole-ensaio resampling once there are enough."""
    if len(values) < 2:
        return "nenhuma", None
    if len(values) < criteria_["reamostragem_a_partir_de"]:
        return "amplitude_entre_ensaios", [min(values), max(values)]
    found = style._uncertainty(values)
    return found["metodo"], found["intervalo"]


def _rounded(value):
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return style._round(value) if isinstance(value, float) else value


def _scene_worse(items, other):
    groups = {}
    for item in items:
        groups.setdefault(tuple(sorted(item["luz"])), []).append(item["notas"])
    for notes in groups.values():
        c = _metrics([entry["C"] for entry in notes])
        base = _metrics([entry[other] for entry in notes])
        if c["refacoes"] > base["refacoes"] or c["aceitos"] < base["aceitos"]:
            return True
    return False


def decide(contexto, items, criteria_):
    """Pure decision of one context. Every picture of it is here, evaluated or not."""
    frozen = (criteria_["rodadas"], criteria_["semente"], criteria_["reamostragem_a_partir_de"])
    if frozen != (style.BOOTSTRAP_ROUNDS, style.BOOTSTRAP_SEED, style.BOOTSTRAP_ENSAIOS):
        raise QAError("Critérios congelados diferem do cálculo disponível; decisão recusada.")
    complete = [item for item in items if all(item["notas"][a] for a in ALTERNATIVES)]
    pending = sum(bool(item.get("pendente")) for item in items)
    ensaios = {}
    for item in items:
        ensaios.setdefault(item["ensaio_id"], []).append(item)
    applied = [eid for eid, own in ensaios.items() if any(item["regra"] for item in own)]
    vetos = []
    if contexto == "desconhecido":
        vetos.append("contexto_desconhecido")
    if pending:
        vetos.append("par_pendente")
    if len(complete) < len(items) - pending or not items:
        vetos.append("avaliacao_incompleta")
    if any(item["notas"][a]["ativos"] is None for item in complete for a in ALTERNATIVES):
        vetos.append("sem_tempo")
    if len(applied) < criteria_["min_ensaios"]:
        vetos.append("menos_de_tres_ensaios_com_regra")

    rows = []
    for eid in sorted(ensaios):
        own = [item for item in complete if item["ensaio_id"] == eid]
        rows.append(
            {
                "ensaio_id": eid,
                "itens": len(ensaios[eid]),
                "completos": len(own),
                "com_regra": sum(bool(item["regra"]) for item in ensaios[eid]),
                "por_alternativa": {
                    a: _metrics([item["notas"][a] for item in own]) for a in ALTERNATIVES
                },
            }
        )

    differences = {}
    for row in rows:
        row["diferencas"] = {}
    for other in criteria_["contra"]:
        name = f"C_menos_{other}"
        gains = []
        for row in rows:
            c, base = row["por_alternativa"]["C"], row["por_alternativa"][other]
            if not row["completos"]:
                continue
            timed = None not in (c["minutos_por_100"], base["minutos_por_100"])
            delta = c["minutos_por_100"] - base["minutos_por_100"] if timed else None
            row["diferencas"][name] = {
                "minutos_por_100": delta,
                "aceitacao": c["aceitacao"] - base["aceitacao"],
                "refacoes": c["refacoes"] - base["refacoes"],
            }
            if timed and row["ensaio_id"] in applied:
                gains.append(delta)
        median = statistics.median(gains) if gains else None
        method, interval = _interval(gains, criteria_)
        differences[name] = {
            "mediana_minutos_por_100": median,
            "intervalo": interval,
            "metodo": method,
            "n_ensaios": len(gains),
        }
        prefix = f"contra_{other}:"
        if median is not None and median >= 0:
            vetos.append(prefix + "tempo_sem_reducao")
        elif interval is not None and interval[1] >= 0:
            vetos.append(prefix + "reducao_instavel")
        deltas = [row["diferencas"][name] for row in rows if name in row["diferencas"]]
        if any(delta["refacoes"] > 0 for delta in deltas):
            vetos.append(prefix + "mais_refacoes")
        if any(delta["aceitacao"] < 0 for delta in deltas):
            vetos.append(prefix + "menos_aceitacao")
        if any(
            set(item["notas"]["C"]["graves"]) - set(item["notas"][other]["graves"])
            for item in complete
        ):
            vetos.append(prefix + "falha_grave_nova")
        if _scene_worse(complete, other):
            vetos.append(prefix + "grupo_de_luz_pior")

    dispersion = {}
    for a in ALTERNATIVES:
        values = [
            row["por_alternativa"][a]["minutos_por_100"]
            for row in rows
            if row["por_alternativa"][a]["minutos_por_100"] is not None
        ]
        dispersion[a] = {"min": min(values), "max": max(values)} if values else None
    returned = {}
    for item in items:
        if item["retorno"]:
            returned[item["retorno"]] = returned.get(item["retorno"], 0) + 1
    return _rounded(
        {
            "contexto": contexto,
            "decisao": "manter_a" if vetos else "propor_piloto",
            "motivos_de_veto": vetos,
            "cobertura": {
                "pares": len(items),
                "completos": len(complete),
                "ensaios": len(ensaios),
                "ensaios_com_regra": len(applied),
                "pares_com_regra": sum(bool(item["regra"]) for item in items),
            },
            "retorno_a": dict(sorted(returned.items())),
            "ensaios": rows,
            "diferencas": differences,
            "dispersao_entre_ensaios_minutos": dispersion,
        }
    )


# ---------------------------------------------------------------- report


def _progress(loaded):
    items = [entry for entry in loaded.items() if entry[2]["falha"] is None]
    if not loaded.proofs():
        stage = "sem_ensaios_de_prova"
    elif any(state["encerramento"] for _, state in loaded.proofs()):
        stage = "encerrando"
    else:
        stage = "aberta" if loaded.opened() else "congelada"
    return {
        "prova_id": loaded.trial_id,
        "estado": stage,
        "itens": len(items),
        "avaliados": _rated(items),
        "faltantes": len(items) - _rated(items),
        "revogados": len(set(loaded.proof) & loaded.revoked),
    }


def _by_letter(item):
    """The note of a version counts for every alternative that it shows."""
    result = dict.fromkeys(ALTERNATIVES)
    for index, group in enumerate(item["grupos"] or []):
        for letter in group:
            result[letter] = item["notas"].get(VERSIONS[index])
    return result


def _collect(loaded):
    """(key, items by context, ensaios listing, missing data, distances by context)."""
    key, contexts, listing, distances = [], {}, [], {}
    pending_total, unrated, retired = {}, 0, 0
    for eid in loaded.proof:
        if eid in loaded.revoked:
            listing.append({"ensaio_id": eid, "situacao": "revogado"})
            continue
        state = loaded.states[eid]
        if state["retirado"]:
            retired += 1
            listing.append(
                {
                    "ensaio_id": eid,
                    "situacao": "retirado",
                    "motivo": state["retirado"],
                    "pares": len(state["analise"]),
                }
            )
            continue
        by_pid = {item["pid"]: (iid, item) for iid, item in state["itens"].items()}
        pending, rated = {}, 0
        for pid, row in sorted(state["analise"].items()):
            label = state["rotulos"][pid]
            context = "desconhecido" if "trabalho" in label["incertos"] else label["trabalho"]
            light = ["desconhecido"] if "luz" in label["incertos"] else label["luz"]
            iid, item = by_pid.get(pid, (None, None))
            notes = dict.fromkeys(ALTERNATIVES)
            reason = row["motivo"] if item is None else item["falha"]
            if reason:
                pending[reason] = pending.get(reason, 0) + 1
                pending_total[reason] = pending_total.get(reason, 0) + 1
            elif item is not None:
                notes = _by_letter(item)
                complete = all(notes.values())
                rated += complete
                unrated += not complete
                if item["versoes"] is not None:
                    key.append(
                        {
                            "item": iid,
                            "ensaio_id": eid,
                            "pair_id": pid,
                            **dict(zip(VERSIONS, item["grupos"], strict=False)),
                            "regra_c": row["regra"],
                            "retorno_c": row["retorno"],
                        }
                    )
                if item["distancia"] is not None:
                    distances.setdefault(context, []).append(item["distancia"])
            contexts.setdefault(context, []).append(
                {
                    "ensaio_id": eid,
                    "pair_id": pid,
                    "luz": light,
                    "regra": row["regra"],
                    "retorno": row["retorno"],
                    "pendente": bool(reason),
                    "notas": notes,
                }
            )
        listing.append(
            {
                "ensaio_id": eid,
                "situacao": "incluido",
                "pares": len(state["analise"]),
                "itens": len(state["itens"]),
                "avaliados": rated,
                "pendentes": dict(sorted(pending.items())),
            }
        )
    missing = {
        "pares_pendentes": dict(sorted(pending_total.items())),
        "itens_sem_avaliacao": unrated,
        "ensaios_revogados": len(set(loaded.proof) & loaded.revoked),
        "ensaios_retirados": retired,
    }
    key.sort(key=lambda entry: int(entry["item"][1:]))
    return key, contexts, listing, missing, distances


def _technical(distances):
    """Distance to the final, apart from the decision."""
    result, reasons = {}, {}
    for entry in distances:
        if entry["valores"] is None:
            reasons[entry["motivo"]] = reasons.get(entry["motivo"], 0) + 1
    for a in ALTERNATIVES:
        values = [entry["valores"][a] for entry in distances if entry["valores"]]
        result[a] = {
            "mediana": style._round(statistics.median(values)) if values else None,
            "comparaveis": len(values),
        }
    return result, dict(sorted(reasons.items()))


def report(trial_id, *, destination=None, repository=None):
    store, trial_id = _load(trial_id, destination, repository)
    with _lock(store, trial_id):
        loaded = Loaded(store, trial_id)
        if not _is_closed(loaded):
            return 0, _progress(loaded)
        differs = not loaded.same_engine()
        other_tool = not loaded.same_tool()
        taking = {
            eid for _, state in loaded.proofs() for eid in state["encerramento"]["participantes"]
        }
        gone = bool(taking & loaded.revoked)  # revoked once its finals had been read
        key, contexts, listing, missing, distances = _collect(loaded)
        results = []
        for context in sorted(contexts):
            result = decide(context, contexts[context], loaded.config["criterios"])
            technical, incomparable = _technical(distances.get(context, []))
            result.update(distancia_tecnica=technical, distancia_incomparaveis=incomparable)
            if gone:
                result["motivos_de_veto"].append("ensaio_revogado_apos_encerramento")
                result["decisao"] = "manter_a"
            if differs:
                result["decisao"] = "prova_de_outro_motor"
            elif other_tool:
                result["decisao"] = "prova_de_outra_ferramenta"
            results.append(result)
        data = {
            "prova_id": trial_id,
            "estado": "encerrada",
            "hash": loaded.digest,
            # Checked against the salt of every copy while loading.
            "compromisso_conferido": True,
            "motor_atual_difere": differs,
            "ferramenta_atual_difere": other_tool,
            "limites": list(style.AUTOMATIC_LIMITS),
            "parcial": any(state["encerramento"]["parcial"] for _, state in loaded.proofs()),
            "criterios": loaded.config["criterios"],
            "chave": key,
            "contextos": results,
            "ensaios": listing,
            "dados_faltantes": missing,
            "aviso": NOTICE,
        }
        for eid, _ in loaded.proofs():  # revoked while computing: nothing of it leaves
            _authorize(store, eid, "prova")
    return 0, data


# ---------------------------------------------------------------- command line


def run(args):
    options = dict(vars(args))
    operation = options.pop("operation")
    options.pop("command")
    trial_id = options.pop("trial_id")
    handlers = {
        "freeze": freeze,
        "open": open_trial,
        "next": next_item,
        "rate": rate,
        "close": close,
        "report": report,
    }
    return handlers[operation](trial_id, **options)


# F41-END
