from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .check import run_check
from .probe import RealProbe
from .render import backup_lists, services_table, systems_view
from .validate import validate_file

def default_catalog() -> Path:
    """$FEHRIST_CATALOG, else ./catalog-info.yaml."""
    if os.environ.get("FEHRIST_CATALOG"):
        return Path(os.environ["FEHRIST_CATALOG"])
    return Path.cwd() / "catalog-info.yaml"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="fehrist")
    ap.add_argument("-i", "--inventory", type=Path, default=None, help="catalog-info.yaml (see default_catalog)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate", help="schema, unique names, depends_on resolves")
    sub.add_parser("check", help="compare with reality (read-only); non-zero on drift")
    r = sub.add_parser("render", help="backup lists (JSON) or services table (markdown)")
    r.add_argument("what", choices=["backup", "table", "systems"])
    r.add_argument("--live", action="store_true", help="systems: include running container names")
    args = ap.parse_args(argv)

    path = args.inventory or default_catalog()
    inv, errs = validate_file(path)
    if errs or inv is None:
        print("\n".join(errs), file=sys.stderr)
        return 2
    if args.cmd == "validate":
        print(f"ok: {len(inv.services)} services")
        return 0
    if args.cmd == "check":
        findings = run_check(inv, RealProbe.for_inventory(inv))
        for x in sorted(findings, key=lambda x: (x.code, x.subject)):
            print(x)
        print(f"{len(findings)} drift finding(s)")
        return 1 if findings else 0
    if args.what == "backup":
        print(json.dumps(backup_lists(inv), indent=2))
    elif args.what == "table":
        print(services_table(inv), end="")
    else:
        print(systems_view(inv, RealProbe.for_inventory(inv) if args.live else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
