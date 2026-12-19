"""JSON-only CLI. Exit: 0 success, 1 comparison limit, 2 invalid input."""

import argparse
import json

from photoqa.core import MAX_PIXELS, QAError, benchmark, compare, inspect


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse messages may contain private paths or arbitrary input.
        raise QAError("Argumentos inválidos; consulte a sintaxe em docs/qa/ferramentas.md.")


def main(argv=None):
    parser = Parser(add_help=False)
    commands = parser.add_subparsers(dest="command", required=True)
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
        if args.command == "test":
            data = inspect(args.file, args.max_pixels)
        elif args.command == "compare":
            data = compare(
                args.file, args.other, args.max_mae, args.max_rmse, args.max_error, args.max_pixels
            )
        else:
            data = benchmark(args.file, args.repetitions, args.max_pixels)
        code = 0 if data.get("within_limits", True) else 1
        output = {"ok": code == 0, "data": data}
    except QAError as error:
        code, output = 2, {"ok": False, "error": str(error)}
    print(json.dumps(output, ensure_ascii=False, allow_nan=False))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
