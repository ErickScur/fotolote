"""Catálogo local. A fonte dos estados é docs/INDEX.md."""

import re
from pathlib import Path

SKILLS = [
    "feature",
    "feature-plan",
    "feature-build",
    "feature-verify",
    "feature-review",
    "feature-loop",
    "feature-status",
    "photo-test",
    "photo-compare",
    "photo-benchmark",
    "photo-research",
    "photoqa",
    "doc-sync",
]
STATES = {"Hipótese", "Proposta", "Aprovada", "Em execução", "Em validação", "Aceita"}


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


def validate(root: Path):
    items = catalog(root)
    docs = root / "docs"
    if set(items) != {p.stem for p in (docs / "features").glob("F*.md")}:
        raise ValueError("divergência entre índice e fichas")
    for file in [root / "AGENTS.md", root / "README.md", *docs.rglob("*.md")]:
        for href in re.findall(r"\]\(([^)]+)\)", file.read_text(encoding="utf8")):
            if "://" not in href and not (file.parent / href.split("#")[0]).exists():
                raise ValueError(f"link quebrado em {file.name}: {href}")
    for name in SKILLS:
        path = Path("skills", name, "SKILL.md")
        source = (root / path).read_text(encoding="utf8")
        if not source.startswith(f"---\nname: {name}\ndescription: ") or "\n---\n" not in source:
            raise ValueError(f"cabeçalho inválido em {name}")
        for mirror in (".agents", ".claude"):
            if (root / mirror / path).read_text(encoding="utf8") != source:
                raise ValueError(f"skill divergente em {mirror}: {name}")
    return items
