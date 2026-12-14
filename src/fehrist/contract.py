"""Published contract: versioned outputs consumers read instead of parsing the catalog."""
from __future__ import annotations

import ipaddress
import json
from typing import Any
from urllib.parse import urlsplit

from .model import Inventory
from .render import backup_lists, notes_md, services_table

SCHEMA_VERSION = 1
TUNNEL_V2_VERSION = 2  # tunnel.v2.json: rules carry their tunnel and optional path


def _hostname(url: str | None) -> str | None:
    host = urlsplit(url).hostname if url else None
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
        return None  # IP literals are not DNS names
    except ValueError:
        return host


def systems_doc(inv: Inventory) -> dict[str, Any]:
    out = []
    for sysm in sorted(inv.systems, key=lambda x: x.name):
        comps = []
        for s in sorted((x for x in inv.services if x.system == sysm.name), key=lambda x: x.name):
            comps.append({
                "name": s.name, "role": s.role, "host": s.host, "kind": s.kind, "status": inv.status_of(s),
                "exposure": s.exposure, "url": s.url, "owner": s.owner, "depends_on": inv.effective_depends_on(s),
                "data": [{"name": d.name, "kind": d.kind, "ref": d.ref, "tier": d.tier, "alias_of": d.alias_of,
                          "host": d.host or s.host} for d in s.data],
            })
        out.append({"name": sysm.name, "owner": sysm.owner, "purpose": sysm.purpose, "status": sysm.status,
                    "components": comps})
    return {"schema_version": SCHEMA_VERSION, "systems": out}


def dns_doc(inv: Inventory) -> dict[str, Any]:
    """Non-retired components with a URL: one entry per DNS name (several components may share a host on different ports);
    `component` is the first claimant by name. validate rejects claimants that disagree."""
    entries: dict[str, dict[str, Any]] = {}
    public = {h for x in inv.services for h in x.public_hostnames}  # those live in tunnel.v1
    for s in sorted(inv.services, key=lambda x: x.name):
        name = _hostname(s.url)
        if name and inv.status_of(s) != "retired" and name not in public:  # dormant means keep as is
            entries.setdefault(name, {"name": name, "component": s.name, "target_host": s.host, "exposure": s.exposure})
    return {"schema_version": SCHEMA_VERSION, "entries": sorted(entries.values(), key=lambda e: e["name"])}


def _tunnel_rules(inv: Inventory) -> list[dict[str, str]]:
    """One rule per public hostname of a non-retired public component, with its tunnel's service and optional path."""
    rules = []
    for s in inv.services:
        if s.exposure != "public" or s.ingress != "tunnel" or inv.status_of(s) == "retired":
            continue
        tunnel = inv.tunnel_of(s)
        for h in s.public_hostnames:
            rule = {"hostname": h, "component": s.name, "tunnel": tunnel, "service": inv.tunnels[tunnel].ingress_service}
            if s.public_path is not None:
                # Wrapped so that an alternation in the catalog pattern can never match outside the anchors.
                rule["path"] = f"^(?:{s.public_path})$"
            rules.append(rule)
    return sorted(rules, key=lambda r: (r["tunnel"], r["hostname"]))


def tunnel_doc(inv: Inventory) -> dict[str, Any]:
    """tunnel.v1: what the single-tunnel (default tunnel) consumer routes. A v1 reader knows neither tunnels nor paths, so
    it gets only the hostnames it can route correctly: another tunnel's rule would go to the wrong connector, and a
    path-restricted rule would expose the whole host. Those rules appear in tunnel.v2 only."""
    rules = [{k: r[k] for k in ("hostname", "component", "service")}
             for r in _tunnel_rules(inv) if r["tunnel"] == inv.default_tunnel and "path" not in r]
    return {"schema_version": SCHEMA_VERSION, "ingress": sorted(rules, key=lambda r: r["hostname"])}


def tunnel_v2_doc(inv: Inventory) -> dict[str, Any]:
    """tunnel.v2: `tunnels` names every defined tunnel, even one with no rules, so a consumer can key by it. `ingress`
    holds every rule with its tunnel name, service and, when set, the `^(?:...)$` path regex the connector may expose."""
    return {"schema_version": TUNNEL_V2_VERSION, "tunnels": sorted(inv.tunnels), "ingress": _tunnel_rules(inv)}


def drift_doc(inv: Inventory) -> dict[str, Any]:
    """What a deploy drift check watches: expected containers, units and migration dirs. Order is the drift block's `order`, then name."""
    conts, units, disabled = [], [], {}
    for s in inv.services:
        if not s.drift:
            continue
        for c in s.drift.containers:
            r = s.drift.resolved(c)
            conts.append((c.order, c.name, {
                "name": r["name"], "container": r["container"], "repo_root": r["repo_root"],
                "source_paths": list(r["source_paths"] or []), "schema": r["schema_name"],
                "alembic_dir": r["alembic_dir"], "database": r["database"]}))
        if s.drift.persistent:
            units.append((s.drift.order, s.source))
        if s.drift.expected_disabled:
            disabled[s.source] = s.drift.expected_disabled
    return {"schema_version": SCHEMA_VERSION,
            "container_services": [d for _, _, d in sorted(conts, key=lambda x: x[:2])],
            "persistent_systemd": [u for _, u in sorted(units)],
            "expected_disabled": dict(sorted(disabled.items()))}


def _json(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=False) + "\n"


def outputs(inv: Inventory) -> dict[str, str]:
    return {
        "backup-lists.v1.json": _json({"schema_version": SCHEMA_VERSION, **backup_lists(inv)}),
        "systems.v1.json": _json(systems_doc(inv)),
        "services.v1.md": services_table(inv),
        "notes.v1.md": notes_md(inv),
        "dns.v1.json": _json(dns_doc(inv)),
        "drift-targets.v1.json": _json(drift_doc(inv)),
        "tunnel.v1.json": _json(tunnel_doc(inv)),
        "tunnel.v2.json": _json(tunnel_v2_doc(inv)),
    }
