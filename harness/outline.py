"""Mapa de símbolos com linhas atuais, para ninguém ler um arquivo gigante inteiro."""

import ast
import re
from pathlib import Path

LIMIT = 40
MARK = re.compile(r"^\s*(?:/\*|//|#|<!--)\s*-*\s*(.*?(?:-BEGIN|BEGIN:|-INICIO).*?)\s*(?:\*/|-->)?$")
BANNER = re.compile(r"^\s*# -{4,}\s*(\w.*?)[\s-]*$")
JS = re.compile(r"^ {0,4}(?:async )?function (\w+)|^ {0,4}(?:const|let) (\w+) = (?:async )?\(")
TEST = re.compile(r"""^\s*(?:test|it)\(\s*["'`](.+?)["'`]""")


def _python(text):
    def walk(nodes, prefix=""):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                yield node.lineno, node.end_lineno, prefix + node.name
                if isinstance(node, ast.ClassDef):
                    yield from walk(node.body, f"{node.name}.")

    yield from walk(ast.parse(text).body)


def symbols(path: Path):
    text = path.read_text(encoding="utf8")
    lines = text.splitlines()
    found = list(_python(text)) if path.suffix == ".py" else []
    starts = []
    for number, line in enumerate(lines, 1):
        if match := MARK.match(line) or (path.suffix == ".py" and BANNER.match(line)):
            found.append((number, number, f"== {match[1][:80]}"))
        elif path.suffix != ".py" and (match := JS.match(line) or TEST.match(line)):
            starts.append((number, next(group for group in match.groups() if group)))
    ends = [number - 1 for number, _ in starts[1:]] + [len(lines)]
    found += [(number, end, name) for (number, name), end in zip(starts, ends, strict=False)]
    return sorted(found), len(lines)


def show(root: Path, name, term=None):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"arquivo ausente: {name}")
    found, total = symbols(path)
    if term:
        found = [item for item in found if term.lower() in item[2].lower()]
    elif len(found) > LIMIT:  # too many: regions first, then the largest symbols
        marks = [item for item in found if item[2].startswith("==")]
        sized = sorted((i for i in found if i not in marks), key=lambda i: i[0] - i[1])
        found = sorted([*marks[:LIMIT], *sized[: max(0, LIMIT - len(marks))]])
    out = [f"{name} · {total} linhas"]
    out += [f"{a}-{b} {label}" if a != b else f"{a} {label}" for a, b, label in found[:LIMIT]]
    if term:  # routes, constants and messages are text, not symbols
        lines = path.read_text(encoding="utf8").splitlines()
        hits = [(n, line) for n, line in enumerate(lines, 1) if term.lower() in line.lower()]
        out.append(f"texto: {len(hits)} linhas")
        out += [f"{n}: {line.strip()[:110]}" for n, line in hits[:20]]
    if len(found) > LIMIT:
        out.append(f"... mais {len(found) - LIMIT}, refine com --busca")
    elif not term and total > 800:
        out.append("mapa parcial: use --busca TERMO para achar um símbolo")
    return "\n".join(out)
