"""Catálogo local. A fonte dos estados é docs/INDEX.md; a das skills é skills/."""

import re
import shutil
from pathlib import Path

STATES = {"Hipótese", "Proposta", "Aprovada", "Em execução", "Em validação", "Aceita"}
DELIVERED = {"Aceita", "Em validação"}
MIRRORS = (".agents/skills", ".claude/skills")
# Loaded in every session or by every agent: growth here is paid on each call.
BUDGETS = {"AGENTS.md": 3600, "docs/agentic/regras-executor.md": 7000}
SKILL_BUDGET = 6000


def catalog(root: Path):
    index = (root / "docs/INDEX.md").read_text(encoding="utf8")
    items = {}
    for line in index.splitlines():
        if not line.startswith("| [F"):
            continue
        link, title, deps, state = (part.strip() for part in line.strip("|").split("|"))
        match = re.fullmatch(r"\[(F\d+)\]\(features/\1\.md\)", link)
        if not match or state not in STATES or match[1] in items:
            raise ValueError(f"linha inválida no índice: {link}")
        items[match[1]] = {"title": title, "deps": re.findall(r"F\d+", deps), "state": state}

    def visit(key, path):
        if key not in items or key in path:
            raise ValueError(f"dependência ausente ou ciclo em {key}")
        for dep in items[key]["deps"]:
            visit(dep, path + [key])

    for key in items:
        visit(key, [])
    if not items:
        raise ValueError("índice vazio")
    return items


def skill_names(root: Path):
    return sorted(path.parent.name for path in (root / "skills").glob("*/SKILL.md"))


def sync_skills(root: Path, remove=False):
    """Copy skills/ over both mirrors. Links would need admin rights on Windows."""
    names = skill_names(root)
    folders = [root / mirror for mirror in MIRRORS]
    extra = [
        path
        for folder in folders
        for path in sorted(folder.glob("*/"))
        if path.name not in names and any(path.iterdir())
    ]
    if extra and not remove:
        listed = ", ".join(path.relative_to(root).as_posix() for path in extra)
        raise ValueError(f"{listed}: não existe em skills/. Mova para lá ou use --apagar")
    for folder in folders:
        if folder.is_symlink():
            raise ValueError(f"{folder.name} não pode ser link")
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(root / "skills", folder)
    return names


def _check_skills(root: Path):
    files = {
        path.relative_to(root / "skills").as_posix(): path.read_bytes()
        for path in (root / "skills").rglob("*")
        if path.is_file() and path.name != ".DS_Store"
    }
    for name in skill_names(root):
        source = files[f"{name}/SKILL.md"].decode("utf8").replace("\r\n", "\n")
        if not source.startswith(f"---\nname: {name}\ndescription: ") or "\n---\n" not in source:
            raise ValueError(f"cabeçalho inválido em {name}")
        if len(source.encode("utf8")) > SKILL_BUDGET:
            raise ValueError(f"skill {name} passou de {SKILL_BUDGET} bytes")
    for mirror in MIRRORS:
        base = root / mirror
        copies = {
            path.relative_to(base).as_posix(): path.read_bytes()
            for path in base.rglob("*")
            if path.is_file() and path.name != ".DS_Store"
        }
        if copies != files:
            wrong = sorted(k for k in files.keys() | copies.keys() if files.get(k) != copies.get(k))
            raise ValueError(f"skill divergente em {mirror}: {wrong[0]} (rode harness skills)")


def validate(root: Path):
    items = catalog(root)
    docs = root / "docs"
    if set(items) != {p.stem for p in (docs / "features").glob("F*.md")}:
        raise ValueError("divergência entre índice e fichas")
    for file in [root / "AGENTS.md", root / "README.md", *docs.rglob("*.md")]:
        for href in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf8")):
            if "://" not in href and not (file.parent / href.split("#")[0]).exists():
                raise ValueError(f"link quebrado em {file.name}: {href}")
    for name, limit in BUDGETS.items():
        if (size := (root / name).stat().st_size) > limit:
            raise ValueError(f"{name} tem {size} bytes, o teto é {limit}")
    _check_skills(root)
    return items
