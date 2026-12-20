import json
import subprocess
import sys
from pathlib import Path

import pytest

from harness.catalog import catalog, validate
from harness.run import advance, new_run, read_run, save

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = {"F01": {"deps": [], "state": "Proposta"}, "F02": {"deps": ["F01"], "state": "Proposta"}}


def test_catalog():
    items = catalog(ROOT)
    assert items["F01"]["deps"] == []
    assert items["F02"]["deps"] == ["F01"]
    assert len(items) >= 20


@pytest.mark.parametrize("ids", [[], ["F02"], ["F99"], ["F01", "F01"], ["F02", "F01"]])
def test_wrong_order(ids):
    with pytest.raises(ValueError):
        new_run(ids, SAMPLE)


def test_cycle(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/INDEX.md").write_text(
        "| [F01](features/F01.md) | Foo | F01 | Proposta |", encoding="utf8"
    )
    with pytest.raises(ValueError, match="ciclo"):
        catalog(tmp_path)


def test_resume_and_block(tmp_path):
    run = new_run(["F01", "F02"], SAMPLE)
    save(tmp_path, run)
    assert read_run(tmp_path) == run
    blocked = advance(run, "block", "motor ausente")
    assert blocked["blocked"]
    with pytest.raises(ValueError):
        advance(blocked, "plan", "escopo")
    assert advance(blocked, "resume", "resolvido")["next"] == "plan"
    with pytest.raises(ValueError):
        advance(run, "verify", "fora de ordem")
    with pytest.raises(ValueError):
        advance(run, "plan", " ")


def test_complete():
    run = new_run(["F01", "F02"], SAMPLE)
    for key in ["F01", "F02"]:
        for event in ["plan", "red", "build", "verify", "review", "docs"]:
            assert run["current"] == key
            run = advance(run, event, "evidência sintética")
    assert run["next"] == "done"
    assert len(run["history"]) == 12
    with pytest.raises(ValueError):
        advance(run, "plan", "indevido")


def test_preflight_and_status():
    validate(ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "harness", "status"],
        cwd=ROOT,
        capture_output=True,
        check=True,
        encoding="utf8",
    )
    assert "F01" in json.loads(result.stdout)["features"]


@pytest.fixture
def project(tmp_path, monkeypatch):
    import shutil

    from harness import __main__ as cli

    for rel in ("docs", "skills", ".agents/skills", ".claude/skills"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    for name in ("README.md", "AGENTS.md", "CLAUDE.md"):
        shutil.copy(ROOT / name, tmp_path)
    # Keep the sample independent of future product status changes.
    index = tmp_path / "docs/INDEX.md"
    import re

    index.write_text(
        re.sub(
            r"(?m)^(\| \[F0[12]\].*\| )[^|]+ \|$",
            r"\g<1>Proposta |",
            index.read_text(encoding="utf8"),
        ),
        encoding="utf8",
    )
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    return tmp_path


def invoke(monkeypatch, capsys, *args):
    from harness.__main__ import main

    monkeypatch.setattr(sys, "argv", ["harness", *args])
    main()
    return json.loads(capsys.readouterr().out)


def test_cli_flow(project, monkeypatch, capsys):
    from harness import __main__ as cli

    def call(*args):
        return invoke(monkeypatch, capsys, *args)

    calls = []

    def run(command, **kwargs):
        assert kwargs == {"cwd": project, "check": True}
        calls.append(command[2])
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(cli.subprocess, "run", run)
    assert call("preflight")["ok"]
    assert call("status")["run"] is None
    assert call("brief")["next"] == "F01"
    assert call("start", "F01", "F02")["current"] == "F01"
    for invalid in [("start", "F01"), ("record", "F02", "plan", "x")]:
        with pytest.raises(SystemExit):
            call(*invalid)
    for step in ["plan", "red", "build"]:
        call("record", "F01", step, "teste")
    with pytest.raises(SystemExit):
        call("record", "F01", "verify", "gate falhou")
    assert call("brief")["run"]["next"] == "verify"
    assert call("record", "F01", "repair", "corrigir")["next"] == "red"
    for step in ["red", "build", "verify", "review"]:
        call("record", "F01", step, "teste")
    assert calls == ["ruff", "ruff", "ruff", "pytest"]
    with pytest.raises(SystemExit):
        call("record", "F01", "docs", "sem índice")
    index = project / "docs/INDEX.md"
    index.write_text(
        index.read_text(encoding="utf8").replace("Proposta |", "Em validação |", 1), encoding="utf8"
    )
    assert call("record", "F01", "docs", "ficha atualizada")["current"] == "F02"


def test_corrupt_diary(tmp_path):
    run = new_run(["F01"], SAMPLE)
    save(tmp_path, dict(run, next="docs"))
    with pytest.raises(ValueError, match="inconsistente"):
        read_run(tmp_path)


def test_broken_link_and_skill(project):
    with (project / "skills/feature/SKILL.md").open("a") as file:
        file.write("alterada")
    with pytest.raises(ValueError, match="divergente"):
        validate(project)
    with (project / "README.md").open("a") as file:
        file.write("[quebrado](ausente.md)")
    with pytest.raises(ValueError, match="link quebrado"):
        validate(project)


@pytest.mark.parametrize("mirror", [".agents", ".claude"])
def test_skill_mirror_diverges(project, mirror):
    with (project / mirror / "skills/feature/SKILL.md").open("a", encoding="utf8") as file:
        file.write("alterada")
    with pytest.raises(ValueError, match="divergente"):
        validate(project)


def test_claude_reads_agents_file():
    assert (ROOT / "CLAUDE.md").read_text(encoding="utf8").strip() == "@AGENTS.md"


def test_concurrent_save(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    original = new_run(["F01"], SAMPLE)
    save(tmp_path, original)
    barrier = Barrier(2)

    def worker(note):
        old = read_run(tmp_path)
        barrier.wait(timeout=5)
        try:
            save(tmp_path, advance(old, "plan", note), expected=old)
        except ValueError as exc:
            assert "obsoleto" in str(exc)
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, ["a", "b"])) == [False, True]
    assert len(read_run(tmp_path)["history"]) == 1


def test_archive_retry(tmp_path, monkeypatch):
    old = new_run(["F01"], SAMPLE)
    for event in ["plan", "red", "build", "verify", "review", "docs"]:
        old = advance(old, event, "teste")
    save(tmp_path, old)
    new = new_run(["F01"], SAMPLE)
    with monkeypatch.context() as patch:
        original = Path.replace

        def fail_once(self, dest):
            if dest.name == "run.json":
                raise OSError("interrompido")
            return original(self, dest)

        patch.setattr(Path, "replace", fail_once)
        with pytest.raises(OSError):
            save(tmp_path, new, expected=old)
    assert read_run(tmp_path) == old
    save(tmp_path, new, expected=old)
    assert len(list((tmp_path / "local/harness").glob("*.json"))) == 2
    assert read_run(tmp_path) == new


VALIDATING = {
    "F01": {"deps": [], "state": "Aceita"},
    "F02": {"deps": ["F01"], "state": "Em validação"},
    "F03": {"deps": ["F02"], "state": "Proposta"},
    "F04": {"deps": ["F03"], "state": "Proposta"},
    "F05": {"deps": ["F02"], "state": "Proposta"},
}


def test_dependency_in_validation_does_not_wait_for_human_acceptance():
    assert new_run(["F03"], VALIDATING)["current"] == "F03"
    with pytest.raises(ValueError, match="depende"):
        new_run(["F04"], VALIDATING)
    with pytest.raises(ValueError, match="já aceita"):
        new_run(["F01"], VALIDATING)


def test_extend_appends_ids_to_open_and_finished_lots():
    from harness.run import extend

    run = advance(new_run(["F03"], VALIDATING), "plan", "plano")
    longer = extend(run, ["F04", "F05"], VALIDATING)
    assert longer["ids"] == ["F03", "F04", "F05"]
    assert (longer["current"], longer["next"]) == ("F03", "red")
    assert longer["history"] == run["history"]
    for bad in (["F03"], ["F04", "F04"], ["F99"], []):
        with pytest.raises(ValueError):
            extend(run, bad, VALIDATING)
    with pytest.raises(ValueError, match="depende"):
        extend(new_run(["F05"], VALIDATING), ["F04"], VALIDATING)
    done = run
    for event in ["red", "build", "verify", "review", "docs"]:
        done = advance(done, event, "teste")
    assert done["next"] == "done"
    reopened = extend(done, ["F04"], VALIDATING)
    assert (reopened["current"], reopened["next"]) == ("F04", "plan")


def test_skip_moves_to_the_next_feature_and_survives_reload(tmp_path):
    from harness.run import extend

    run = advance(new_run(["F03", "F05"], VALIDATING), "plan", "plano")
    skipped = advance(run, "skip", "motor ausente, segue o lote")
    assert (skipped["current"], skipped["next"]) == ("F05", "plan")
    assert skipped["history"][-1]["event"] == "skip"
    with pytest.raises(ValueError):
        advance(advance(run, "block", "pausa"), "skip", "bloqueado não pula")
    last = advance(skipped, "skip", "também pulada")
    assert last["next"] == "done"
    save(tmp_path, extend(skipped, ["F04"], VALIDATING))
    assert read_run(tmp_path)["ids"] == ["F03", "F05", "F04"]


def test_cli_extend_and_skip(project, monkeypatch, capsys):
    def call(*args):
        return invoke(monkeypatch, capsys, *args)

    with pytest.raises(SystemExit):
        call("extend", "F02")
    assert call("start", "F01")["current"] == "F01"
    assert call("extend", "F02")["ids"] == ["F01", "F02"]
    with pytest.raises(SystemExit):
        call("extend", "F02")
    assert call("record", "F01", "skip", "pulada por impedimento")["current"] == "F02"
    assert call("brief")["run"]["history"][-1]["event"] == "skip"


def test_gate_runs_the_screen_scenarios_when_node_and_the_file_exist(tmp_path, monkeypatch):
    from harness import __main__ as cli

    calls = []
    monkeypatch.setattr(cli.subprocess, "run", lambda command, **kwargs: calls.append(command))
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/bin/node")
    cli.verify(tmp_path)
    assert len(calls) == 3  # no scenario file: only ruff, format and pytest
    (tmp_path / "tests").mkdir()
    (tmp_path / cli.UI_TESTS).write_text("", encoding="utf-8")
    calls.clear()
    cli.verify(tmp_path)
    assert calls[-1] == ["/bin/node", "--test", cli.UI_TESTS]
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    calls.clear()
    cli.verify(tmp_path)
    assert len(calls) == 3  # without Node the gate still runs, and the report must say so
