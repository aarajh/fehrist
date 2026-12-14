"""Inventory validation beyond what the pydantic schema enforces."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import yaml

from .catalog import annotation_keys, from_entities
from .contract import _hostname as _dns_name
from .model import STATUS_RANK, Inventory, item_host


APPROVED = re.compile(r"^\S+ \d{4}-\d{2}-\d{2}")


# cloudflared matches `path` with Go's RE2, which has no lookaround and no backreferences. The scan takes each `\x`
# escape whole, so an escaped backslash before a digit (`\\1`) is not read as a backreference.
_ESCAPE_OR_LOOKAROUND = re.compile(r"\\.|\(\?(?:=|!|<=|<!|P=)", re.DOTALL)
_ENDS_WITH_ANCHOR = re.compile(r"(?<!\\)(?:\\\\)*\$$")  # a `$` that no odd run of backslashes escapes


def _non_re2(pattern: str) -> str | None:
    """The first construct in `pattern` that RE2 refuses, or None."""
    for m in _ESCAPE_OR_LOOKAROUND.finditer(pattern):
        if m[0].startswith("(?") or m[0][1] in "123456789":
            return m[0]
    return None


def _path_problems(pattern: str) -> list[str]:
    """Why `pattern` cannot be a tunnel path rule. A pattern that is not anchored at both ends can match anywhere in the path and expose more than intended."""
    if not pattern.startswith("^") or not _ENDS_WITH_ANCHOR.search(pattern):
        return ["must start with ^ and end with $"]
    if bad := _non_re2(pattern):
        return [f"uses {bad!r}, which cloudflared's RE2 does not support"]
    try:
        re.compile(pattern)
    except re.error as e:
        return [f"is not a valid regex ({e})"]
    return []


def load(path: Path) -> tuple[Inventory | None, list[str]]:
    """`path` is the entity file (catalog-info.yaml); tiers/retention come from fehrist.yaml beside it."""
    docs = [d for d in yaml.safe_load_all(path.read_text()) if d]
    config = yaml.safe_load((path.parent / "fehrist.yaml").read_text())
    if not isinstance(config, dict):  # a blank file loads as None
        return None, ["schema: fehrist.yaml must be a mapping of config keys"]
    return from_entities(docs, config)


def problems(inv: Inventory) -> list[str]:
    out: list[str] = []
    for tier in ("T1", "T2", "T3", "T4", "T5"):
        if tier not in inv.tiers:
            out.append(f"tier {tier} is not defined")
    for pat in inv.cache_volumes:
        if not (pat.startswith("^") and pat.endswith("$")):
            out.append(f"cache_volumes: {pat!r} must start with ^ and end with $")
        try:
            re.compile(pat)
        except re.error as e:
            out.append(f"cache_volumes: {pat!r} is not a valid regex: {e}")
    if inv.default_tunnel not in inv.tunnels:
        out.append(f"tunnel {inv.default_tunnel} is not defined (public components without a tunnel use it)")
    pve_hosts = [h for h, c in inv.hosts.items() if c.proxmox]
    approved_ann = annotation_keys(inv.annotation_prefix)[1]
    names = [s.name for s in inv.services]
    for n, count in Counter(names).items():
        if count > 1:
            out.append(f"duplicate service name: {n}")
    known = set(names)
    for n, count in Counter(x.name for x in inv.systems).items():
        if count > 1:
            out.append(f"duplicate system name: {n}")
    systems = {x.name: x for x in inv.systems}
    used = {s.system for s in inv.services}
    for n in sorted(set(systems) - used):
        out.append(f"system {n} has no components")
    for x in inv.systems:
        for d in x.depends_on:
            if d not in systems:
                out.append(f"system {x.name}: depends_on {d!r} does not resolve")
            if d == x.name:
                out.append(f"system {x.name}: depends on itself")
    for s in inv.services:
        sysm = systems.get(s.system)
        if sysm is None:
            out.append(f"{s.name}: system {s.system!r} does not exist")
        elif s.status and STATUS_RANK[s.status] > STATUS_RANK[sysm.status]:
            out.append(f"{s.name}: status {s.status} is more alive than system {sysm.name} ({sysm.status})")
    for s in inv.services:
        for a in s.aliases:
            if a in known and a != s.name and next(x for x in inv.services if x.name == a).host == s.host:
                out.append(f"{s.name}: alias {a!r} collides with a service name")
        for d in s.depends_on:
            if d not in known:
                out.append(f"{s.name}: depends_on {d!r} does not resolve")
            if d == s.name:
                out.append(f"{s.name}: depends on itself")
        if s.exposure == "public":
            if not s.public_approved or not APPROVED.match(s.public_approved):
                out.append(f"{s.name}: public component needs annotation {approved_ann}: '<who> <YYYY-MM-DD> ...'")
            if not s.public_hostnames:
                out.append(f"{s.name}: public component needs spec.fehrist.public_hostnames")
        elif s.public_hostnames:
            out.append(f"{s.name}: public_hostnames only apply to exposure public")
        if s.exposure != "public":
            for field in ("tunnel", "public_path"):
                if getattr(s, field) is not None:
                    out.append(f"{s.name}: {field} only applies to exposure public")
            if s.ingress != "tunnel":
                out.append(f"{s.name}: ingress only applies to exposure public")
        elif s.ingress == "direct":
            for field in ("tunnel", "public_path"):
                if getattr(s, field) is not None:
                    out.append(f"{s.name}: {field} needs ingress tunnel, not direct")
        # `is not None`: an empty string is a value to refuse, not a spelling of "default tunnel" or "whole host".
        if s.tunnel is not None and s.tunnel not in inv.tunnels:
            out.append(f"{s.name}: tunnel {s.tunnel!r} is not defined in tunnels (have {sorted(inv.tunnels)})")
        if s.public_path is not None:
            out += [f"{s.name}: public_path {s.public_path!r} {why}" for why in _path_problems(s.public_path)]
        if s.drift and (s.drift.persistent or s.drift.expected_disabled) and s.kind != "systemd":
            out.append(f"{s.name}: drift.persistent/expected_disabled only apply to systemd components")
        if s.drift:
            for c in s.drift.containers:
                r = s.drift.resolved(c)
                if not r["repo_root"] or r["source_paths"] is None:
                    out.append(f"{s.name}/{c.name}: drift needs repo_root and source_paths (own or shared)")
        if s.drift and s.drift.containers and s.kind != "compose":
            out.append(f"{s.name}: drift.containers only applies to compose components")
        for i in s.data:
            if i.offsite:
                d = i.offsite.dest
                if d.startswith("/") or ".." in d.split("/") or not d.strip("/"):
                    out.append(f"{s.name}/{i.name}: offsite dest {d!r} must be a relative path without '..'")
                if i.kind != "path" and not i.offsite.source:
                    out.append(f"{s.name}/{i.name}: offsite needs an explicit source for a {i.kind} item")
        for n, count in Counter(i.name for i in s.data).items():
            if count > 1:
                out.append(f"{s.name}: duplicate data item name {n}")
        for i in s.data:
            if i.kind == "pgdb" and i.excludes:
                out.append(f"{s.name}/{i.name}: excludes not allowed on pgdb")
            if i.tier and i.tier not in inv.tiers:
                out.append(f"{s.name}/{i.name}: tier {i.tier} not defined in tiers")
        if s.kind in ("vm", "lxc") and s.host not in pve_hosts and not s.source.startswith(("libvirt:", "qemu:")):
            out.append(f"{s.name}: qm VM must be on host {' or '.join(pve_hosts)}")
    hosts = Counter(h for s in inv.services for h in s.public_hostnames)
    for h, count in hosts.items():
        if count > 1:
            out.append(f"public hostname {h} claimed by more than one component")
    claims: dict[str, set[str]] = {}
    for s in inv.services:
        host = _dns_name(s.url)
        if host and inv.status_of(s) != "retired" and host not in {h for x in inv.services for h in x.public_hostnames}:
            claims.setdefault(host, set()).add(s.host)
    for host, targets in sorted(claims.items()):
        if len(targets) > 1:
            out.append(f"url host {host} is claimed with different target hosts: {sorted(targets)}")
    dests = Counter(i.offsite.dest for s in inv.services for i in s.data if i.offsite)
    for d, count in dests.items():
        if count > 1:
            out.append(f"offsite dest {d} is used by more than one item")
    items = {f"{s.name}/{i.name}": i for s in inv.services for i in s.data}
    for s in inv.services:
        for i in s.data:
            if i.alias_of:
                t = items.get(i.alias_of)
                if t is None or t.kind != "path" or t.alias_of:
                    out.append(f"{s.name}/{i.name}: alias_of {i.alias_of!r} must name a non-alias path item")
    # one owner per (host, kind, ref)
    seen: dict[tuple[str, str, str], str] = {}
    for s in inv.services:
        for i in s.data:
            key = (item_host(s, i), i.kind, i.ref)
            if key in seen:
                out.append(f"{s.name}/{i.name}: {i.kind} {i.ref} on {key[0]} already owned by {seen[key]}")
            seen[key] = s.name
    return out


def validate_file(path: Path) -> tuple[Inventory | None, list[str]]:
    inv, errs = load(path)
    if inv is None:
        return None, errs
    return inv, errs + problems(inv)
