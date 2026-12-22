"""F38: private, explicit reference intake. Never logs source paths or metadata."""

# F38-BEGIN
import hashlib
import io
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from PIL import Image

from photoqa.core import QAError
from photoqa.reference_storage import PrivateFiles

PURPOSES = {"receber", "manter", "inspecionar", "medir", "calibrar", "copiar_trabalho", "descartar"}
PARTITIONS = {"desenvolvimento", "calibracao", "reserva_cega"}


def neutral(value):
    if not isinstance(value, str) or not re.fullmatch(r"[ep][0-9]{3,12}", value):
        raise QAError("Identificador neutro inválido.")
    return value


def dated(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError
    except (ValueError, TypeError):
        raise QAError("Data inválida.") from None
    return value


def relative(root, value):
    if not isinstance(value, str) or "\\" in value or ":" in value:
        raise QAError("Caminho relativo inválido.")
    parts = PurePosixPath(value).parts
    if not parts or PurePosixPath(value).is_absolute() or any(p in {".", ".."} for p in parts):
        raise QAError("Caminho relativo inválido.")
    path = root
    for part in parts:
        path = path / part
        if path.is_symlink():
            raise QAError("Vínculo simbólico recusado.")
    if not path.is_relative_to(root) or not path.is_file() or path.stat().st_nlink != 1:
        raise QAError("Arquivo regular exclusivo obrigatório.")
    return path


def candidates(keys):
    """Pure helper: keys map neutral unit IDs to lists of relative before/after paths."""
    return {
        key: {"antes": value["antes"][0], "depois": value["depois"][0]}
        for key, value in keys.items()
        if len(value.get("antes", [])) == len(value.get("depois", [])) == 1
    }


def xmp_fields(path):
    """Only numeric develop settings; sidecars never copied as-is."""
    if path.stat().st_size > 65536:
        raise QAError("XMP excede limite.")
    data = path.read_bytes()
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise QAError("XMP deve ser UTF-8.") from None
    if b"<!" in data or b"\x00" in data:
        raise QAError("XMP inseguro.")
    root = ElementTree.fromstring(data)
    allowed = {
        "Exposure2012",
        "Contrast2012",
        "Temperature",
        "Tint",
        "Highlights2012",
        "Shadows2012",
        "Whites2012",
        "Blacks2012",
    }
    result = {}
    for element in root.iter():
        for key, value in element.attrib.items():
            name = key.removeprefix("{http://ns.adobe.com/camera-raw-settings/1.0/}")
            if name in allowed and re.fullmatch(r"-?\d{1,6}(\.\d{1,6})?", value):
                result[name] = value
    return result


def validate_state(state):
    """Reject untrusted persisted values before exposing metadata or deleting anything."""
    try:
        if (
            set(state) != {"version", "ensaios", "arquivos", "revoked", "receipts"}
            or type(state["version"]) is not int
            or state["version"] != 1
        ):
            raise ValueError
        for name in ("ensaios", "arquivos", "revoked"):
            if not isinstance(state[name], dict):
                raise TypeError
        for eid, grant in state["ensaios"].items():
            neutral(eid)
            if (
                set(grant) != {"particao", "permissions", "granted_at", "external_copy_limit_ack"}
                or grant["particao"] not in PARTITIONS
                or grant["external_copy_limit_ack"] is not True
                or not isinstance(grant["permissions"], list)
                or not all(isinstance(p, str) and p in PURPOSES for p in grant["permissions"])
            ):
                raise ValueError
            dated(grant["granted_at"])
        for eid, revoked in state["revoked"].items():
            if eid not in state["ensaios"]:
                raise ValueError
            dated(revoked)
        for key, row in state["arquivos"].items():
            eid = neutral(row["ensaio_id"])
            if eid not in state["ensaios"] or not re.fullmatch("[a-f0-9]{64}", row["sha256"]):
                raise ValueError
            if row.get("artifact") is True:
                if (
                    set(row) != {"ensaio_id", "sha256", "artifact"}
                    or key != f"{eid}-artifact-{row['sha256']}"
                ):
                    raise ValueError
                continue
            if set(row) != {
                "ensaio_id",
                "pair_id",
                "role",
                "size",
                "sha256",
                "format",
                "width",
                "height",
                "icc",
                "xmp",
            }:
                raise ValueError
            pid = neutral(row["pair_id"])
            if (
                row["role"] not in {"antes", "depois"}
                or row["format"] not in {"JPEG", "NEF"}
                or key != f"{eid}-{pid}-{row['role']}-{row['format']}"
            ):
                raise ValueError
            for field in ("size", "width", "height"):
                if type(row[field]) is not int or row[field] <= 0:
                    raise ValueError
            if row["icc"] is not None and not re.fullmatch("[a-f0-9]{64}", row["icc"]):
                raise ValueError
            side = row["xmp"]
            if side not in ({"status": "ausente"}, {"status": "inválido"}):
                if set(side) != {"status", "fields"} or side["status"] != "fornecido":
                    raise ValueError
                for name, value in side["fields"].items():
                    if name not in {
                        "Exposure2012",
                        "Contrast2012",
                        "Temperature",
                        "Tint",
                        "Highlights2012",
                        "Shadows2012",
                        "Whites2012",
                        "Blacks2012",
                    } or not re.fullmatch(r"-?\d{1,6}(\.\d{1,6})?", value):
                        raise ValueError
        if not isinstance(state["receipts"], list):
            raise TypeError
        for receipt in state["receipts"]:
            if receipt.get("conteudo") is not False:
                raise ValueError
            if receipt.get("status") == "quarentena":
                if set(receipt) != {"status", "conteudo", "reason", "counts"} or receipt[
                    "reason"
                ] not in {
                    "hash_divergente",
                    "par_incompleto",
                    "permissao",
                    "repetido",
                    "concessao_divergente",
                    "manifesto_invalido",
                }:
                    raise ValueError
                if set(receipt["counts"]) != {
                    "antes",
                    "depois",
                    "pares_completos",
                    "ausentes",
                    "repetidos",
                    "invalidos",
                }:
                    raise ValueError
                if any(
                    v is not None and (type(v) is not int or v < 0)
                    for v in receipt["counts"].values()
                ):
                    raise ValueError
            else:
                if (
                    set(receipt) != {"ensaio_id", "date", "removed", "external_copies", "conteudo"}
                    or receipt["ensaio_id"] not in state["ensaios"]
                    or receipt["external_copies"] != "fora do controle"
                    or type(receipt["removed"]) is not int
                    or receipt["removed"] < 0
                ):
                    raise ValueError
                dated(receipt["date"])
    except (KeyError, ValueError, TypeError, AttributeError):
        raise QAError("Estado privado inválido; nenhuma operação autorizada.") from None


class ReferenceStore:
    def __init__(self, destination, repository):
        raw = Path(destination).absolute()
        if any(p.is_symlink() for p in (raw, *raw.parents)):
            raise QAError("Destino simbólico recusado.")
        self.root = raw.resolve()
        repo = Path(repository).resolve()
        if (
            self.root.is_relative_to(repo)
            or repo.is_relative_to(self.root)
            or any((p / ".git").exists() for p in (self.root, *self.root.parents))
        ):
            raise QAError("Destino deve ficar fora do repositório.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and self.root.stat().st_mode & 0o077:
            raise QAError("Destino exige acesso privado.")
        try:
            self.files = PrivateFiles(self.root)
        except (OSError, sqlite3.Error):
            raise QAError("Journal privado indisponível.") from None

    @contextmanager
    def locked(self):
        self.files.check_root()
        lock = self.root / "lock"
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            raise QAError(
                "Destino ocupado; verificar interrupção antes de remover trava."
            ) from None
        try:
            os.close(fd)
            self.files.clear_statefiles()
            yield
        except (
            OSError,
            TypeError,
            KeyError,
            ElementTree.ParseError,
            ValueError,
            sqlite3.Error,
        ) as error:
            if isinstance(error, QAError):
                raise
            raise QAError("Referência inválida ou operação privada indisponível.") from None
        finally:
            self.files.check_root()
            lock.unlink()

    def _load(self):
        path = self.root / "state.json"
        if path.is_symlink() or path.exists() and path.stat().st_nlink != 1:
            raise QAError("Estado simbólico recusado.")
        state = (
            json.loads(path.read_text("utf-8"))
            if path.exists()
            else {"version": 1, "ensaios": {}, "arquivos": {}, "revoked": {}, "receipts": []}
        )
        validate_state(state)
        return state

    def _save(self, state):
        validate_state(state)
        self.files.save_json(state)

    def require(self, ensaio, purpose, partition=None):
        with self.locked():
            state = self._load()
            self._require(state, neutral(ensaio), purpose)
            if partition is not None and state["ensaios"][ensaio]["particao"] != partition:
                raise QAError("Partição incompatível com a operação.")
            return {"allowed": True, "particao": state["ensaios"][ensaio]["particao"]}

    def _require(self, state, ensaio, purpose):
        if (
            purpose == "calibrar"
            and state["ensaios"].get(ensaio, {}).get("particao") == "reserva_cega"
        ):
            raise QAError("Reserva cega não permite calibração.")
        if purpose not in PURPOSES or ensaio in state["revoked"] or self.files.is_revoked(ensaio):
            raise QAError("Finalidade bloqueada.")
        if purpose not in state["ensaios"].get(ensaio, {}).get("permissions", []):
            raise QAError("Permissão específica obrigatória.")

    def artifact(self, ensaio, purpose, content):
        """Create managed derivative/index/cache; never accept arbitrary deletion paths."""
        with self.locked():
            state = self._load()
            eid = neutral(ensaio)
            self._require(state, eid, purpose)
            if purpose not in {"medir", "copiar_trabalho"} or not isinstance(content, bytes):
                raise QAError("Finalidade de artefato inválida.")
            digest = hashlib.sha256(content).hexdigest()
            key = f"{eid}-artifact-{digest}"
            self.files.publish(key, eid, content)
            state["arquivos"][key] = {"ensaio_id": eid, "sha256": digest, "artifact": True}
            self._save(state)
            return {"sha256": digest}

    def status(self):
        with self.locked():
            state = self._load()
            blocked = set(state["revoked"]) | {
                eid for eid in state["ensaios"] if self.files.is_revoked(eid)
            }
            return {
                "arquivos": len(state["arquivos"]),
                "ensaios": len(state["ensaios"]),
                "revogados": len(blocked),
                "receipts": state["receipts"],
                "manifest": [
                    r
                    for r in state["arquivos"].values()
                    if r["ensaio_id"] not in blocked
                    and "inspecionar" in state["ensaios"][r["ensaio_id"]]["permissions"]
                ],
                "antes": sum(r.get("role") == "antes" for r in state["arquivos"].values()),
                "depois": sum(r.get("role") == "depois" for r in state["arquivos"].values()),
                "pares_completos": len(
                    {
                        (r["ensaio_id"], r["pair_id"])
                        for r in state["arquivos"].values()
                        if "pair_id" in r
                    }
                ),
            }

    def intake(self, manifest, source):
        with self.locked():
            state = self._load()
            try:
                return self._intake(state, manifest, Path(source))
            except (QAError, OSError, KeyError, TypeError, ValueError) as error:
                codes = {
                    "Conteúdo divergente.": "hash_divergente",
                    "Par incompleto.": "par_incompleto",
                    "Permissão específica obrigatória.": "permissao",
                    "Arquivo ou vínculo repetido.": "repetido",
                    "Concessão ou partição divergente.": "concessao_divergente",
                }
                counts = {
                    k: None
                    for k in (
                        "antes",
                        "depois",
                        "pares_completos",
                        "ausentes",
                        "repetidos",
                        "invalidos",
                    )
                }
                rows = manifest.get("arquivos") if isinstance(manifest, dict) else None
                if isinstance(rows, list) and all(isinstance(r, dict) for r in rows):
                    counts["antes"] = sum(r.get("role") == "antes" for r in rows)
                    counts["depois"] = sum(r.get("role") == "depois" for r in rows)
                    groups = {}
                    for row in rows:
                        if isinstance(row.get("pair_id"), str) and isinstance(
                            row.get("ensaio_id"), str
                        ):
                            groups.setdefault((row["ensaio_id"], row["pair_id"]), set()).add(
                                str(row.get("role"))
                            )
                    counts["pares_completos"] = sum(
                        v == {"antes", "depois"} for v in groups.values()
                    )
                    counts["ausentes"] = sum(v != {"antes", "depois"} for v in groups.values())
                reason = codes.get(str(error), "manifesto_invalido")
                counts["invalidos"] = 1
                if reason == "repetido":
                    counts["repetidos"] = 1
                state["receipts"].append(
                    {"status": "quarentena", "conteudo": False, "reason": reason, "counts": counts}
                )
                self._save(state)
                raise QAError("Lote em quarentena; revisar manifesto e permissões.") from None

    def _intake(self, state, manifest, source):
        if any(p.is_symlink() for p in (source, *source.parents)):
            raise QAError("Fonte simbólica recusada.")
        source = source.resolve()
        if source.is_relative_to(self.root) or self.root.is_relative_to(source):
            raise QAError("Fonte e destino devem ser separados.")
        if (
            type(manifest["version"]) is not int
            or manifest["version"] != 1
            or manifest["correspondencias_confirmadas"] is not True
        ):
            raise QAError("Manifesto ou correspondências inválidos.")
        proposed = json.loads(json.dumps(state))
        seen = set()
        for grant in manifest["ensaios"]:
            eid = neutral(grant["ensaio_id"])
            if eid in seen or eid in state["revoked"]:
                raise QAError("Ensaio duplicado ou revogado.")
            seen.add(eid)
            if grant["particao"] not in PARTITIONS or grant["external_copy_limit_ack"] is not True:
                raise QAError("Partição ou ciência de limites obrigatória.")
            dated(grant["granted_at"])
            if not set(grant["permissions"]) <= PURPOSES:
                raise QAError("Finalidade inválida.")
            clean = {
                k: grant[k]
                for k in ("particao", "permissions", "granted_at", "external_copy_limit_ack")
            }
            if eid in state["ensaios"] and state["ensaios"][eid] != clean:
                raise QAError("Concessão ou partição divergente.")
            proposed["ensaios"][eid] = clean
            for purpose in ("receber", "manter", "inspecionar"):
                self._require(proposed, eid, purpose)
        rows, groups, identities, paths = [], {}, set(), set()
        repeated = 0
        for row in manifest["arquivos"]:
            eid, pid = neutral(row["ensaio_id"]), neutral(row["pair_id"])
            if eid not in seen or row["role"] not in {"antes", "depois"}:
                raise QAError("Vínculo inválido.")
            fmt = row["format"]
            if fmt not in {"JPEG", "NEF"} or row["role"] == "depois" and fmt != "JPEG":
                raise QAError("Formato inválido.")
            key = f"{eid}-{pid}-{row['role']}-{fmt}"
            path = relative(source, row["path"])
            identity = (path.stat().st_dev, path.stat().st_ino)
            if key in identities or identity in paths:
                raise QAError("Arquivo ou vínculo repetido.")
            identities.add(key)
            paths.add(identity)
            blob = path.read_bytes()
            digest = hashlib.sha256(blob).hexdigest()
            if len(blob) != row["size"] or digest != row["sha256"]:
                raise QAError("Conteúdo divergente.")
            if fmt == "JPEG":
                with Image.open(io.BytesIO(blob)) as image:
                    image.load()
                    dims = image.size
                    icc = (
                        hashlib.sha256(image.info["icc_profile"]).hexdigest()
                        if image.info.get("icc_profile")
                        else None
                    )
                    if image.format not in {"JPEG", "MPO"}:  # MPO: JPEG plus previews
                        raise QAError("JPEG inválido.")
            else:
                import rawpy

                # NEF uses TIFF container plus Nikon manufacturer; reject other RAW containers.
                try:
                    with Image.open(io.BytesIO(blob)) as header:
                        if (
                            path.suffix.lower() != ".nef"
                            or header.format != "TIFF"
                            or 50706 in header.tag_v2
                            or str(header.getexif().get(271, "")).strip() != "NIKON CORPORATION"
                        ):
                            raise QAError("NEF inválido.")
                    with rawpy.imread(io.BytesIO(blob)) as raw:
                        dims = (raw.sizes.width, raw.sizes.height)
                        icc = None
                except (rawpy.LibRawError, OSError, ValueError):
                    raise QAError("NEF inválido.") from None
            if dims != (row["width"], row["height"]) or icc != row["icc"]:
                raise QAError("Geometria ou ICC divergente.")
            sidecar = {"status": "ausente"}
            if row.get("xmp"):
                try:
                    sidecar = {
                        "status": "fornecido",
                        "fields": xmp_fields(relative(source, row["xmp"])),
                    }
                except (QAError, OSError, ElementTree.ParseError):
                    sidecar = {"status": "inválido"}
            clean = {
                k: row[k]
                for k in (
                    "ensaio_id",
                    "pair_id",
                    "role",
                    "size",
                    "sha256",
                    "format",
                    "width",
                    "height",
                    "icc",
                )
            }
            clean["xmp"] = sidecar
            previous = proposed["arquivos"].get(key)
            if previous and previous != clean:
                raise QAError("Referência já cadastrada diverge.")
            repeated += bool(previous)
            proposed["arquivos"][key] = clean
            groups.setdefault((eid, pid), set()).add(row["role"])
            rows.append((key, path, digest))
        if not rows or any(roles != {"antes", "depois"} for roles in groups.values()):
            raise QAError("Par incompleto.")
        validate_state(proposed)
        self.files.remember_grants({eid: proposed["ensaios"][eid] for eid in seen})
        for key, path, digest in rows:
            blob = path.read_bytes()
            if hashlib.sha256(blob).hexdigest() != digest:
                raise QAError("Fonte mudou durante recepção.")
            self.files.publish(key, proposed["arquivos"][key]["ensaio_id"], blob)
        self._save(proposed)
        return {
            "arquivos": len(rows),
            "antes": sum(r["role"] == "antes" for r in manifest["arquivos"]),
            "depois": sum(r["role"] == "depois" for r in manifest["arquivos"]),
            "pares_completos": len(groups),
            "ausentes": 0,
            "invalidos": 0,
            "repetidos": repeated,
        }

    def revoke(self, ensaio, revoked_at):
        with self.locked():
            state = self._load()
            eid = neutral(ensaio)
            dated(revoked_at)
            if eid not in state["ensaios"]:
                pending = self.files.pending_grant(eid)
                if pending is None:
                    raise QAError("Ensaio desconhecido.")
                state["ensaios"][eid] = pending
                validate_state(state)
            if revoked_at < state["ensaios"][eid]["granted_at"]:
                raise QAError("Revogação antecede concessão.")
            self.files.mark_revoked(eid, revoked_at)
            state["revoked"][eid] = revoked_at
            self._save(state)  # Block operations even if removal is interrupted.
            removed = 0
            if "descartar" in state["ensaios"][eid]["permissions"]:
                removed = self.files.discard(eid)
                state["arquivos"] = {
                    k: r for k, r in state["arquivos"].items() if r["ensaio_id"] != eid
                }
            receipt = {
                "ensaio_id": eid,
                "date": revoked_at,
                "removed": removed,
                "external_copies": "fora do controle",
                "conteudo": False,
            }
            state["receipts"].append(receipt)
            self._save(state)
            return receipt

    # F39-BEGIN
    def ensaio_snapshot(self, ensaio=None, *, purposes=("inspecionar", "medir"), partition=None):
        with self.files._journal_mutex():
            self.files.check_root()
            store_lock = self.root / "lock"
            if os.path.lexists(store_lock):
                raise QAError("Destino ocupado; verificar interrupção antes de remover trava.")
            state = self._load()
            if ensaio is not None:
                eid = neutral(ensaio)
            else:
                active = [
                    key
                    for key in sorted(state["ensaios"])
                    if key not in state["revoked"] and not self.files.is_revoked(key)
                ]
                if len(active) != 1:
                    raise QAError("Informe --ensaio para selecionar um ensaio autorizado.")
                eid = active[0]
            if eid not in state["ensaios"]:
                raise QAError("Ensaio desconhecido.")
            for purpose in purposes:
                self._require(state, eid, purpose)
            grant = state["ensaios"][eid]
            if partition is not None and grant["particao"] != partition:
                raise QAError("Partição incompatível com a operação.")
            rows = {
                key: dict(row)
                for key, row in sorted(state["arquivos"].items())
                if row["ensaio_id"] == eid and not row.get("artifact")
            }
            canonical = json.dumps(
                {"ensaio_id": eid, "grant": grant, "arquivos": rows},
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
            return {
                "ensaio_id": eid,
                "particao": grant["particao"],
                "grant": dict(grant),
                "manifest_sha256": hashlib.sha256(canonical).hexdigest(),
                "arquivos": rows,
            }

    # F39-END


# F38-END
