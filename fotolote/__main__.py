"""Command line entry point for creating a private photo inventory."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .inventory import save_inventory


def main() -> int:
    parser = argparse.ArgumentParser(prog="fotolote")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--session", required=True)
    parser.add_argument("--prefer-raw", action="store_true")
    args = parser.parse_args()

    try:
        result = save_inventory(
            source=args.source,
            output=args.output,
            session=args.session,
            prefer_raw=args.prefer_raw,
        )
    except ValueError:
        print("Erro: inventário inválido.", file=sys.stderr)
        return 1
    except OSError:
        print("Erro: não foi possível salvar o inventário.", file=sys.stderr)
        return 1

    print(json.dumps(result["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
