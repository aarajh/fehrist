"""Generate backup lists (JSON) and a services table (markdown) from the inventory."""
from __future__ import annotations

from typing import Any

from .model import Inventory, item_host
from .probe import Probe


def backup_lists(inv: Inventory) -> dict[str, Any]:
    hosts: dict[str, dict[str, dict[str, Any]]] = {}
    for s in inv.services:
        for i in s.data:
            if i.alias_of:
                continue
            if i.tier is None:  # DataItem refuses this at load; skipping it here would silently drop data from the backup lists
                raise ValueError(f"{s.name}/{i.name}: no tier and no alias_of")
            h = item_host(s, i)
            tier = inv.tiers[i.tier]
            bucket = hosts.setdefault(h, {}).setdefault(i.tier, {"include": [], "exclude": [], "via_dumps": []})
            if not tier.backup:
                bucket.setdefault("no_backup", []).append({"kind": i.kind, "ref": i.ref, "service": s.name})
                continue
            if i.backup == "via-dumps":
                bucket["via_dumps"].append({"kind": i.kind, "ref": i.ref, "service": s.name})
                continue
            if i.backup == "escrow":  # optional key: only present when a tier has escrowed items
                bucket.setdefault("escrow", []).append({"kind": i.kind, "ref": i.ref, "service": s.name})
                continue
            bucket["include"].append(
                {"kind": i.kind, "ref": i.ref, "service": s.name, "name": i.name, "excludes": list(i.excludes)}
            )
            for e in i.excludes:
                if e not in bucket["exclude"]:
                    bucket["exclude"].append(e)
    for by_tier in hosts.values():
        for bucket in by_tier.values():
            bucket["escrow"] = sorted(bucket["escrow"], key=lambda x: (x["kind"], x["ref"])) if "escrow" in bucket else None
            if bucket["escrow"] is None:
                del bucket["escrow"]
            bucket["via_dumps"].sort(key=lambda x: (x["kind"], x["ref"]))
            bucket["include"].sort(key=lambda x: (x["kind"], x["ref"]))
            bucket.setdefault("no_backup", [])
            bucket["no_backup"].sort(key=lambda x: (x["kind"], x["ref"]))
    retention = {t: tier.model_dump(exclude={"desc", "offsite"}) for t, tier in inv.tiers.items()}
    doc = {
        "retention": retention,
        "anonymous_volumes_tier": inv.anonymous_volumes_tier,
        "hosts": {h: hosts[h] for h in inv.hosts if h in hosts},
    }
    # Optional key, present only when a tier configures an offsite copy (existing keys keep their shape).
    offsite = {}
    for t, tier in inv.tiers.items():
        if tier.offsite:
            sources: list[dict[str, Any]] = [{"host": item_host(s, i), "kind": i.kind, "ref": i.ref, "excludes": list(i.excludes)}
                       for s in inv.services for i in s.data
                       if i.tier == t and not i.alias_of and i.backup is None]
            planned: list[dict[str, Any]] = [{"source": i.offsite.source or i.ref, "dest": i.offsite.dest, "service": s.name, "name": i.name,
                        "producer": i.offsite.producer}
                       for s in inv.services for i in s.data if i.offsite]
            offsite[t] = {**tier.offsite.model_dump(), "items": sorted(planned, key=lambda x: x["dest"]), "sources": sorted(sources, key=lambda x: (x["host"], x["kind"], x["ref"]))}
    if offsite:
        doc["offsite"] = offsite
    return doc


def services_table(inv: Inventory) -> str:
    rows = ["| Component | Host | Kind | Exposure | URL | Owner | Status | Tiers | Purpose |", "|---|---|---|---|---|---|---|---|---|"]
    for s in sorted(inv.services, key=lambda x: (x.host, x.name)):
        tiers = ",".join(sorted({d.tier for d in s.data if d.tier})) or "-"
        rows.append(
            f"| {s.name} | {s.host} | {s.kind} | {s.exposure} | {s.url or '-'} | {s.owner} | {inv.status_of(s)} | {tiers} | {s.purpose} |"
        )
    return "\n".join(rows) + "\n"


def notes_md(inv: Inventory) -> str:
    """Per-component operational notes, grouped by system."""
    out: list[str] = ["### Notes", ""]
    for sysm in sorted(inv.systems, key=lambda x: x.name):
        comps = sorted((s for s in inv.services if s.system == sysm.name and s.notes), key=lambda s: s.name)
        if not comps:
            continue
        out += [f"#### {sysm.name}", ""]
        for s in comps:
            out += [f"- **{s.name}**: {s.notes}", ""]
    return "\n".join(out).rstrip("\n") + "\n"


def systems_view(inv: Inventory, probe: Probe | None = None) -> str:
    """Per-system markdown: components, their containers (with a probe) and data tiers."""
    containers: dict[tuple[str, str], list[str]] = {}
    if probe is not None:
        for h in inv.docker_contexts():
            try:
                for c in probe.containers(h):
                    containers.setdefault((h, c.project or c.name), []).append(c.name)
            except Exception:  # unreadable host: the view just omits its containers
                pass
    out: list[str] = []
    for sysm in sorted(inv.systems, key=lambda x: x.name):
        deps = f" Depends on systems: {', '.join(sysm.depends_on)}." if sysm.depends_on else ""
        out.append(f"## {sysm.name} ({sysm.status})\n\n{sysm.purpose}. Owner: {sysm.owner}.{deps}\n")
        out.append("| Component | Role | Host | Status | Containers | Data (tier) |\n|---|---|---|---|---|---|")
        for s in sorted((x for x in inv.services if x.system == sysm.name), key=lambda x: x.name):
            names = sorted({n for k in [s.name, *s.aliases] for n in containers.get((s.host, k), [])})
            data = ", ".join(f"{d.name} ({d.tier or 'alias'})" for d in s.data) or "-"
            out.append(f"| {s.name} | {s.role or '-'} | {s.host} | {inv.status_of(s)} | {', '.join(names) or '-'} | {data} |")
        out.append("")
    return "\n".join(out)
