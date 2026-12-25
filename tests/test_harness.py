import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from harness import __main__ as cli
from harness import gate, lots, outline
from harness.catalog import catalog, skill_names, sync_skills, validate

ROOT = Path(__file__).resolve().parents[1]

LOT = """---
lote: L90
estado: planejado
fichas: F01 F02
branch: lote-l90
---
# L90 · Exemplo

## Resultado
Algo.
## Decisões
1. Uma.
## Pendentes do dono
Nenhuma.
## Ondas
| Onda | Frente | Fichas | Dono de | Entrega |
|---|---|---|---|---|
| 1 | A | [F01](../../features/F01.md) | `fotolote/{export,web}.py` | núcleo |
| 1 | B | F02 | `fotolote/session.py#StackManager` | pilhas |
| 2 | C | F02 | `fotolote/web.py` | rotas |
## Contratos
Nenhum.
## Provas
Testes.
## Parada
Gate.
## Fora de escopo
O resto.
## Andamento
- nada ainda
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    for rel in ("docs", "skills", ".agents/skills", ".claude/skills"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    for name in ("README.md", "AGENTS.md", "CLAUDE.md"):
        shutil.copy(ROOT / name, tmp_path)
    # Keep the sample independent of future product status changes.
    index = tmp_path / "docs/INDEX.md"
    text = re.sub(
        r"(?m)^(\| \[F0[12]\].*\| )[^|]+ \|$",
        r"\g<1>Proposta |",
        index.read_text(encoding="utf8"),
    )
    index.write_text(text, encoding="utf8")
    for old in (tmp_path / "docs/agentic/lotes").glob("L*.md"):
        text = old.read_text(encoding="utf8")
        old.write_text(re.sub(r"(?m)^estado: .*$", "estado: fechado", text), encoding="utf8")
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    return tmp_path


def write_lot(project, text=LOT):
    (project / "docs/agentic/lotes/L90.md").write_text(text, encoding="utf8")
    return lots.check_lot(lots.read_lot(project, "L90"), catalog(project))


def invoke(monkeypatch, capsys, *args):
    monkeypatch.setattr(sys, "argv", ["harness", *args])
    cli.main()
    return capsys.readouterr().out


# ---- catalog and skills


def test_catalog():
    items = catalog(ROOT)
    assert items["F01"]["deps"] == []
    assert items["F02"]["deps"] == ["F01"]
    assert len(items) >= 20


def test_cycle(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/INDEX.md").write_text(
        "| [F01](features/F01.md) | Foo | F01 | Proposta |", encoding="utf8"
    )
    with pytest.raises(ValueError, match="ciclo"):
        catalog(tmp_path)


def test_the_real_project_passes_preflight():
    assert "preflight ok" in cli.preflight(ROOT)


def test_claude_reads_agents_file():
    assert (ROOT / "CLAUDE.md").read_text(encoding="utf8").strip() == "@AGENTS.md"


def test_broken_link(project):
    with (project / "README.md").open("a", encoding="utf8") as file:
        file.write("[quebrado](ausente.md)")
    with pytest.raises(ValueError, match="link quebrado"):
        validate(project)


def test_operating_docs_have_a_size_limit(project):
    with (project / "AGENTS.md").open("a", encoding="utf8") as file:
        file.write("x" * 4000)
    with pytest.raises(ValueError, match="teto"):
        validate(project)


@pytest.mark.parametrize("mirror", [".agents", ".claude"])
def test_skill_mirror_diverges_until_synced(project, mirror):
    with (project / mirror / "skills/lote/SKILL.md").open("a", encoding="utf8") as file:
        file.write("alterada")
    with pytest.raises(ValueError, match="divergente"):
        validate(project)
    sync_skills(project)
    validate(project)


def test_sync_never_deletes_a_skill_without_being_told(project):
    extra = project / ".claude/skills/minha/SKILL.md"
    extra.parent.mkdir()
    extra.write_text("só aqui", encoding="utf8")
    with pytest.raises(ValueError, match="divergente"):
        validate(project)
    with pytest.raises(ValueError, match="minha"):
        sync_skills(project)
    assert extra.exists()
    assert "minha" not in sync_skills(project, remove=True)
    assert not extra.exists()


def test_skill_header_and_size(project):
    path = project / "skills/lote/SKILL.md"
    source = path.read_text(encoding="utf8")
    path.write_text(source + "x" * 7000, encoding="utf8")
    with pytest.raises(ValueError, match="passou"):
        validate(project)
    path.write_text("sem cabeçalho", encoding="utf8")
    with pytest.raises(ValueError, match="cabeçalho"):
        validate(project)


# ---- lots


def test_a_lot_with_disjoint_fronts_is_accepted(project):
    assert write_lot(project) == []


@pytest.mark.parametrize(
    ("owned", "clash"),
    [
        ("`fotolote/web.py`", True),
        ("`fotolote/web.py#fila`", True),  # the other front owns the whole file
        ("`fotolote/`", True),
        ("`fotolote/webhook.py`", False),
        ("nenhum, somente leitura", False),
    ],
)
def test_two_fronts_of_one_wave_never_share_a_file(project, owned, clash):
    problems = write_lot(project, LOT.replace("`fotolote/session.py#StackManager`", owned))
    assert any("disputam" in problem for problem in problems) is clash


def test_regions_of_one_file_only_clash_when_equal(project):
    text = LOT.replace("`fotolote/{export,web}.py`", "`fotolote/session.py#undo`")
    assert write_lot(project, text) == []
    text = text.replace("#undo", "#StackManager")
    assert any("disputam" in problem for problem in write_lot(project, text))


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("estado: planejado", "estado: talvez", "estado"),
        ("## Contratos\n", "", "Contratos"),
        ("fichas: F01 F02", "fichas: F01 F02 F03", "F03 não tem frente"),
        ("fichas: F01 F02", "fichas: F01", "F02 tem frente"),
        ("F02", "F18", "Hipótese"),
        ("F02", "F54", "depende de F53"),
        ("F02", "F99", "índice"),
    ],
)
def test_incomplete_plans_are_reported(project, old, new, message):
    assert any(message in problem for problem in write_lot(project, LOT.replace(old, new)))


def test_a_bad_plan_fails_preflight(project, monkeypatch, capsys):
    write_lot(project, LOT.replace("estado: planejado", "estado: talvez"))
    with pytest.raises(SystemExit):
        invoke(monkeypatch, capsys, "preflight")
    assert "L90" in capsys.readouterr().err


def test_brief_names_the_open_lot_before_the_planned_one(project, monkeypatch, capsys):
    assert "nenhum lote planejado" in invoke(monkeypatch, capsys, "brief")
    write_lot(project)
    assert "próximo: /lote L90" in invoke(monkeypatch, capsys, "brief")
    (project / "docs/agentic/lotes/L90-nota.md").write_text(LOT, encoding="utf8")
    running = LOT.replace("L90", "L91").replace("estado: planejado", "estado: em execução")
    (project / "docs/agentic/lotes/L91.md").write_text(running, encoding="utf8")
    out = invoke(monkeypatch, capsys, "brief")
    assert "retomar: /lote L91" in out and "nada ainda" in out
    assert len(out) < 1500


def test_lot_command(project, monkeypatch, capsys):
    write_lot(project)
    out = invoke(monkeypatch, capsys, "lote", "l90")
    assert "onda 1" in out and "onda 2" in out and "PROBLEMA" not in out
    assert "fotolote/export.py fotolote/web.py" in out
    assert "FALTA PLANO" in invoke(monkeypatch, capsys, "lote", "L15")
    assert "já foi entregue" in invoke(monkeypatch, capsys, "lote", "L04")
    for bad in ("L99", "../x"):
        with pytest.raises(SystemExit):
            invoke(monkeypatch, capsys, "lote", bad)


def test_card_gives_the_contract_without_history(project, monkeypatch, capsys):
    card = project / "docs/features/F02.md"
    card.write_text(
        "# F02 — Exemplo\n\nCumpre a D31.\n\n## Histórico\n\nsegredo antigo\n", encoding="utf8"
    )
    write_lot(project)
    out = invoke(monkeypatch, capsys, "ficha", "f02")
    assert "Cumpre a D31" in out and "segredo antigo" not in out
    assert "L90 onda 1 B: fotolote/session.py#StackManager" in out
    assert re.search(r"(?m)^\| D31 \|", out)
    with pytest.raises(SystemExit):
        invoke(monkeypatch, capsys, "ficha", "F99")


# ---- outline


def test_outline_of_python_and_script(tmp_path):
    (tmp_path / "a.py").write_text(
        "# ---- grupo-BEGIN\nclass A:\n    def um(self):\n        pass\n\n\ndef dois():\n    pass\n",
        encoding="utf8",
    )
    out = outline.show(tmp_path, "a.py")
    assert "3-4 A.um" in out and "7-8 dois" in out and "grupo-BEGIN" in out
    assert "dois" not in outline.show(tmp_path, "a.py", "um")
    (tmp_path / "a.js").write_text(
        "/* TELA-BEGIN */\nfunction um() {\n}\nconst dois = () => {\n};\n", encoding="utf8"
    )
    out = outline.show(tmp_path, "a.js")
    assert "1 == TELA-BEGIN" in out and "2-3 um" in out and "4-5 dois" in out
    (tmp_path / "vazio.py").write_text("X = 1\n", encoding="utf8")
    assert outline.show(tmp_path, "vazio.py") == "vazio.py · 1 linhas"
    for bad in ("ausente.py", "../fora.py"):
        with pytest.raises(ValueError, match="ausente"):
            outline.show(tmp_path, bad)


def test_outline_of_the_giant_files_stays_small():
    for name in ("fotolote/session.py", "fotolote/web.py", "tests/review_ui.test.cjs"):
        assert len(outline.show(ROOT, name)) < 6000


# ---- gate


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for folder in ("fotolote", "tests", "docs"):
        (tmp_path / folder).mkdir()
    (tmp_path / ".gitignore").write_text("__pycache__/\n", encoding="utf8")
    (tmp_path / "fotolote/color.py").write_text("X = 1\n", encoding="utf8")
    (tmp_path / "tests/test_color.py").write_text(
        "from fotolote import color\n\n\ndef test_x():\n    assert color.X\n", encoding="utf8"
    )
    (tmp_path / "tests/test_other.py").write_text("def test_y():\n    pass\n", encoding="utf8")
    return tmp_path


def fake_run(calls, fail=None):
    def run(root, command, **env):
        calls.append((command, env))
        if fail and any(fail in part for part in command):
            return 1, f"FAILED {fail} - assert 0\n"
        return 0, "TOTAL 10 0 93.1%\n" if "report" in command else "3 passed in 0.1s\n"

    return run


def test_tree_follows_code_and_ignores_documents(repo):
    first = gate.tree(repo)
    (repo / "docs/nota.md").write_text("texto", encoding="utf8")
    assert gate.tree(repo) == first
    code = repo / "fotolote/color.py"
    code.write_bytes(b"X = 1\r\n")
    assert gate.tree(repo) == first  # Windows checkout of the same code
    code.write_bytes(b"X = 2\n")
    assert gate.tree(repo) != first


def test_related_tests_import_the_changed_module(repo):
    assert gate.related(repo, ["fotolote/color.py"]) == ["tests/test_color.py"]
    assert gate.related(repo, ["tests/test_other.py"]) == ["tests/test_other.py"]
    assert gate.related(repo, ["docs/nota.md"]) == []


def test_full_gate_runs_every_file_and_stamps_the_tree(repo, monkeypatch):
    calls = []
    monkeypatch.setattr(gate, "_run", fake_run(calls))
    monkeypatch.setattr(gate.shutil, "which", lambda name: None)
    out = gate.full(repo, 2)
    ran = {command[-1] for command, _ in calls if "pytest" in command}
    assert ran == {"tests/test_color.py", "tests/test_other.py"}
    files = {env["COVERAGE_FILE"] for command, env in calls if "pytest" in command}
    assert len(files) == 2
    assert "6 passed" in out and "93.1%" in out and "SEM NODE" in out
    assert gate.stamp(repo)["node"] is False
    (repo / "fotolote/color.py").write_text("X = 3\n", encoding="utf8")
    assert gate.stamp(repo) is None


def test_every_real_test_file_is_in_the_gate():
    names = {path.name for path in (ROOT / "tests").rglob("test_*.py")}
    assert set(gate.SERIAL) <= names
    assert "tests/review_ui.test.cjs" in gate.ui_tests(ROOT)


def test_a_giant_file_runs_in_parts_and_loses_no_test(repo, monkeypatch):
    shutil.copy(ROOT / "tests/conftest.py", repo / "tests/conftest.py")
    body = "".join(f"def test_{n}():\n    pass\n\n\n" for n in range(7))
    (repo / "tests/test_big.py").write_text(body + "#" * (2 * gate.PART), encoding="utf8")
    ran, real = [], gate._run

    def run(root, command, **env):
        if "pytest" not in command:
            return 0, "TOTAL 1 0 100%\n"
        command = [part for part in command if not part.startswith("--cov")]
        ran.append((command[-1], env["HARNESS_FATIA"]))
        return real(root, [*command[:-1], "-p", "no:cacheprovider", command[-1]], **env)

    monkeypatch.setattr(gate, "_run", run)
    monkeypatch.setattr(gate.shutil, "which", lambda name: None)
    out = gate.full(repo, 3)
    assert [part for name, part in sorted(ran) if "big" in name] == ["1/3", "2/3", "3/3"]
    assert "9 passed" in out  # 7 + color + other


@pytest.mark.parametrize("fail", ["ruff", "tests/test_color.py", "report", "--test"])
def test_a_red_gate_leaves_no_stamp(repo, monkeypatch, fail):
    (repo / "tests/tela.test.cjs").write_text("", encoding="utf8")
    monkeypatch.setattr(gate, "_run", fake_run([], fail))
    monkeypatch.setattr(gate.shutil, "which", lambda name: "node")
    with pytest.raises(ValueError, match="gate falhou"):
        gate.full(repo, 2)
    assert gate.stamp(repo) is None


def test_code_edited_during_the_gate_is_not_stamped(repo, monkeypatch):
    run = fake_run([])

    def edit(root, command, **env):
        (repo / "fotolote/color.py").write_text("X = 9\n", encoding="utf8")
        return run(root, command, **env)

    monkeypatch.setattr(gate, "_run", edit)
    with pytest.raises(ValueError, match="mudou"):
        gate.full(repo, 2)


def test_quick_gate_covers_only_the_change(repo, monkeypatch):
    calls = []
    monkeypatch.setattr(gate, "_run", fake_run(calls))
    monkeypatch.setattr(gate, "changed", lambda root: ["fotolote/color.py"])
    assert "1 arquivos de teste" in gate.quick(repo)
    assert [c[2] for c, _ in calls] == ["ruff", "ruff", "pytest"]
    monkeypatch.setattr(gate, "_run", fake_run([], "pytest"))
    with pytest.raises(ValueError, match="rápido falhou"):
        gate.quick(repo)


def test_children_run_in_utf8(tmp_path):
    code, out = gate._run(
        tmp_path, [sys.executable, "-c", "import sys; print(sys.flags.utf8_mode)"]
    )
    assert (code, out.strip()) == (0, "1")


def test_close_needs_the_index_and_a_gate_on_this_code(project, monkeypatch, capsys):
    done = {"tree": "abc", "summary": "ok", "node": True}
    monkeypatch.setattr(gate, "stamp", lambda root: done)
    with pytest.raises(SystemExit):
        invoke(monkeypatch, capsys, "fechar", "F01")
    index = project / "docs/INDEX.md"
    text = index.read_text(encoding="utf8").replace("Proposta |", "Em validação |", 1)
    index.write_text(text, encoding="utf8")
    assert "fechadas: F01" in invoke(monkeypatch, capsys, "fechar", "F01")
    for bad in (None, {**done, "node": False}):
        monkeypatch.setattr(gate, "stamp", lambda root, value=bad: value)
        with pytest.raises(SystemExit):
            invoke(monkeypatch, capsys, "fechar", "F01")


def test_settings_only_call_known_commands():
    path = ROOT / ".claude/settings.json"
    settings = json.loads(path.read_text(encoding="utf8"))
    known = {"brief"}
    for groups in settings["hooks"].values():
        for hook in (hook for group in groups for hook in group["hooks"]):
            assert hook["args"][-1] in known
    assert "lote" in skill_names(ROOT)


# ---- findings of the review of 25/12/2026


def test_a_red_gate_drops_the_previous_stamp(repo, monkeypatch):
    monkeypatch.setattr(gate.shutil, "which", lambda name: None)
    monkeypatch.setattr(gate, "_run", fake_run([]))
    gate.full(repo, 2)
    assert gate.stamp(repo)
    monkeypatch.setattr(gate, "_run", fake_run([], "tests/test_color.py"))
    with pytest.raises(ValueError):
        gate.full(repo, 2)
    assert gate.stamp(repo) is None


@pytest.mark.parametrize("name", ["packaging/a.iss", ".claude/settings.json", "Abrir.bat"])
def test_every_file_a_test_may_read_counts_as_code(repo, name):
    first = gate.tree(repo)
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf8")
    assert gate.tree(repo) != first


def test_quick_gate_never_says_ok_without_a_test(repo, monkeypatch):
    monkeypatch.setattr(gate, "_run", fake_run([]))
    monkeypatch.setattr(gate, "changed", lambda root: ["docs/nota.md"])
    assert "ok" not in gate.quick(repo)
    (repo / "fotolote/color.py").unlink()  # a deleted module still has its tests run
    calls = []
    monkeypatch.setattr(gate, "_run", fake_run(calls))
    monkeypatch.setattr(gate, "changed", lambda root: ["fotolote/color.py"])
    assert "1 arquivos de teste" in gate.quick(repo)
    assert [command[2] for command, _ in calls] == ["pytest"]


def test_a_card_never_finishes_before_its_dependency(project):
    text = LOT.replace("| 1 | A |", "| 3 | A |")  # F02 depends on F01
    assert any("F02 termina antes de F01" in problem for problem in write_lot(project, text))


@pytest.mark.parametrize(
    ("owned", "message"),
    [
        ("`./fotolote/web.py`", "disputam"),
        ("`fotolote`", "disputam"),
        ("`fotolote/*.py`", "padrão"),
        ("fotolote/web.py", "crases"),
    ],
)
def test_sloppy_paths_do_not_hide_a_clash(project, owned, message):
    problems = write_lot(project, LOT.replace("`fotolote/session.py#StackManager`", owned))
    assert any(message in problem for problem in problems)


def test_a_plan_saved_with_bom_is_still_a_plan(project):
    (project / "docs/agentic/lotes/L90.md").write_text(LOT, encoding="utf-8-sig")
    assert lots.read_lot(project, "L90")["ids"] == ["F01", "F02"]


def test_a_broken_plan_is_never_reported_as_missing(project, monkeypatch, capsys):
    (project / "docs/agentic/lotes/L15.md").write_text("# L15\nrascunho\n", encoding="utf8")
    out = invoke(monkeypatch, capsys, "lote", "L15")
    assert "FALTA PLANO" not in out and "não sobrescreva" in out


def test_a_single_card_can_be_run_as_a_lot(project, monkeypatch, capsys):
    out = invoke(monkeypatch, capsys, "lote", "F02")
    assert "branch ficha-f02" in out and "FALTA F01" in out
    assert "FALTA" not in invoke(monkeypatch, capsys, "lote", "F01")


def test_card_with_history_for_old_defects(project, monkeypatch, capsys):
    text = "# F02 — Exemplo\n\n## Histórico\n\ndefeito antigo\n"
    (project / "docs/features/F02.md").write_text(text, encoding="utf8")
    assert "defeito antigo" not in invoke(monkeypatch, capsys, "ficha", "F02")
    assert "defeito antigo" in invoke(monkeypatch, capsys, "ficha", "F02", "--tudo")


def test_outline_finds_routes_and_constants_by_text(tmp_path):
    (tmp_path / "a.py").write_text("LIMITE = 3\nX = {'/api/fila': 1}\n", encoding="utf8")
    assert "1: LIMITE = 3" in outline.show(tmp_path, "a.py", "limite")
    assert "/api/fila" in outline.show(tmp_path, "a.py", "API/fila")


def test_a_skill_saved_with_windows_line_endings_is_valid(project):
    for folder in ("skills", ".agents/skills", ".claude/skills"):
        path = project / folder / "lote/SKILL.md"
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    validate(project)
