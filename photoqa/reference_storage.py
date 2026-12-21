"""F38 ownership journal: durable registration precedes every content write."""

# F38-BEGIN
import hashlib
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from photoqa.core import QAError


def identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


class PrivateFiles:
    def __init__(self, root):
        self.root = root
        self.ancestors = {p: identity(p) for p in (root, *root.parents)}
        self.db = root / "ownership.sqlite3"
        self.check_root()
        self.check_sidecars()
        if not self.db.exists():
            fd = os.open(self.db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            with closing(sqlite3.connect(self.db)) as conn:
                conn.execute(
                    "CREATE TABLE objects (name TEXT PRIMARY KEY, logical TEXT, "
                    "eid TEXT, digest TEXT, dev INTEGER, ino INTEGER, complete INTEGER)"
                )
                conn.execute(
                    "CREATE TABLE statefiles (name TEXT PRIMARY KEY, dev INTEGER, ino INTEGER)"
                )
                conn.execute(
                    "CREATE TABLE grants (eid TEXT PRIMARY KEY, consent TEXT, revoked TEXT)"
                )
                conn.execute("PRAGMA user_version=3")
                conn.commit()
        self.db_identity = identity(self.db)
        with self.connection() as conn:
            if conn.execute("PRAGMA user_version").fetchone()[0] != 3:
                raise QAError("Journal inválido.")
            self.rows(conn)

    def check_root(self):
        for path, expected in self.ancestors.items():
            if path.is_symlink() or identity(path) != expected:
                raise QAError("Destino mudou; operação bloqueada.")
        objects = self.root / "objects"
        if objects.is_symlink():
            raise QAError("Objetos simbólicos recusados.")

    def check_sidecars(self):
        # DELETE journaling is durable. A sidecar surviving a crash requires manual
        # SQLite recovery after an operator verifies ownership; never auto-delete it.
        for suffix in ("-journal", "-wal", "-shm"):
            path = Path(str(self.db) + suffix)
            if path.exists() or path.is_symlink():
                raise QAError("Arquivo auxiliar inesperado; recuperação manual obrigatória.")

    @contextmanager
    def connection(self):
        self.check_root()
        self.check_sidecars()
        if (
            self.db.is_symlink()
            or identity(self.db) != self.db_identity
            or self.db.stat().st_nlink != 1
        ):
            raise QAError("Journal alterado.")
        conn = sqlite3.connect(self.db)
        try:
            yield conn
            conn.commit()
        except sqlite3.Error:
            raise QAError("Journal privado indisponível.") from None
        finally:
            conn.close()

    def remember_grants(self, grants):
        with self.connection() as conn:
            for eid, consent in grants.items():
                previous = conn.execute(
                    "SELECT consent,revoked FROM grants WHERE eid=?", (eid,)
                ).fetchone()
                if previous:
                    if previous[1] is not None or json.loads(previous[0]) != consent:
                        raise QAError("Concessão pendente divergente ou revogada.")
                else:
                    conn.execute(
                        "INSERT INTO grants VALUES (?,?,NULL)",
                        (eid, json.dumps(consent, sort_keys=True)),
                    )
            conn.commit()  # Durable consent precedes publication, but grants no access.

    def pending_grant(self, eid):
        with self.connection() as conn:
            row = conn.execute("SELECT consent FROM grants WHERE eid=?", (eid,)).fetchone()
            return json.loads(row[0]) if row else None

    def is_revoked(self, eid):
        with self.connection() as conn:
            row = conn.execute("SELECT revoked FROM grants WHERE eid=?", (eid,)).fetchone()
            return row is not None and row[0] is not None

    def mark_revoked(self, eid, dated):
        with self.connection() as conn:
            conn.execute("UPDATE grants SET revoked=? WHERE eid=?", (dated, eid))
            conn.commit()

    def rows(self, conn):
        rows = conn.execute(
            "SELECT name,logical,eid,digest,dev,ino,complete FROM objects"
        ).fetchall()
        for name, logical, eid, digest, dev, ino, complete in rows:
            if (
                not re.fullmatch(r"[a-f0-9]{32}", name)
                or not re.fullmatch(r"[ep][0-9]{3,12}", eid)
                or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or not isinstance(logical, str)
                or "/" in logical
                or "\\" in logical
                or type(dev) is not int
                or type(ino) is not int
                or complete not in (0, 1)
            ):
                raise QAError("Journal inválido.")
        return rows

    def publish(self, logical, eid, content):
        digest = hashlib.sha256(content).hexdigest()
        self.check_root()
        objects = self.root / "objects"
        objects.mkdir(mode=0o700, exist_ok=True)
        with self.connection() as conn:
            for name, key, _, expected, dev, ino, complete in self.rows(conn):
                if key != logical:
                    continue
                if expected != digest:
                    raise QAError("Conteúdo gerido divergente.")
                if not complete:
                    partial = objects / name
                    if partial.exists() or partial.is_symlink():
                        self.check_owned(partial, dev, ino)
                        partial.unlink()
                    conn.execute("DELETE FROM objects WHERE name=?", (name,))
                    conn.commit()
                    continue
                if key == logical and expected == digest and complete:
                    path = objects / name
                    self.check_owned(path, dev, ino)
                    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                        raise QAError("Objeto gerido alterado.")
                    return
            name = uuid.uuid4().hex
            path = objects / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                stat = os.fstat(fd)
                conn.execute(
                    "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
                    (name, logical, eid, digest, stat.st_dev, stat.st_ino),
                )
                conn.commit()  # Ownership is durable before any sensitive byte is written.
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                conn.execute("UPDATE objects SET complete=1 WHERE name=?", (name,))
                conn.commit()
            finally:
                os.close(fd)

    def check_owned(self, path, dev, ino):
        self.check_root()
        if path.is_symlink() or identity(path) != (dev, ino) or path.stat().st_nlink != 1:
            raise QAError("Artefato gerido alterado; preservado para revisão.")

    def discard(self, eid):
        removed = 0
        with self.connection() as conn:
            for name, _, owner, digest, dev, ino, complete in self.rows(conn):
                if owner != eid:
                    continue
                path = self.root / "objects" / name
                if path.exists() or path.is_symlink():
                    self.check_owned(path, dev, ino)
                    if complete and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                        raise QAError("Artefato gerido alterado; preservado para revisão.")
                    path.unlink()
                conn.execute("DELETE FROM objects WHERE name=?", (name,))
                conn.commit()
                removed += 1
        return removed

    def save_json(self, state):
        self.check_root()
        target = self.root / "state.json"
        if target.exists() and (target.is_symlink() or target.stat().st_nlink != 1):
            raise QAError("Estado alterado.")
        name = "state-" + uuid.uuid4().hex
        temp = self.root / name
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        stat = os.fstat(fd)
        try:
            with self.connection() as conn:
                conn.execute(
                    "INSERT INTO statefiles VALUES (?,?,?)", (name, stat.st_dev, stat.st_ino)
                )
                conn.commit()
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            self.check_root()
            temp.replace(target)
        finally:
            os.close(fd)
            self.clear_statefiles()

    def clear_statefiles(self):
        with self.connection() as conn:
            rows = conn.execute("SELECT name,dev,ino FROM statefiles").fetchall()
            for name, dev, ino in rows:
                if (
                    not isinstance(name, str)
                    or not re.fullmatch("state-[a-f0-9]{32}", name)
                    or type(dev) is not int
                    or type(ino) is not int
                ):
                    raise QAError("Journal inválido.")
                path = self.root / name
                if path.exists() or path.is_symlink():
                    self.check_owned(path, dev, ino)
                    path.unlink()
                conn.execute("DELETE FROM statefiles WHERE name=?", (name,))
                conn.commit()


# F38-END
