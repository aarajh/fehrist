"""Published contract: versioned outputs consumers read instead of parsing the catalog."""
from __future__ import annotations

import ipaddress
import json
from typing import Any
from urllib.parse import urlsplit

from .model import Inventory
from .render import backup_lists, services_table

SCHEMA_VERSION = 1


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
                "exposure": s.exposure, "url": s.url, "owner": s.owner, "depends_on": s.depends_on,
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
    for s in sorted(inv.services, key=lambda x: x.name):
        name = _hostname(s.url)
        if name and inv.status_of(s) != "retired":  # dormant means keep as is
            entries.setdefault(name, {"name": name, "component": s.name, "target_host": s.host, "exposure": s.exposure})
    return {"schema_version": SCHEMA_VERSION, "entries": sorted(entries.values(), key=lambda e: e["name"])}


def _json(doc: dict[str, Any]) -> str:
    return json.dumps(doc, indent=2, sort_keys=False) + "\n"


def outputs(inv: Inventory) -> dict[str, str]:
    return {
        "backup-lists.v1.json": _json({"schema_version": SCHEMA_VERSION, **backup_lists(inv)}),
        "systems.v1.json": _json(systems_doc(inv)),
        "services.v1.md": services_table(inv),
        "dns.v1.json": _json(dns_doc(inv)),
    }
