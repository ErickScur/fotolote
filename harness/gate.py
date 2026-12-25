"""Verificação: rápida durante o TDD, completa em fatias no fim de cada onda."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Tests that measure elapsed time or signal processes fail on a busy machine: they run alone.
SERIAL = ("test_learner.py", "test_f27_launcher.py")
PART = 60_000  # bytes of test code per process: one giant file would set the pace of all
STAMP = "local/harness/gate.json"


def ui_tests(root: Path):
    return sorted(path.relative_to(root).as_posix() for path in (root / "tests").rglob("*.cjs"))


def _git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    return [name for name in result.stdout.decode("utf8").split("\0") if name]


def tree(root: Path):
    """Fingerprint of all but documents, which preflight checks again when a lot closes."""
    digest = hashlib.sha256()
    for name in sorted(_git(root, "ls-files", "-z", "-co", "--exclude-standard")):
        path = root / name
        if not name.startswith(("docs/", "local/")) and path.suffix != ".md" and path.is_file():
            digest.update(f"{name}\0".encode())
            # Git may check out CRLF on Windows; the same code keeps the same print.
            digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
    return digest.hexdigest()[:12]


def _run(root, command, **env):
    result = subprocess.run(
        command,
        cwd=root,
        check=False,
        env={**os.environ, "PYTHONUTF8": "1", **env},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return result.returncode, result.stdout.decode("utf8", errors="replace")


def _module(*args):
    return [sys.executable, "-m", *args]


def _failures(output, limit=25):
    lines = [line for line in output.splitlines() if re.match(r"(FAILED|ERROR|not ok|E  )", line)]
    return (lines or output.splitlines()[-limit:])[:limit]


def _counts(outputs):
    total = {}
    for output in outputs:
        for number, kind in re.findall(r"(\d+) (passed|failed|skipped|xfailed|errors?)\b", output):
            total[kind] = total.get(kind, 0) + int(number)
    return " ".join(f"{number} {kind}" for kind, number in total.items())


def changed(root: Path, base="HEAD"):
    names = _git(root, "diff", "--name-only", "-z", "--no-renames", base)
    return sorted({*names, *_git(root, "ls-files", "-z", "-o", "--exclude-standard")})


def related(root: Path, names):
    """Tests that import a changed module directly. A guide for TDD, never a proof."""
    picked = {
        name
        for name in names
        if re.fullmatch(r"tests/(.*/)?test_\w+\.py", name) and (root / name).is_file()
    }
    modules = [re.fullmatch(r"(fotolote|photoqa|harness)/(\w+)\.py", name) for name in names]
    for package, module in (match.groups() for match in modules if match):
        use = re.compile(
            rf"{package}\.{module}\b|from {package} import (?:\([^)]*|[^\n]*)\b{module}\b"
        )
        for test in (root / "tests").rglob("test_*.py"):
            if use.search(test.read_text(encoding="utf8")):
                picked.add(test.relative_to(root).as_posix())
    return sorted(picked)


def quick(root: Path):
    names = changed(root)
    python = [name for name in names if name.endswith(".py") and (root / name).is_file()]
    jobs = []
    if python:
        jobs += [_module("ruff", "check", *python), _module("ruff", "format", "--check", *python)]
    if tests := related(root, names):
        jobs.append(_module("pytest", "-q", *tests))
    node = shutil.which("node")
    screen = any(name.startswith("fotolote/static/") or name.endswith(".cjs") for name in names)
    if screen and node:
        jobs.append([node, "--test", *ui_tests(root)])
    outputs = []
    for job in jobs:
        code, output = _run(root, job)
        if code:
            raise ValueError("gate rápido falhou\n" + "\n".join(_failures(output)))
        outputs.append(output)
    if not tests and not (screen and node):
        return "rápido: NENHUM TESTE alcança o que mudou; quem prova é harness gate"
    missing = " · SEM NODE: tela não testada" if screen and not node else ""
    return f"rápido ok · {len(tests)} arquivos de teste · {_counts(outputs)}{missing}"


def full(root: Path, slices=None):
    start, before = time.monotonic(), tree(root)
    (root / STAMP).unlink(missing_ok=True)  # a red gate must not leave the old green behind
    cover = root / "local/harness/cobertura"
    shutil.rmtree(cover, ignore_errors=True)
    cover.mkdir(parents=True)
    slices = slices or max(2, min(8, (os.cpu_count() or 2) // 2))
    files = sorted((root / "tests").rglob("test_*.py"), key=lambda p: -p.stat().st_size)
    jobs = []
    for path in files:
        parts = 1 if path.name in SERIAL else 1 + path.stat().st_size // PART
        name = path.relative_to(root).as_posix()
        jobs += [(name, f"{part}/{parts}") for part in range(1, parts + 1)]
    node = shutil.which("node")

    def one(name, part):
        data = cover / f".coverage.{Path(name).stem}.{part.replace('/', '-')}"
        env = {"COVERAGE_FILE": str(data), "HARNESS_FATIA": part}
        options = ("-q", "--cov", "--cov-report=", "--cov-fail-under=0")
        code, output = _run(root, _module("pytest", *options, name), **env)
        return name, code, output

    def screen():
        code, output = _run(root, [node, "--test", *ui_tests(root)])
        return "tela", code, output

    failed, outputs = [], []
    for command in (["ruff", "check", "."], ["ruff", "format", "--check", "."]):
        code, output = _run(root, _module(*command))
        if code:
            failed += _failures(output)
    if not failed:
        alone = [job for job in jobs if Path(job[0]).name in SERIAL]
        with ThreadPoolExecutor(slices) as pool:
            running = [pool.submit(one, *job) for job in jobs if job not in alone]
            if node and ui_tests(root):
                running.append(pool.submit(screen))
            results = [job.result() for job in running]
        results += [one(*job) for job in alone]
        for name, code, output in results:
            if name != "tela":
                outputs.append(output)
            if code:
                failed += [f"{name}:", *_failures(output)]
    percent = "?"
    if not failed:
        env = {"COVERAGE_FILE": str(cover / ".coverage")}
        code, output = _run(root, _module("coverage", "combine", str(cover)), **env)
        if not code:
            code, output = _run(root, _module("coverage", "report"), **env)
        if match := re.search(r"(?m)^TOTAL.*?([\d.]+%)", output):
            percent = match[1]
        if code:
            failed += ["cobertura:", *output.splitlines()[-3:]]
    if not failed and tree(root) != before:
        failed = ["o código mudou durante a verificação: rode de novo com a árvore parada"]
    if failed:
        raise ValueError("gate falhou\n" + "\n".join(failed))
    seconds = round(time.monotonic() - start)
    screen_result = "tela ok" if node else "SEM NODE: tela não testada"
    summary = f"python {_counts(outputs)} · cobertura {percent} · {screen_result} · {seconds}s"
    stamp = {"tree": before, "summary": summary, "node": bool(node), "platform": sys.platform}
    path = root / STAMP
    path.write_text(json.dumps(stamp, ensure_ascii=False, indent=2), encoding="utf8")
    return f"gate ok · {summary} · árvore {before}"


def stamp(root: Path):
    """The last green gate, only while the code is still the same."""
    path = root / STAMP
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf8"))
    return data if data.get("tree") == tree(root) else None
