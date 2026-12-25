"""F43: an SQLite connection left open fails the suite."""

import gc
import subprocess
import sys
import weakref
from pathlib import Path

import pytest

from fotolote import session

ROOT = Path(__file__).resolve().parents[1]

LEAKS = {
    "solta_no_teste": """
import sqlite3

def test_vaza():
    conn = sqlite3.connect(":memory:")
    del conn
""",
    "with_nao_fecha": """
import sqlite3

def test_vaza():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("SELECT 1")
""",
    "presa_em_ciclo_ate_o_fim": """
import gc, sqlite3

def test_vaza():
    gc.disable()
    ring = [sqlite3.connect(":memory:")]
    ring.append(ring)
""",
}


@pytest.mark.parametrize("leak", LEAKS)
def test_a_leaked_connection_fails_the_run(tmp_path, leak):
    probe = tmp_path / "test_probe.py"
    probe.write_text(LEAKS[leak], encoding="utf8")
    command = [sys.executable, "-m", "pytest", "-c", str(ROOT / "pyproject.toml")]
    command += ["--rootdir", str(tmp_path), "-p", "no:cacheprovider", "-q", str(probe)]
    done = subprocess.run(command, cwd=tmp_path, check=False, capture_output=True, timeout=120)
    output = (done.stdout + done.stderr).decode("utf8", errors="replace")
    assert done.returncode != 0, output
    assert "unclosed database" in output, output


def test_a_forgotten_session_database_can_still_be_reported(tmp_path):
    """The decision watcher must not keep its own connection alive, out of the collector's sight."""
    held = [session._open_db(tmp_path / "revisao.sqlite")]
    alive = weakref.ref(held[0])

    def forget():
        held.clear()
        gc.collect()

    with pytest.warns(ResourceWarning, match="unclosed database"):
        forget()
    assert alive() is None
