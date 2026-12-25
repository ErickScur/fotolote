"""Lotes: o arquivo docs/agentic/lotes/Lnn.md é o plano e o estado, e viaja no Git."""

import re
from pathlib import Path

from .catalog import DELIVERED

STATES = ("planejado", "em execução", "fechado")
SECTIONS = (
    "Resultado",
    "Decisões",
    "Pendentes do dono",
    "Ondas",
    "Contratos",
    "Provas",
    "Parada",
    "Fora de escopo",
    "Andamento",
)


def section(text, title):
    match = re.search(rf"(?ms)^## {re.escape(title)}\b[^\n]*\n(.*?)(?=^## |\Z)", text)
    return match[1].strip() if match else ""


def _rows(text):
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in text.splitlines()
        if line.startswith("|")
    ]
    return rows[2:]  # header and ruler


def plain(text):
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)


def expand(files):
    """`fotolote/{a,b}.py` names two files; `web.py#fila` names one region."""
    names = []
    for name in re.findall(r"`([^`]+)`", files):
        name = name.removeprefix("./")
        match = re.fullmatch(r"(.*)\{([^}]+)\}(.*)", name)
        names += [match[1] + part + match[3] for part in match[2].split(",")] if match else [name]
    return names


def _clash(one, other):
    (path_a, _, region_a), (path_b, _, region_b) = one.partition("#"), other.partition("#")
    if path_a == path_b:
        return not region_a or not region_b or region_a == region_b
    # A folder owned by one front covers every file below it.
    folder_a, folder_b = path_a.rstrip("/") + "/", path_b.rstrip("/") + "/"
    return folder_a == folder_b or path_b.startswith(folder_a) or path_a.startswith(folder_b)


def read_lot(root: Path, name):
    """None when there is no executable plan: missing file or the older free format."""
    if not re.fullmatch(r"L\d+[A-Z]?", name):
        raise ValueError(f"lote inválido: {name}")
    path = root / "docs/agentic/lotes" / f"{name}.md"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8-sig")  # an editor on Windows may add the mark
    if not text.startswith("---\n"):
        return None
    head = dict(re.findall(r"(?m)^(\w+): *(.*)$", text.split("---\n")[1]))
    fronts = []
    for row in _rows(section(text, "Ondas")):
        if len(row) != 5:
            raise ValueError(f"{name}: linha de onda precisa de 5 colunas: {row[:2]}")
        wave, front, ids, files, result = row
        fronts.append(
            {
                "wave": int(wave),
                "front": front,
                "ids": re.findall(r"F\d+", ids),
                "files": expand(files),
                "readonly": "somente leitura" in files,
                "result": plain(result),
            }
        )
    return {
        "name": name,
        "title": re.search(r"(?m)^# (.+)$", text)[1],
        "state": head.get("estado", ""),
        "branch": head.get("branch", ""),
        "ids": re.findall(r"F\d+", head.get("fichas", "")),
        "fronts": fronts,
        "text": text,
    }


def check_lot(lot, items):
    """Mechanical part of a plan review: what would make parallel fronts collide."""
    name, ids = lot["name"], lot["ids"]
    problems = []
    if lot["state"] not in STATES:
        problems.append(f"estado precisa ser um de {STATES}")
    problems += [f"falta a seção {s}" for s in SECTIONS if f"\n## {s}" not in lot["text"]]
    planned = {key for front in lot["fronts"] for key in front["ids"]}
    problems += [f"{key} não está no índice" for key in ids if key not in items]
    problems += [f"{key} não tem frente" for key in ids if key not in planned]
    problems += [f"{key} tem frente e não está em fichas" for key in sorted(planned - set(ids))]
    for key in ids:
        if key not in items:
            continue
        if items[key]["state"] == "Hipótese":
            problems.append(f"{key} ainda é Hipótese")
        for dep in items[key]["deps"]:
            if dep not in ids and items[dep]["state"] not in DELIVERED:
                problems.append(f"{key} depende de {dep}, que não foi entregue")
    ends = {key: max(f["wave"] for f in lot["fronts"] if key in f["ids"]) for key in planned}
    for key in planned & items.keys():
        for dep in planned & set(items[key]["deps"]):
            if ends[key] < ends[dep]:
                problems.append(f"{key} termina antes de {dep}, de que depende")
    for front in lot["fronts"]:
        if not front["files"] and not front["readonly"]:
            problems.append(f"{front['front']}: arquivos entre crases, ou 'somente leitura'")
        problems += [
            f"{front['front']}: use caminho, não padrão: {file}"
            for file in front["files"]
            if "*" in file
        ]
    for i, one in enumerate(lot["fronts"]):
        for other in lot["fronts"][i + 1 :]:
            if one["wave"] != other["wave"]:
                continue
            for a in one["files"]:
                for b in other["files"]:
                    if _clash(a, b):
                        problems.append(
                            f"onda {one['wave']}: {one['front']} e {other['front']} disputam {b}"
                        )
    return [f"{name}: {problem}" for problem in problems]


def lots(root: Path):
    folder = root / "docs/agentic/lotes"
    names = sorted(p.stem for p in folder.glob("L*.md") if re.fullmatch(r"L\d+[A-Z]?", p.stem))
    return [lot for name in names if (lot := read_lot(root, name))]


def roadmap_line(root: Path, name):
    text = (root / "docs/roadmap.md").read_text(encoding="utf8")
    match = re.search(rf"(?m)^\| \*\*\[?{name}\b.*$", text)
    return plain(match[0]).strip("| ").replace("**", "") if match else ""


def current(root: Path):
    """The lot being executed or, failing that, the first planned one."""
    found = lots(root)
    for state in ("em execução", "planejado"):
        for lot in found:
            if lot["state"] == state:
                return lot
    return None


def show_lot(root: Path, name, items):
    lot = read_lot(root, name)
    if not lot:
        line = roadmap_line(root, name)
        if (root / "docs/agentic/lotes" / f"{name}.md").exists():
            return (
                f"{name}: o arquivo existe, mas não no formato executável. Até o L12, já foi "
                "entregue (docs/roadmap.md). Senão, complete o que há: não sobrescreva."
            )
        if not line:
            raise ValueError(f"{name} não existe no roadmap")
        return f"{name}: FALTA PLANO. Siga skills/plano-lote/SKILL.md e depois execute, sem parar.\nroadmap: {line}"
    out = [f"{lot['title']} · {lot['state']} · branch {lot['branch']}"]
    problems = check_lot(lot, items)
    out += [f"PROBLEMA {problem}" for problem in problems]
    out.append("fichas: " + " · ".join(f"{k} {items[k]['state']}" for k in lot["ids"]))
    wave = None
    for front in sorted(lot["fronts"], key=lambda f: f["wave"]):
        if front["wave"] != wave:
            wave = front["wave"]
            out.append(f"onda {wave}")
        files = " ".join(front["files"]) or "somente leitura"
        out.append(f"  {front['front']} [{','.join(front['ids'])}] {front['result']} | {files}")
    out.append("pendentes do dono:\n" + section(lot["text"], "Pendentes do dono"))
    out.append("andamento:\n" + section(lot["text"], "Andamento"))
    out.append(f"decisões, contratos, provas e parada: docs/agentic/lotes/{name}.md")
    return "\n".join(out)


def show_single(key, items):
    """`/lote F44`: one card, one front, with its state kept in the card itself."""
    if key not in items:
        raise ValueError(f"ficha desconhecida: {key}")
    missing = [dep for dep in items[key]["deps"] if items[dep]["state"] not in DELIVERED]
    out = [f"{key} · {items[key]['title']} · {items[key]['state']} · branch ficha-{key.lower()}"]
    out += [f"FALTA {dep} ({items[dep]['state']}): {key} depende dela" for dep in missing]
    out.append(f"andamento: no Histórico de docs/features/{key}.md")
    return "\n".join(out)


def show_card(root: Path, key, items, history=False):
    """What an executor needs from a card: the contract, and history only when asked."""
    if key not in items:
        raise ValueError(f"ficha desconhecida: {key}")
    text = (root / f"docs/features/{key}.md").read_text(encoding="utf8")
    body = text if history else re.split(r"(?m)^## Histórico\b", text)[0]
    body = "\n".join(line for line in body.splitlines() if not line.startswith("[Estado e"))
    out = [plain(body).strip(), f"\nestado no índice: {items[key]['state']}"]
    for lot in lots(root):
        for front in lot["fronts"]:
            if key in front["ids"]:
                files = " ".join(front["files"]) or "somente leitura"
                out.append(f"{lot['name']} onda {front['wave']} {front['front']}: {files}")
    decisions = (root / "docs/DECISIONS.md").read_text(encoding="utf8")
    for cited in sorted(set(re.findall(r"\bD-?P?\d+\b", body))):
        match = re.search(rf"(?m)^\| {cited} \|.*$", decisions)
        if match:
            out.append(plain(match[0]))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))
