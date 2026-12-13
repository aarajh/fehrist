"""Compare the inventory with reality, read-only. Any finding is drift."""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TypeVar

from .model import Inventory, Service, item_host
from .probe import Container, Probe, ProbeError, Volume

T = TypeVar("T")
ANON = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Finding:
    code: str  # kind of drift, such as uncatalogued, missing or tunnel-extra; check, netcheck and consumers each add their own
    subject: str
    msg: str

    def __str__(self) -> str:
        return f"{self.code:16} {self.subject}: {self.msg}"


def _names(svc: Service) -> set[str]:
    return {svc.name, *svc.aliases}


def _by_host(inv: Inventory) -> dict[str, dict[str, Service]]:
    out: dict[str, dict[str, Service]] = defaultdict(dict)
    for s in inv.services:
        for n in _names(s):
            out[s.host][n] = s
    return out


def _under(p: str, root: str) -> bool:
    return p == root or p.startswith(root.rstrip("/") + "/")


def run_check(inv: Inventory, probe: Probe) -> list[Finding]:
    f: list[Finding] = []
    by_host = _by_host(inv)

    def guard(label: str, fn: Callable[[], T]) -> T | None:
        try:
            return fn()
        except ProbeError as e:
            f.append(Finding("unreadable", label, str(e)))
            return None

    containers: dict[str, list[Container]] = {}
    volumes: dict[str, list[Volume]] = {}
    for h in inv.docker_contexts():
        host_containers = guard(f"containers@{h}", partial(probe.containers, h))
        host_volumes = guard(f"volumes@{h}", partial(probe.volumes, h))
        if host_containers is not None:
            containers[h] = host_containers
        if host_volumes is not None:
            volumes[h] = host_volumes

    # containers / compose projects
    for h, cs in containers.items():
        groups: dict[str, list[Container]] = defaultdict(list)
        for c in cs:
            if not c.ephemeral:
                groups[c.project or c.name].append(c)
        for g, members in groups.items():
            svc = by_host[h].get(g)
            if svc is None:
                f.append(Finding("uncatalogued", f"{h}/{g}", "compose project or container has no service entry"))
            elif inv.status_of(svc) == "retired":
                f.append(Finding("retired-present", f"{h}/{g}", f"service {svc.name} is retired but containers exist"))
        for s in inv.services:
            if s.host != h or s.kind != "compose" or inv.status_of(s) != "live":
                continue
            mine = [c for g, m in groups.items() if g in _names(s) for c in m]
            if not mine:
                if not s.on_demand:
                    f.append(Finding("missing", f"{h}/{s.name}", "live compose service has no container"))
            elif not s.on_demand and not any(c.running for c in mine):
                f.append(Finding("not-running", f"{h}/{s.name}", "live service has containers but none running"))

    # volumes
    caches = [re.compile(p) for p in inv.cache_volumes]
    for h, vs in volumes.items():
        volume_refs = {i.ref for s in inv.services for i in s.data if i.kind == "volume" and item_host(s, i) == h}
        for v in vs:
            if v.name in volume_refs or ANON.match(v.name) or any(c.match(v.name) for c in caches):
                continue
            svc = by_host[h].get(v.project) if v.project else None
            if svc is None:
                f.append(Finding("uncatalogued", f"{h}/volume {v.name}", "no data item and no catalogued compose project"))
            elif not svc.data:
                f.append(Finding("no-tier", f"{h}/volume {v.name}", f"service {svc.name} has no data item to inherit a tier from"))
        have = {v.name for v in vs}
        for s in inv.services:
            for i in s.data:
                if inv.status_of(s) == "retired" and i.kind == "volume" and item_host(s, i) == h and i.ref in have:
                    outside = [c.name for c in containers.get(h, []) if c.running and i.ref in c.volumes
                               and (c.project or c.name) not in _names(s)]
                    if outside:
                        f.append(Finding("mounted-by-live", f"{h}/volume {i.ref}",
                                         f"filed under retired {s.name} but mounted by running {', '.join(outside)}; reassign it"))
                    else:
                        f.append(Finding("retired-present", f"{h}/volume {i.ref}", f"service {s.name} is retired but its volume exists"))
        for s in inv.services:
            if inv.status_of(s) != "live":
                continue
            for i in s.data:
                if i.kind == "volume" and item_host(s, i) == h and i.ref not in have:
                    f.append(Finding("missing", f"{h}/volume {i.ref}", f"data item {s.name}/{i.name} not found"))

    # VMs
    pve = inv.probes.proxmox_ssh
    vms = guard(f"vms@{pve}", probe.vms)
    if vms is not None:
        qm = {s.source.removeprefix("qm:"): s for s in inv.services if s.kind == "vm" and s.source.startswith("qm:")}
        for vid, name in vms.items():
            if vid not in qm:
                f.append(Finding("uncatalogued", f"{pve}/vm {vid}", f"VM {name} has no service entry"))
        for vid, s in qm.items():
            if inv.status_of(s) == "live" and vid not in vms:
                f.append(Finding("missing", f"{pve}/vm {vid}", f"{s.name} not in qm list"))
            if inv.status_of(s) == "retired" and vid in vms:
                f.append(Finding("retired-present", f"{pve}/vm {vid}", f"{s.name} is retired but exists"))
        for s in inv.services:
            for i in s.data:
                if i.kind == "vm-disk" and inv.status_of(s) == "live" and i.ref not in vms:
                    f.append(Finding("missing", f"{pve}/vm-disk {i.ref}", f"data item {s.name}/{i.name} not found"))

    # pg databases
    pg = inv.probes.postgres.host
    dbs = guard(f"pgdbs@{pg}", probe.pgdbs)
    if dbs is not None:
        want = {i.ref: s for s in inv.services for i in s.data if i.kind == "pgdb" and item_host(s, i) == pg}
        for d in sorted(dbs - want.keys()):
            f.append(Finding("uncatalogued", f"{pg}/pgdb {d}", "database has no data item"))
        for d, s in want.items():
            if d not in dbs and inv.status_of(s) == "live":
                f.append(Finding("missing", f"{pg}/pgdb {d}", f"data item of {s.name} not found"))

    # compose dirs
    here = inv.scan_host
    layout = Path(inv.services_dir).name  # components name their compose file as `<layout>/<dir>/docker-compose.yml`
    dirs = guard(f"compose_dirs@{here}", probe.compose_dirs)
    if dirs is not None:
        for d in sorted(dirs):
            owners = [s for s in inv.services if d in _names(s) or f"{layout}/{d}/" in s.source]
            if not owners:
                f.append(Finding("uncatalogued", f"{here}/{layout}/{d}", "compose dir has no service entry"))

    # paths
    items = [(s, i) for s in inv.services for i in s.data if i.kind == "path" and item_host(s, i) == here]
    refs = [i.ref for _, i in items]
    scan = list(inv.scan_roots)
    for r in refs:
        for root in inv.scan_roots:
            if _under(r, root) and r != root:
                parent = r.rsplit("/", 1)[0]
                while len(parent) > len(root.rstrip("/")):
                    scan.append(parent)
                    parent = parent.rsplit("/", 1)[0]
    seen: set[str] = set()
    for d in dict.fromkeys(scan):
        if not probe.exists(d):
            continue
        kids = guard(f"list {d}", partial(probe.list_dir, d))
        for p in kids or []:
            if p in seen:
                continue
            seen.add(p)
            covered = any(_under(p, r) for r in refs) or any(_under(r, p) for r in refs)
            if not covered:
                f.append(Finding("uncatalogued", f"{here}/path {p}", "no data item covers this path"))
    ident: dict[tuple[int, int], str] = {}
    for s, i in items:
        if i.alias_of:
            continue
        key = probe.identity(i.ref)
        if key is None:
            continue
        if key in ident:
            f.append(Finding("duplicate-path", f"{here}/path {i.ref}", f"same inode as {ident[key]}; declare one as alias_of"))
        ident[key] = i.ref
    by_name = {f"{s.name}/{i.name}": i for s in inv.services for i in s.data}
    for s, i in items:
        if not i.alias_of:
            continue
        t = by_name.get(i.alias_of)
        a, b = probe.identity(i.ref), probe.identity(t.ref) if t else None
        child = probe.identity(i.ref.rstrip("/") + "/" + t.ref.rsplit("/", 1)[-1]) if t else None
        if a is not None and b is not None and b not in (a, child):
            f.append(Finding("alias-mismatch", f"{here}/path {i.ref}", f"is not the same data as {i.alias_of}"))
    for s, i in items:
        if inv.status_of(s) == "live" and not probe.exists(i.ref):
            f.append(Finding("missing", f"{here}/path {i.ref}", f"data item {s.name}/{i.name} not found"))
    return f
