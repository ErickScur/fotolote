"""Coordenação local para sessões de agentes."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from .catalog import SKILLS, catalog, validate
from .run import STEPS, advance, extend, new_run, read_run, save

ROOT = Path(__file__).resolve().parents[1]
UI_TESTS = "tests/review_ui.test.cjs"


def verify(root):
    for command in (
        ["ruff", "check", "."],
        ["ruff", "format", "--check", "."],
        ["pytest", "-q", "--cov", "--cov-report=term-missing"],
    ):
        subprocess.run([sys.executable, "-m", *command], cwd=root, check=True)
    ui_tests = Path(root, UI_TESTS)
    node = shutil.which("node")
    if ui_tests.exists() and node:  # screen scenarios are part of the gate when Node is there
        subprocess.run([node, "--test", UI_TESTS], cwd=root, check=True)


def execute(root, args):
    items = catalog(root) if args.cmd == "status" else validate(root)
    run = read_run(root)
    if args.cmd == "status":
        return {"features": items, "run": run}
    if args.cmd == "brief":
        return {
            "run": run,
            "next": next((k for k, v in items.items() if v["state"] != "Aceita"), None)
            if not run
            else run["current"],
        }
    if args.cmd in ("preflight", "verify"):
        if args.cmd == "verify":
            verify(root)
        return {"ok": True, "features": len(items), "skills": len(SKILLS)}
    if args.cmd == "start":
        if run and run["next"] != "done":
            raise ValueError("lote aberto, consulte brief")
        updated = new_run(args.ids, items)
    elif args.cmd == "extend":
        if not run:
            raise ValueError("lote ausente, use start")
        updated = extend(run, args.ids, items)
    else:
        if not run or args.feature != run["current"]:
            raise ValueError("feature diferente da atual ou lote ausente")
        updated = advance(run, args.event, args.note)
        if args.event == "verify":
            verify(root)
        if args.event == "docs" and items[args.feature]["state"] not in ("Em validação", "Aceita"):
            raise ValueError("atualize o índice após concluir os critérios técnicos")
    save(root, updated, expected=run)
    return updated


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("status", "brief", "preflight", "verify"):
        sub.add_parser(command)
    for command in ("start", "extend"):
        sub.add_parser(command).add_argument("ids", nargs="+")
    record = sub.add_parser("record")
    record.add_argument("feature")
    record.add_argument("event", choices=[*STEPS, "block", "resume", "repair", "skip"])
    record.add_argument("note")
    args = parser.parse_args()
    try:
        print(json.dumps(execute(ROOT, args), indent=2))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
