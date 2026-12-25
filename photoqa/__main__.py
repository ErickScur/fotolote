"""JSON-only CLI. Exit: 0 success, 1 comparison limit, 2 invalid input."""

import argparse
import json
import sqlite3
from pathlib import Path

from photoqa.core import MAX_PIXELS, QAError, benchmark, compare, inspect


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse messages may contain private paths or arbitrary input.
        raise QAError("Argumentos inválidos; consulte a sintaxe em docs/qa/ferramentas.md.")


def main(argv=None):
    parser = Parser(add_help=False)
    commands = parser.add_subparsers(dest="command", required=True)
    # F38-BEGIN
    refs = commands.add_parser("references", add_help=False)
    refs.add_argument("operation", choices=("intake", "status", "require", "revoke"))
    refs.add_argument("--destination", required=True)
    refs.add_argument("--repository", required=True)
    refs.add_argument("--source")
    refs.add_argument("--manifest")
    refs.add_argument("--ensaio")
    refs.add_argument("--purpose")
    refs.add_argument("--partition")
    refs.add_argument("--date")
    # F38-END
    # F39-BEGIN
    batch = commands.add_parser("batch", add_help=False)
    batch_ops = batch.add_subparsers(dest="operation", required=True)
    for op in ("plan", "run", "resume", "report"):
        bsub = batch_ops.add_parser(op, add_help=False)
        bsub.add_argument("batch_id")
        bsub.add_argument("--destination")
        bsub.add_argument("--repository")
        bsub.add_argument("--partition")
        if op == "plan":
            bsub.add_argument("--ensaio")
            bsub.add_argument("--before-source", default="auto")
            bsub.add_argument("--max-pixels", type=int, default=MAX_PIXELS)
            for limit in ("mae", "rmse", "error"):
                bsub.add_argument(f"--max-{limit}", type=float)
            bsub.add_argument("--workers", type=int)
            bsub.add_argument("--memory-budget-mb", type=int)
            bsub.add_argument("--register-local", action="store_true")
        elif op in ("run", "resume"):
            bsub.add_argument("--workers", type=int)
            bsub.add_argument("--memory-budget-mb", type=int)
            bsub.add_argument("--max-pairs", type=int)
    # F39-END
    # F40-BEGIN
    style = commands.add_parser("style", add_help=False)
    style_ops = style.add_subparsers(dest="operation", required=True)
    for op in ("measure", "report"):
        ssub = style_ops.add_parser(op, add_help=False, allow_abbrev=False)
        ssub.add_argument("--destination")
        ssub.add_argument("--repository")
        if op == "measure":
            ssub.add_argument("--ensaio", required=True)
            ssub.add_argument("--before-source", default="auto")
            ssub.add_argument("--max-pixels", type=int, default=MAX_PIXELS)
            ssub.add_argument("--max-pairs", type=int)
        else:
            ssub.add_argument("--ensaio", action="append")
            ssub.add_argument("--labels")
    # F40-END
    # F41-BEGIN
    trial = commands.add_parser("trial", add_help=False)
    trial_ops = trial.add_subparsers(dest="operation", required=True)
    for op in ("freeze", "open", "next", "rate", "close", "report"):
        tsub = trial_ops.add_parser(op, add_help=False, allow_abbrev=False)
        tsub.add_argument("trial_id")
        tsub.add_argument("--destination")
        tsub.add_argument("--repository")
        if op == "freeze":
            tsub.add_argument("--config", required=True)
            tsub.add_argument("--labels")
        elif op == "open":
            tsub.add_argument("--max-items", type=int)
        elif op == "rate":
            for name in ("item", "version", "luz", "cor", "detalhe"):
                tsub.add_argument(f"--{name}", required=True)
            tsub.add_argument("--ativos", type=float, required=True)
            tsub.add_argument("--espera", type=float)
            tsub.add_argument("--grave", action="append")
            tsub.add_argument("--corrigir", action="store_true")
        elif op == "close":
            tsub.add_argument("--parcial", action="store_true")
    # F41-END
    # F53-BEGIN
    ladder = commands.add_parser("ladder", add_help=False, allow_abbrev=False)
    ladder.add_argument("--destination")
    ladder.add_argument("--repository")
    ladder.add_argument("--ensaio", action="extend", nargs="+")
    # F53-END
    for command in ("test", "compare", "benchmark"):
        sub = commands.add_parser(command, add_help=False)
        sub.add_argument("file")
        sub.add_argument("--max-pixels", type=int, default=MAX_PIXELS)
        if command == "compare":
            sub.add_argument("other")
            for limit in ("mae", "rmse", "error"):
                sub.add_argument(f"--max-{limit}", type=float)
        if command == "benchmark":
            sub.add_argument("--repetitions", type=int, default=5)
    try:
        args = parser.parse_args(argv)
        if args.command == "references":
            from photoqa.reference_intake import ReferenceStore

            store = ReferenceStore(args.destination, args.repository)
            if args.operation == "intake":
                data = store.intake(json.loads(Path(args.manifest).read_text("utf-8")), args.source)
            elif args.operation == "status":
                data = store.status()
            elif args.operation == "require":
                data = store.require(args.ensaio, args.purpose, args.partition)
            else:
                data = store.revoke(args.ensaio, args.date)
            code = 0 if data.get("within_limits", True) else 1
            output = {"ok": code == 0, "data": data}
        # F39-BEGIN
        elif args.command == "batch":
            from photoqa.batch import (
                DEFAULT_MEMORY_BUDGET_MB,
                execute_batch,
                plan_batch,
                report_batch,
            )

            if args.operation == "plan":
                code, data = plan_batch(
                    args.batch_id,
                    destination=args.destination,
                    repository=args.repository,
                    ensaio=args.ensaio,
                    partition=args.partition,
                    before_source=args.before_source,
                    max_pixels=args.max_pixels,
                    max_mae=args.max_mae,
                    max_rmse=args.max_rmse,
                    max_error=args.max_error,
                    workers=1 if args.workers is None else args.workers,
                    memory_budget_mb=(
                        DEFAULT_MEMORY_BUDGET_MB
                        if args.memory_budget_mb is None
                        else args.memory_budget_mb
                    ),
                    register_local=args.register_local,
                )
            elif args.operation in ("run", "resume"):
                code, data = execute_batch(
                    args.batch_id,
                    mode=args.operation,
                    destination=args.destination,
                    repository=args.repository,
                    partition=args.partition,
                    workers=args.workers,
                    memory_budget_mb=args.memory_budget_mb,
                    max_pairs=args.max_pairs,
                )
            else:
                code, data = report_batch(
                    args.batch_id,
                    destination=args.destination,
                    repository=args.repository,
                    partition=args.partition,
                )
            output = {"ok": code == 0, "data": data}
        # F39-END
        # F40-BEGIN
        elif args.command == "style":
            from photoqa import style as style_map

            if args.operation == "measure":
                code, data = style_map.measure(
                    args.ensaio,
                    destination=args.destination,
                    repository=args.repository,
                    before_source=args.before_source,
                    max_pixels=args.max_pixels,
                    max_pairs=args.max_pairs,
                )
            else:
                code, data = style_map.report(
                    destination=args.destination,
                    repository=args.repository,
                    ensaios=args.ensaio,
                    labels=args.labels,
                )
            output = {"ok": code == 0, "data": data}
        # F40-END
        # F41-BEGIN
        elif args.command == "trial":
            from photoqa import trial as blind_trial

            code, data = blind_trial.run(args)
            output = {"ok": code == 0, "data": data}
        # F41-END
        # F53-BEGIN
        elif args.command == "ladder":
            from photoqa import ladder as steps

            code, data = steps.report(
                destination=args.destination,
                repository=args.repository,
                ensaios=args.ensaio,
            )
            output = {"ok": code == 0, "data": data}
        # F53-END
        elif args.command == "test":
            data = inspect(args.file, args.max_pixels)
            code = 0 if data.get("within_limits", True) else 1
            output = {"ok": code == 0, "data": data}
        elif args.command == "compare":
            data = compare(
                args.file, args.other, args.max_mae, args.max_rmse, args.max_error, args.max_pixels
            )
            code = 0 if data.get("within_limits", True) else 1
            output = {"ok": code == 0, "data": data}
        else:
            data = benchmark(args.file, args.repetitions, args.max_pixels)
            code = 0 if data.get("within_limits", True) else 1
            output = {"ok": code == 0, "data": data}
    except QAError as error:
        code, output = 2, {"ok": False, "error": str(error)}
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
        code, output = 2, {"ok": False, "error": "Entrada inválida ou acesso indisponível."}
    print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
