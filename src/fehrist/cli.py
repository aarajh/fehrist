from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .catalog import dump_catalog
from .check import Finding, run_check
from .consumers import find_consumers
from .contract import outputs
from .netcheck import run_net_check
from .probe import RealProbe
from .readme import MarkerError, update_block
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
    c = sub.add_parser("check", help="compare with reality (read-only); non-zero on drift")
    c.add_argument("--consumers", action="store_true",
                   help="also flag direct reads of catalog-info.yaml/fehrist.yaml outside this repo")
    fm = sub.add_parser("fmt", help="derive spec.lifecycle from effective status and canonicalise the file")
    fm.add_argument("--check", action="store_true", help="exit 1 if the file would change")
    r = sub.add_parser("render", help="backup lists (JSON) or services table (markdown)")
    r.add_argument("what", choices=["backup", "table", "systems", "all", "readme"])
    r.add_argument("--readme", type=Path, default=None, help="readme: file with the markers (default: `readme` in fehrist.yaml)")
    r.add_argument("--check", action="store_true", help="all: exit 1 if rendered/ is stale")
    r.add_argument("--out", type=Path, help="all: output dir (default: rendered/ beside the catalog)")
    r.add_argument("--live", action="store_true", help="systems: include running container names")
    args = ap.parse_args(argv)

    path = args.inventory or default_catalog()
    inv, errs = validate_file(path)
    if args.cmd == "fmt" and inv is not None:
        errs = [e for e in errs if "spec.lifecycle is" not in e]  # exactly what fmt repairs
    if errs or inv is None:
        print("\n".join(errs), file=sys.stderr)
        return 2
    if args.cmd == "validate":
        print(f"ok: {len(inv.services)} services")
        return 0
    if args.cmd == "fmt":
        want = dump_catalog(inv)
        if path.read_text() == want:
            return 0
        if args.check:
            print(f"{path.name} needs `fehrist fmt`", file=sys.stderr)
            return 1
        path.write_text(want)
        print(f"rewrote {path.name}")
        return 0
    if args.cmd == "check":
        findings = run_check(inv, RealProbe.for_inventory(inv))
        findings += run_net_check(inv, Path(inv.dns.state).expanduser(), Path(inv.tunnel_state_dir).expanduser())
        if args.consumers:
            roots = [Path(r).expanduser() for r in inv.consumer_roots]
            findings += [Finding("unreadable", str(r), "consumer root is not a directory") for r in roots if not r.is_dir()]
            findings += [Finding("direct-read", hit, "reads fehrist files directly; use rendered/*.vN.json or the CLI")
                         for hit in find_consumers([r for r in roots if r.is_dir()], path.parent,
                                                   [Path(e).expanduser() for e in inv.consumer_excludes])]
        for x in sorted(findings, key=lambda x: (x.code, x.subject)):
            print(x)
        print(f"{len(findings)} drift finding(s)")
        return 1 if findings else 0
    if args.what == "readme":
        readme = args.readme or Path(inv.readme).expanduser()
        old = readme.read_text()
        try:
            new = update_block(old, outputs(inv)["services.v1.md"] + "\n" + outputs(inv)["notes.v1.md"])
        except MarkerError as e:
            print(f"{readme}: {e}", file=sys.stderr)
            return 2
        if new == old:
            return 0
        if args.check:
            print(f"{readme} is stale; run `fehrist render readme`", file=sys.stderr)
            return 1
        readme.write_text(new)
        print(f"updated {readme}")
        return 0
    if args.what == "all":
        out = args.out or path.parent / "rendered"
        files = outputs(inv)
        if args.check:
            stale = [n for n, t in files.items() if not (out / n).exists() or (out / n).read_text() != t]
            extra = [p.name for p in out.glob("*") if p.name not in files] if out.is_dir() else []
            if stale or extra:
                print(f"rendered/ is stale ({', '.join(stale + extra)}); run `fehrist render all`", file=sys.stderr)
                return 1
            return 0
        out.mkdir(exist_ok=True)
        for n, t in files.items():
            (out / n).write_text(t)
        return 0
    if args.what == "backup":
        print(json.dumps(backup_lists(inv), indent=2))
    elif args.what == "table":
        print(services_table(inv), end="")
    else:
        print(systems_view(inv, RealProbe.for_inventory(inv) if args.live else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
