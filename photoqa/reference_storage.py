"""F38 ownership journal: durable registration precedes every content write."""

# F38-BEGIN
import hashlib
import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from photoqa.core import QAError

# L10-BEGIN
SNAPSHOT_PREFIX_RE = re.compile(
    r"batch:[bl][0-9]{3,12}|(?:style|trial:t[0-9]{3,12}):(?P<eid>[ep][0-9]{3,12})"
)
OBJECT_NAME_RE = re.compile(r"[a-f0-9]{32}(\.jpg)?")  # managed files may be viewable
FILE_LOGICAL_RE = re.compile(r"(?=[^/]{1,160}$)[a-z][a-z0-9_-]*(:[a-z0-9_-]+)+")
MANAGED_KINDS = ("batch", "style", "trial")
# L10-END


def identity(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino


class PrivateFiles:
    def __init__(self, root):
        self.root = root
        self.ancestors = {p: identity(p) for p in (root, *root.parents)}
        self.db = root / "ownership.sqlite3"
        self._db_lock = threading.RLock()
        self._lock_depth = threading.local()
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

    # F39-BEGIN
    @contextmanager
    def _journal_mutex(self):
        with self._db_lock:
            depth = getattr(self._lock_depth, "count", 0)
            if depth > 0:
                self._lock_depth.count = depth + 1
                try:
                    yield
                finally:
                    self._lock_depth.count = depth
                return
            self.check_root()
            lock_path = self.root / "journal.lock"
            if os.path.lexists(lock_path) and lock_path.is_symlink():
                raise QAError("Trava de journal simbólica recusada.")
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX)
                self._lock_depth.count = 1
                try:
                    yield
                finally:
                    self._lock_depth.count = 0
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    # F39-END

    @contextmanager
    def connection(self, *, immediate=False):
        with self._journal_mutex():
            self.check_root()
            self.check_sidecars()
            if (
                self.db.is_symlink()
                or identity(self.db) != self.db_identity
                or self.db.stat().st_nlink != 1
            ):
                raise QAError("Journal alterado.")
            try:
                conn = sqlite3.connect(self.db, isolation_level=None if immediate else "")
            except sqlite3.Error:
                raise QAError("Journal privado indisponível.") from None
            try:
                if immediate:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
                if immediate:
                    if conn.in_transaction:
                        conn.execute("COMMIT")
                else:
                    conn.commit()
            except sqlite3.Error:
                if immediate and conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise QAError("Journal privado indisponível.") from None
            except Exception:
                if immediate and conn.in_transaction:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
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
                not OBJECT_NAME_RE.fullmatch(name)  # L10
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
        try:
            if path.is_symlink() or identity(path) != (dev, ino) or path.stat().st_nlink != 1:
                raise QAError("Artefato gerido alterado; preservado para revisão.")
        except OSError:
            raise QAError("Artefato gerido ausente ou inacessível.") from None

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
            os.close(fd)
            fd = None
            self.check_root()
            temp.replace(target)
        finally:
            if fd is not None:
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

    # F39-BEGIN
    def _managed_entry(self, conn, logical, eid, expected_digest):
        matches = [
            row for row in self.rows(conn) if row[1] == logical and row[2] == eid and row[6] == 1
        ]
        if len(matches) != 1:
            raise QAError("Objeto gerido ausente ou ambíguo.")
        name, _, _, digest, dev, ino, _ = matches[0]
        if digest != expected_digest:
            raise QAError("Conteúdo gerido divergente.")
        path = self.root / "objects" / name
        self.check_owned(path, dev, ino)
        return path, dev, ino

    def resolve_managed(self, logical, eid, expected_digest):
        self.check_root()
        with self.connection() as conn:
            return self._managed_entry(conn, logical, eid, expected_digest)

    def read_resolved(self, entry, expected_digest):
        path, dev, ino = entry
        self.check_owned(path, dev, ino)
        try:
            data = path.read_bytes()
        except OSError:
            raise QAError("Objeto gerido indisponível.") from None
        if hashlib.sha256(data).hexdigest() != expected_digest:
            raise QAError("Objeto gerido alterado.")
        return data

    def read_managed(self, logical, eid, expected_digest):
        entry = self.resolve_managed(logical, eid, expected_digest)
        return self.read_resolved(entry, expected_digest)

    def verify_managed(self, logical, eid, expected_digest):
        return len(self.read_managed(logical, eid, expected_digest))

    def _snapshot_rows(self, conn, prefix):
        if not SNAPSHOT_PREFIX_RE.fullmatch(prefix):  # L10
            raise QAError("Identificador neutro de lote inválido.")
        pattern = re.compile(rf"^{re.escape(prefix)}:([0-9]{{12}})$")
        found = []
        for row in self.rows(conn):
            match = pattern.fullmatch(row[1])
            if match:
                found.append((int(match[1]), row))
        found.sort(key=lambda item: item[0])
        return found

    def save_managed_snapshot(self, prefix, eid, content):
        if not isinstance(content, bytes):
            raise QAError("Estado de lote inválido.")
        # L10-BEGIN
        match = SNAPSHOT_PREFIX_RE.fullmatch(prefix)
        if match and match["eid"] not in (None, eid):
            raise QAError("Estado pertence a outro ensaio.")
        # L10-END
        self.check_root()
        objects = self.root / "objects"
        objects.mkdir(mode=0o700, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest()
        with self.connection(immediate=True) as conn:
            if self._is_revoked_conn(conn, eid):
                raise QAError("Finalidade bloqueada.")
            existing = self._snapshot_rows(conn, prefix)
            for _, row in existing:
                if row[2] != eid:
                    raise QAError("Lote pertence a outro ensaio.")
            next_seq = existing[-1][0] + 1 if existing else 1
            logical = f"{prefix}:{next_seq:012d}"
            name = uuid.uuid4().hex
            path = objects / name
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            registered = False
            try:
                stat = os.fstat(fd)
                conn.execute(
                    "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
                    (name, logical, eid, digest, stat.st_dev, stat.st_ino),
                )
                conn.execute("COMMIT")
                registered = True
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                conn.execute("BEGIN IMMEDIATE")
                if self._is_revoked_conn(conn, eid):
                    raise QAError("Finalidade bloqueada.")
                conn.execute("UPDATE objects SET complete=1 WHERE name=?", (name,))
                conn.execute("COMMIT")
            except Exception:
                os.close(fd)
                if not registered and path.exists() and not path.is_symlink():
                    path.unlink(missing_ok=True)
                raise
            os.close(fd)
            for _, old_row in existing:
                old_name, _, _, _, old_dev, old_ino, _ = old_row
                old_path = objects / old_name
                if old_path.exists() or old_path.is_symlink():
                    self.check_owned(old_path, old_dev, old_ino)
                    old_path.unlink()
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM objects WHERE name=?", (old_name,))
                conn.execute("COMMIT")
        return {"seq": next_seq, "bytes": len(content), "sha256": digest}

    def _is_revoked_conn(self, conn, eid):
        row = conn.execute("SELECT revoked FROM grants WHERE eid=?", (eid,)).fetchone()
        return row is not None and row[0] is not None

    def load_managed_snapshot(self, prefix, *, cleanup_incomplete=False):
        self.check_root()
        objects = self.root / "objects"
        with self.connection(immediate=cleanup_incomplete) as conn:
            entries = self._snapshot_rows(conn, prefix)
            if not entries:
                return None
            owners = {row[2] for _, row in entries}
            if len(owners) != 1:
                raise QAError("Lote com proprietários divergentes.")
            owner_eid = next(iter(owners))
            can_clean = cleanup_incomplete and not self._is_revoked_conn(conn, owner_eid)
            complete = [(seq, row) for seq, row in entries if row[6] == 1]
            incomplete = [(seq, row) for seq, row in entries if row[6] == 0]
            if can_clean:
                for _, row in incomplete:
                    old_name, _, _, _, dev, ino, _ = row
                    old_path = objects / old_name
                    if old_path.exists() or old_path.is_symlink():
                        self.check_owned(old_path, dev, ino)
                        old_path.unlink()
                    conn.execute("DELETE FROM objects WHERE name=?", (old_name,))
            if not complete:
                return None
            _, latest = complete[-1]
            superseded = complete[:-1]
            name, _, owner, digest, dev, ino, _ = latest
            path = objects / name
            self.check_owned(path, dev, ino)
            try:
                data = path.read_bytes()
            except OSError:
                raise QAError("Estado do lote indisponível.") from None
            if hashlib.sha256(data).hexdigest() != digest:
                raise QAError("Estado do lote alterado ou truncado.")
            if can_clean:
                for _, row in superseded:
                    old_name, _, _, _, old_dev, old_ino, _ = row
                    old_path = objects / old_name
                    if old_path.exists() or old_path.is_symlink():
                        self.check_owned(old_path, old_dev, old_ino)
                        old_path.unlink()
                    conn.execute("DELETE FROM objects WHERE name=?", (old_name,))
            return owner, data

    # F39-END

    # L10-BEGIN
    def managed_prefixes(self, kind):
        """Read-only list of (prefix, ensaio) that have a confirmed snapshot."""
        if kind not in MANAGED_KINDS:
            raise QAError("Tipo de estado inválido.")
        pattern = re.compile(rf"({kind}:.+):[0-9]{{12}}")
        with self.connection() as conn:
            found = {
                (match[1], row[2])
                for row in self.rows(conn)
                if row[6] == 1
                and (match := pattern.fullmatch(row[1]))
                and SNAPSHOT_PREFIX_RE.fullmatch(match[1])
            }
        return sorted(found)

    def _check_file_logical(self, logical, eid):
        if (
            not isinstance(logical, str)
            or not FILE_LOGICAL_RE.fullmatch(logical)
            or re.search(r":[0-9]{12}$", logical)  # reserved for snapshots
        ):
            raise QAError("Nome lógico inválido.")
        parts = logical.split(":")
        owner = {"style": parts[1:2], "trial": parts[2:3]}.get(parts[0])
        if owner is not None and owner != [eid]:
            raise QAError("Objeto pertence a outro ensaio.")

    def managed_file_name(self, logical, eid):
        """Name under objects/ of a confirmed managed file, or None."""
        self.check_root()
        with self.connection() as conn:
            for name, key, owner, _, dev, ino, complete in self.rows(conn):
                if key == logical and owner == eid and complete == 1 and name.endswith(".jpg"):
                    self.check_owned(self.root / "objects" / name, dev, ino)
                    return name
        return None

    def save_managed_file(self, logical, eid, content, suffix=".jpg"):
        """Managed object with a viewable name; discard(eid) reaches it like any other."""
        self._check_file_logical(logical, eid)
        if suffix != ".jpg" or not isinstance(content, bytes):
            raise QAError("Arquivo gerido inválido.")
        self.check_root()
        objects = self.root / "objects"
        objects.mkdir(mode=0o700, exist_ok=True)
        digest = hashlib.sha256(content).hexdigest()
        # The journal mutex is held for the whole block, so revocation cannot interleave.
        with self.connection(immediate=True) as conn:
            if self._is_revoked_conn(conn, eid):
                raise QAError("Finalidade bloqueada.")
            for name, key, owner, expected, dev, ino, complete in self.rows(conn):
                if key != logical:
                    continue
                path = objects / name
                if owner != eid or complete and expected != digest:
                    raise QAError("Conteúdo gerido divergente.")
                if complete:
                    self.check_owned(path, dev, ino)
                    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                        raise QAError("Objeto gerido alterado.")
                    return name
                if path.exists() or path.is_symlink():
                    self.check_owned(path, dev, ino)
                    path.unlink()
                conn.execute("DELETE FROM objects WHERE name=?", (name,))
            name = uuid.uuid4().hex + suffix
            fd = os.open(objects / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                stat = os.fstat(fd)
                conn.execute(
                    "INSERT INTO objects VALUES (?,?,?,?,?,?,0)",
                    (name, logical, eid, digest, stat.st_dev, stat.st_ino),
                )
                conn.execute("COMMIT")  # ownership is durable before any sensitive byte
                with os.fdopen(fd, "wb", closefd=False) as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                conn.execute("BEGIN IMMEDIATE")
                if self._is_revoked_conn(conn, eid):
                    raise QAError("Finalidade bloqueada.")
                conn.execute("UPDATE objects SET complete=1 WHERE name=?", (name,))
            finally:
                os.close(fd)
        return name

    # L10-END


# F38-END
