# -*- coding: utf-8 -*-
"""CLI: classify / repair / recover pseudo-programs.

Replaces crude directory-level quarantine with per-program triage:

    python -m yanzhiti.agents.experience.pp_cli report
    python -m yanzhiti.agents.experience.pp_cli recover <quarantine_dir> [--dry-run]

Exit codes: 0 ok, 1 unrepairable programs remain, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .pseudo_program import (
    PseudoProgram,
    PseudoProgramRepairer,
    get_pseudo_program_store,
)


def _cmd_report(_args) -> int:
    store = get_pseudo_program_store()
    rep = PseudoProgramRepairer()
    programs = store.list_all()
    buckets = {"valid": 0, "repairable": 0, "unrepairable": 0}
    print(f"active dir: {store.data_dir}")
    print(f"{'verdict':13} {'uses':>5} {'ok':>4} {'spec'}")
    for data in programs:
        prog = PseudoProgram.from_dict(data)
        verdict = rep.classify(prog)
        buckets[verdict] = buckets.get(verdict, 0) + 1
        print(f"{verdict:13} {data.get('uses', 0):>5} "
              f"{data.get('successes', 0):>4} {prog.spec[:52]}")
    print(f"\ntotal={len(programs)} {buckets}")
    return 1 if buckets.get("unrepairable") else 0


def _cmd_recover(args) -> int:
    store = get_pseudo_program_store()
    summary = store.recover_directory(args.source, dry_run=args.dry_run)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.dry_run:
        print("\n(dry run — nothing written)")
    return 1 if summary.get("unrepairable") else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pp_cli", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("report", help="classify the active pseudo-programs")

    p_rec = sub.add_parser("recover", help="recover a quarantined directory")
    p_rec.add_argument("source", help="directory containing quarantined programs")
    p_rec.add_argument("--dry-run", action="store_true",
                       help="classify and repair in memory only, write nothing")

    args = parser.parse_args(argv)
    if args.cmd == "report":
        return _cmd_report(args)
    if args.cmd == "recover":
        return _cmd_recover(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
