"""Apoio local às sessões de agentes. Não inicia modelos nem concede aprovação."""

import argparse
import subprocess
import sys
from pathlib import Path

from . import gate, lots, outline
from .catalog import DELIVERED, catalog, skill_names, sync_skills, validate

ROOT = Path(__file__).resolve().parents[1]


def _git(root, *args):
    result = subprocess.run(["git", *args], cwd=root, capture_output=True, check=False)
    return result.stdout.decode("utf8", errors="replace").strip()


def brief(root):
    changes = len(_git(root, "status", "--porcelain").splitlines())
    where = f"{_git(root, 'branch', '--show-current')} {_git(root, 'rev-parse', '--short', 'HEAD')}"
    out = [f"git: {where} · {f'{changes} alterações' if changes else 'limpo'}"]
    lot = lots.current(root)
    if lot:
        verb = "retomar" if lot["state"] == "em execução" else "próximo"
        out.append(f"{verb}: /lote {lot['name']} · {lot['title']} · {lot['state']}")
        if lot["state"] == "em execução":
            out.append(lots.section(lot["text"], "Andamento"))
    else:
        out.append("nenhum lote planejado: a ordem está em docs/roadmap.md, use /plano-lote")
    done = gate.stamp(root)
    out.append(f"gate: {done['summary']}" if done else "gate: não rodado neste código")
    return "\n".join(out)


def preflight(root):
    items = validate(root)
    problems = [p for lot in lots.lots(root) for p in lots.check_lot(lot, items)]
    if problems:
        raise ValueError("\n".join(problems))
    return f"preflight ok · {len(items)} fichas · {len(skill_names(root))} skills"


def close(root, ids):
    """Refuse to call a card done without the index and a gate on this very code."""
    items = catalog(root)
    preflight(root)
    for key in ids:
        if key not in items:
            raise ValueError(f"ficha desconhecida: {key}")
        if items[key]["state"] not in DELIVERED:
            raise ValueError(f"{key} está {items[key]['state']} no índice")
    done = gate.stamp(root)
    if not done:
        raise ValueError("sem gate completo neste código: rode harness gate")
    if not done["node"]:
        raise ValueError("o gate rodou sem Node: a tela não foi testada")
    return f"fechadas: {' '.join(ids)} · {done['summary']} · árvore {done['tree']}"


def verify(root, slices=None):
    preflight(root)
    return gate.full(root, slices)


def build_parser():
    parser = argparse.ArgumentParser(prog="harness")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief", help="onde o trabalho está e o que vem a seguir")
    sub.add_parser("preflight", help="índice, links, skills, tetos e planos de lote")
    sub.add_parser("lote", help="ondas, donos e andamento").add_argument("nome")
    card = sub.add_parser("ficha", help="contrato de uma ficha")
    card.add_argument("id")
    card.add_argument("--tudo", action="store_true", help="com o histórico")
    outline_ = sub.add_parser("mapa", help="símbolos e linhas de um arquivo")
    outline_.add_argument("arquivo")
    outline_.add_argument("--busca")
    gate_ = sub.add_parser("gate", help="verificação completa em fatias")
    gate_.add_argument("--rapido", action="store_true", help="só o que mudou; não fecha onda")
    gate_.add_argument("--fatias", type=int)
    sub.add_parser("verify", help="preflight e gate completo (usado no CI)")
    sub.add_parser("fechar", help="conferir índice e gate").add_argument("ids", nargs="+")
    skills = sub.add_parser("skills", help="copiar skills/ para .agents e .claude")
    skills.add_argument("--apagar", action="store_true", help="retirar as que saíram de skills/")
    return parser


def execute(root, args):
    if args.cmd == "brief":
        return brief(root)
    if args.cmd == "preflight":
        return preflight(root)
    if args.cmd == "lote":
        name, items = args.nome.upper(), catalog(root)
        if name.startswith("F"):
            return lots.show_single(name, items)
        return lots.show_lot(root, name, items)
    if args.cmd == "ficha":
        return lots.show_card(root, args.id.upper(), catalog(root), args.tudo)
    if args.cmd == "mapa":
        return outline.show(root, args.arquivo, args.busca)
    if args.cmd == "gate":
        return gate.quick(root) if args.rapido else verify(root, args.fatias)
    if args.cmd == "verify":
        return verify(root)
    if args.cmd == "fechar":
        return close(root, args.ids)
    return "skills copiadas: " + " ".join(sync_skills(root, args.apagar))


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8")
    args = build_parser().parse_args()
    try:
        print(execute(ROOT, args))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
