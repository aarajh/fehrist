"""The entity file format (System / Component / Resource) <-> Inventory.

Our extras live under `spec.fehrist`; a status override under annotation `<annotation_prefix>/status`.
Tiers, retention, scan roots and cache volume patterns are not entities: they live in the sibling `fehrist.yaml`.
"""
from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter, ValidationError

from .model import NAME, Inventory, NonEmpty

API = "fehrist/v1"
LIFECYCLE = {"live": "production", "dormant": "experimental", "retired": "deprecated"}
FROM_LIFECYCLE = {v: k for k, v in LIFECYCLE.items()}
RESOURCE_ROLES = {"db": "database", "cache": "cache", "vm": "virtual-machine", "storage": "storage"}
COMPONENT_TYPES = {"app": "service", "api": "service", "frontend": "website", "worker": "worker",
                   "proxy": "service", "monitor": "service", "tool": "tool", "ci": "ci", "backup-copy": "backup", "key-server": "service", "host": "host", "other": "other"}
FEHRIST_KEYS = {"host", "kind", "source", "exposure", "role", "aliases", "on_demand", "drift", "notes", "public_hostnames", "ingress", "tunnel", "public_path", "data"}


def annotation_keys(prefix: str) -> tuple[str, str]:
    """The status and public-approved annotation keys under `prefix`."""
    return f"{prefix}/status", f"{prefix}/public-approved"


def header(prefix: str) -> str:
    return (
        "# fehrist catalog: System, Component and Resource entities. fehrist keys are under spec.fehrist;\n"
        f"# a status override is annotation {annotation_keys(prefix)[0]}. spec.lifecycle is derived: run `fehrist fmt`.\n"
    )


def dump_catalog(inv: Inventory) -> str:
    """Canonical text of the entity file; spec.lifecycle comes from the effective status."""
    import yaml

    return header(inv.annotation_prefix) + yaml.safe_dump_all(to_entities(inv), sort_keys=False, width=120, explicit_start=True)


def _ref(kind: str, name: str) -> str:
    return f"{kind}:{name}"


def to_entities(inv: Inventory) -> list[dict[str, Any]]:
    kinds = {s.name: ("resource" if s.role in RESOURCE_ROLES else "component") for s in inv.services}
    docs: list[dict[str, Any]] = []
    status_ann, approved_ann = annotation_keys(inv.annotation_prefix)
    for sysm in inv.systems:
        meta: dict[str, Any] = {"name": sysm.name, "description": sysm.purpose}
        if sysm.status != "live":
            meta["annotations"] = {status_ann: sysm.status}
        sys_spec: dict[str, Any] = {"owner": sysm.owner}
        if sysm.depends_on:
            sys_spec["fehrist"] = {"dependsOn": [_ref("system", d) for d in sysm.depends_on]}
        docs.append({"apiVersion": API, "kind": "System", "metadata": meta, "spec": sys_spec})
    for s in inv.services:
        is_res = kinds[s.name] == "resource"
        role = s.role or "other"
        meta = {"name": s.name, "description": s.purpose}
        ann: dict[str, str] = {}
        if s.status:
            ann[status_ann] = s.status
        if s.public_approved:
            ann[approved_ann] = s.public_approved
        if ann:
            meta["annotations"] = ann
        if s.url:
            meta["links"] = [{"url": s.url}]
        spec: dict[str, Any] = {
            "type": RESOURCE_ROLES[role] if is_res else COMPONENT_TYPES.get(role, "other"),
            "lifecycle": LIFECYCLE[inv.status_of(s)],
            "owner": s.owner,
            "system": s.system,
        }
        if s.depends_on:
            spec["dependsOn"] = [_ref(kinds[d], d) for d in s.depends_on]
        fe: dict[str, Any] = {"host": s.host, "kind": s.kind, "source": s.source, "exposure": s.exposure}
        if s.role:
            fe["role"] = s.role
        if s.aliases:
            fe["aliases"] = s.aliases
        if s.on_demand:
            fe["on_demand"] = True
        if s.public_hostnames:
            fe["public_hostnames"] = s.public_hostnames
        if s.ingress != "tunnel":
            fe["ingress"] = s.ingress
        for field in ("tunnel", "public_path"):
            if getattr(s, field) is not None:  # an empty value must survive to validation, not vanish here
                fe[field] = getattr(s, field)
        if s.notes:
            fe["notes"] = s.notes
        if s.drift:
            fe["drift"] = s.drift.model_dump(exclude_unset=True, by_alias=True)
        if s.data:
            fe["data"] = [i.model_dump(exclude_none=True, exclude_defaults=True) | {"name": i.name, "kind": i.kind, "ref": i.ref}
                          for i in s.data]
        spec["fehrist"] = fe
        docs.append({"apiVersion": API, "kind": "Resource" if is_res else "Component", "metadata": meta, "spec": spec})
    return docs


def from_entities(docs: list[dict[str, Any]], config: dict[str, Any]) -> tuple[Inventory | None, list[str]]:
    try:  # the annotation keys are needed before the Inventory exists, so the prefix is checked on its own first
        prefix = TypeAdapter(NonEmpty).validate_python(config.get("annotation_prefix"))
    except ValidationError as e:
        return None, [f"schema: annotation_prefix: {err['msg']}" for err in e.errors()]
    status_ann, approved_ann = annotation_keys(prefix)
    errs: list[str] = []
    systems: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    lifecycles: dict[str, str] = {}
    for d in docs:
        if not isinstance(d, dict):
            errs.append("entity is not a mapping")
            continue
        kind = d.get("kind")
        meta, spec = d.get("metadata") or {}, d.get("spec") or {}
        name = meta.get("name", "?")
        where = f"{kind}:{name}"
        if d.get("apiVersion") != API:
            errs.append(f"{where}: apiVersion must be {API}")
        if kind not in ("System", "Component", "Resource"):
            errs.append(f"{where}: unsupported kind")
            continue
        if not NAME.match(str(name)):
            errs.append(f"{where}: invalid metadata.name")
        if not spec.get("owner"):
            errs.append(f"{where}: spec.owner is required")
        ann = meta.get("annotations") or {}
        for key in ann:  # a misspelt key under our prefix would silently lose its override; other prefixes are not ours
            if str(key).startswith(f"{prefix}/") and key not in (status_ann, approved_ann):
                errs.append(f"{where}: annotation {key!r} is not a known {prefix} key (expected {status_ann} or {approved_ann})")
        status = ann.get(status_ann)
        if kind == "System":
            sfe = dict(spec.get("fehrist") or {})
            if set(sfe) - {"dependsOn"}:
                errs.append(f"{where}: unknown spec.fehrist keys {sorted(set(sfe) - {'dependsOn'})}")
            systems.append({"name": name, "owner": spec.get("owner"), "purpose": meta.get("description", ""),
                            "depends_on": [str(r).split(":", 1)[-1].removeprefix("default/") for r in sfe.get("dependsOn", [])],
                            **({"status": status} if status else {})})
            continue
        for req in ("type", "lifecycle", "system"):
            if not spec.get(req):
                errs.append(f"{where}: spec.{req} is required")
        if spec.get("lifecycle") not in FROM_LIFECYCLE:
            errs.append(f"{where}: lifecycle must be one of {sorted(FROM_LIFECYCLE)}")
        lifecycles[name] = FROM_LIFECYCLE.get(str(spec.get("lifecycle")), "")
        fe = dict(spec.get("fehrist") or {})
        extra = set(fe) - FEHRIST_KEYS
        if extra:
            errs.append(f"{where}: unknown spec.fehrist keys {sorted(extra)}")
        links = meta.get("links") or []
        svc: dict[str, Any] = {
            "name": name, "system": spec.get("system"), "owner": spec.get("owner"), "purpose": meta.get("description", ""),
            "depends_on": [str(r).split(":", 1)[-1].removeprefix("default/") for r in spec.get("dependsOn", [])],
            **{k: v for k, v in fe.items() if k in FEHRIST_KEYS},
        }
        if links:
            svc["url"] = links[0].get("url")
        if status:
            svc["status"] = status
        if ann.get(approved_ann):
            svc["public_approved"] = ann[approved_ann]
        services.append(svc)
    if errs:
        return None, errs
    raw = {**config, "systems": systems, "services": services}
    try:
        inv = Inventory.model_validate(raw)
    except ValidationError as e:
        return None, [f"schema: {err['loc']}: {err['msg']}" for err in e.errors()]
    for s in inv.services:
        want = inv.status_of(s)
        if lifecycles[s.name] != want:
            errs.append(f"{s.name}: spec.lifecycle is {LIFECYCLE[lifecycles[s.name]] if lifecycles[s.name] else '?'}, "
                        f"effective status {want} needs {LIFECYCLE[want]}")
    return inv, errs
