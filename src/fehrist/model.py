"""Inventory schema. Facts only: no image tags, ports, env or sizes."""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator


def _absolute_or_home(v: str) -> str:
    if not v.startswith(("/", "~/")):  # `~user` would expand to somebody else's home
        raise ValueError(f"{v!r} must be an absolute path or start with ~/")
    return v


def _dot_suffix(v: str) -> str:
    if not v.startswith("."):  # a zone without the dot would also match names that merely end in its letters
        raise ValueError(f"{v!r} must start with '.'")
    return v


NAME = re.compile(r"^[A-Za-z0-9]([-_.A-Za-z0-9]{0,61}[A-Za-z0-9])?$")
NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # a config value that is present but blank is a mistake, not a default
# Hosts, docker contexts and container names reach `ssh` and `docker` as arguments, so a leading `-` would read as an option.
Name = Annotated[str, StringConstraints(pattern=NAME.pattern)]
AbsPath = Annotated[NonEmpty, AfterValidator(_absolute_or_home)]  # a leading ~/ is the home directory
LOCAL_DOCKER = "local"  # a host's docker_context when docker reaches its daemon by default (no `--context`)
Kind = Literal["compose", "systemd", "vm", "lxc", "host"]
Exposure = Literal["public", "tailnet", "lan", "loopback", "none"]
Status = Literal["live", "dormant", "retired"]  # dormant: containers may exist stopped
STATUS_RANK = {"retired": 0, "dormant": 1, "live": 2}
Role = Literal["app", "api", "frontend", "worker", "db", "cache", "proxy", "vm", "host", "storage", "monitor", "tool", "ci", "backup-copy", "key-server", "other"]
DataKind = Literal["volume", "path", "pgdb", "vm-disk", "dataset"]
TierName = Literal["T1", "T2", "T3", "T4", "T5"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Offsite(Strict):
    """An offsite copy of a tier's data. Credentials are named, never stored."""

    remote: str  # rclone remote the copy is written to, e.g. an encrypting remote
    backend: str
    base: str | None = None  # path under the remote that holds all destinations
    root_folder_id: str | None = None  # folder ID the base remote is pinned to, when the backend addresses folders by ID
    scope: str
    schedule: str
    unit: str
    script: str
    keep_deleted_days: int
    keys: str  # where the keys live, e.g. a password-manager item name


class Tier(Strict):
    desc: str
    backup: bool = True
    daily: int = 0
    weekly: int = 0
    monthly: int = 0
    db_dumps: Literal["daily"] | None = None
    offsite: Offsite | None = None


class ItemOffsite(Strict):
    """Where an item lands in the offsite copy, and how its bytes get to a readable place."""

    dest: str  # path under the offsite base, e.g. tier2/wiki
    source: str | None = None  # readable path to copy from; defaults to the item's ref (path items only)
    producer: str | None = None  # script that writes `source` when it is not the item's own data


class DataItem(Strict):
    name: str
    kind: DataKind
    ref: str
    tier: TierName | None = None  # omitted only when alias_of is set
    backup: Literal["via-dumps", "escrow"] | None = None  # excluded from file-level backup on purpose (covered by DB dumps, or held in offline escrow)
    alias_of: str | None = None  # "service/item": same data reached by another path; no tier of its own
    offsite: ItemOffsite | None = None
    excludes: list[str] = Field(default_factory=list)
    host: Name | None = None  # defaults to the service's host; Inventory._hosts_are_defined checks it against Inventory.hosts
    note: str | None = None

    @model_validator(mode="after")
    def _tier_xor_alias(self) -> "DataItem":
        if (self.tier is None) == (self.alias_of is None):
            raise ValueError(f"{self.name}: set exactly one of tier or alias_of")
        if self.alias_of and self.kind != "path":
            raise ValueError(f"{self.name}: alias_of is only for path items")
        return self


DRIFT_SHARED = ("repo_root", "source_paths", "schema_name", "alembic_dir", "database")


class DriftContainer(Strict):
    """One container a deploy drift check judges. Unset build fields inherit from the component's Drift;
    an explicit null overrides the inherited value with None."""

    name: str
    container: str | None = None  # defaults to name
    repo_root: str | None = None  # "~" expands to the consumer's home
    source_paths: list[str] | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    alembic_dir: str | None = None
    database: str | None = None
    order: int = 0

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Drift(Strict):
    containers: list[DriftContainer] = Field(default_factory=list)
    # Defaults shared by all containers of this component (each container may override).
    repo_root: str | None = None
    source_paths: list[str] | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    alembic_dir: str | None = None
    database: str | None = None
    persistent: bool = False  # long-running systemd --user unit to watch (the unit is the component's source)
    expected_disabled: str | None = None  # reason a disabled unit is the healthy reading
    order: int = 0

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    def resolved(self, c: DriftContainer) -> dict[str, Any]:
        """The container's effective fields: its own if set (even to null), else the shared default."""
        out = {k: (getattr(c, k) if k in c.model_fields_set else getattr(self, k)) for k in DRIFT_SHARED}
        out["name"], out["container"] = c.name, c.container or c.name
        return out


class System(Strict):
    """A product or capability; groups components. Status flows down to components."""

    name: str
    owner: str
    purpose: str
    status: Status = "live"
    depends_on: list[str] = Field(default_factory=list)  # other systems; expands to their components


class Tunnel(Strict):
    """A Cloudflare tunnel. Its connector forwards every ingress rule to one service URL."""

    ingress_service: str
    cloudflare_name: str | None = None  # the tunnel's `name` in Cloudflare when it differs from its key here


class Service(Strict):
    """A component of a system (one service entry)."""

    name: str
    system: str
    role: Role | None = None
    aliases: list[str] = Field(default_factory=list)  # other names it appears under live
    host: Name  # Inventory._hosts_are_defined checks it against Inventory.hosts
    kind: Kind
    source: str
    exposure: Exposure
    url: str | None = None
    owner: str
    purpose: str
    status: Status | None = None  # None: inherit the system's status
    on_demand: bool = False  # live but not expected to be running
    depends_on: list[str] = Field(default_factory=list)
    drift: Drift | None = None
    public_hostnames: list[str] = Field(default_factory=list)  # exposure public only; served by a tunnel unless ingress is direct
    # direct: the host answers on its own public address (an A record), so no tunnel rule may route its hostnames
    ingress: Literal["tunnel", "direct"] = "tunnel"
    public_approved: str | None = None  # "<who> <date>": required for exposure public (annotation public-approved)
    tunnel: str | None = None  # which `Inventory.tunnels` entry serves public_hostnames; None means `Inventory.default_tunnel`
    public_path: str | None = None  # anchored regex: the connector exposes only matching paths of public_hostnames
    notes: str | None = None  # operational knowledge that is not a fact owned elsewhere
    data: list[DataItem] = Field(default_factory=list)


class HostConfig(Strict):
    docker_context: Name | None = None  # `docker --context` that reaches its daemon, or LOCAL_DOCKER; unset: not a Docker host
    proxmox: bool = False  # a Proxmox node: vm and lxc components live on it


class PostgresProbe(Strict):
    host: Name  # a host with a docker_context
    container: Name  # the container whose databases `check` lists


class Probes(Strict):
    proxmox_ssh: Name  # a proxmox host reachable over ssh, where `check` runs `sudo qm list`
    postgres: PostgresProbe


class Dns(Strict):
    zone: Annotated[NonEmpty, AfterValidator(_dot_suffix)]  # suffix of the names `check` compares against the resolver's host overrides
    resolver: NonEmpty  # the resolver's name in findings
    state: AbsPath  # terraform state file that lists its host overrides


class Inventory(Strict):
    tiers: dict[TierName, Tier]
    anonymous_volumes_tier: TierName
    annotation_prefix: NonEmpty  # annotation namespace for fehrist's keys: `<prefix>/status`, `<prefix>/public-approved`
    hosts: dict[Name, HostConfig] = Field(min_length=1)  # insertion order is the order hosts render in
    probes: Probes
    dns: Dns
    tunnels: dict[str, Tunnel]
    default_tunnel: NonEmpty  # the tunnel of a public component that names none; tunnel.v1 lists only this one
    tunnel_state_dir: AbsPath  # terraform root whose state holds the live tunnel config
    # The host `check` runs on: its filesystem and compose dirs are the ones it scans. Independent of docker_context,
    # which only says how to reach a daemon.
    scan_host: Name
    services_dir: AbsPath  # holds one `<name>/docker-compose.yml` per compose component; its last segment prefixes component `source` paths
    consumer_roots: list[AbsPath] = Field(min_length=1)  # trees `check --consumers` searches for direct reads of the fehrist files
    consumer_excludes: list[AbsPath] = Field(default_factory=list)  # trees inside consumer_roots that may read them, e.g. an engine checkout
    readme: AbsPath  # file whose marked block `render readme` refreshes
    scan_roots: list[str] = Field(default_factory=list)
    # Anchored regexes for build-cache volume names. Like anonymous volumes they are never backed up, and `check` does
    # not report them: CI clones create them under names no catalog could list ahead of time.
    cache_volumes: list[str] = Field(default_factory=list)
    systems: list[System]
    services: list[Service]

    @model_validator(mode="after")
    def _hosts_are_defined(self) -> "Inventory":
        """The one owner of "every host named anywhere is a defined host, and the probe hosts can do their job"; backup_lists and check assume it."""
        refs = [("scan_host", self.scan_host), ("probes.proxmox_ssh", self.probes.proxmox_ssh),
                ("probes.postgres.host", self.probes.postgres.host)]
        for s in self.services:
            refs += [(s.name, s.host), *((f"{s.name}/{i.name}", i.host) for i in s.data if i.host is not None)]
        bad = [f"{who}: host {h!r} is not defined in hosts (have {list(self.hosts)})" for who, h in refs if h not in self.hosts]
        ssh, pg = self.hosts.get(self.probes.proxmox_ssh), self.hosts.get(self.probes.postgres.host)
        if ssh and not ssh.proxmox:
            bad.append(f"probes.proxmox_ssh: {self.probes.proxmox_ssh!r} is not a host with proxmox: true")
        if pg and not pg.docker_context:
            bad.append(f"probes.postgres.host: {self.probes.postgres.host!r} is not a host with a docker_context")
        if bad:
            raise ValueError("; ".join(bad))
        return self

    def effective_depends_on(self, svc: Service) -> list[str]:
        """Own dependencies plus every component of the systems its system depends on."""
        sysm = next((s for s in self.systems if s.name == svc.system), None)
        out = list(svc.depends_on)
        for dep in sysm.depends_on if sysm else []:
            out += [c.name for c in self.services if c.system == dep and c.name != svc.name]
        return list(dict.fromkeys(out))

    def tunnel_of(self, svc: Service) -> str:
        return self.default_tunnel if svc.tunnel is None else svc.tunnel

    def docker_contexts(self) -> dict[str, str | None]:
        """Docker hosts mapped to their `--context` (None for the local daemon), in config order."""
        return {h: None if c.docker_context == LOCAL_DOCKER else c.docker_context
                for h, c in self.hosts.items() if c.docker_context}

    def status_of(self, svc: Service) -> Status:
        if svc.status:
            return svc.status
        sysm = next((s for s in self.systems if s.name == svc.system), None)
        return sysm.status if sysm else "live"


def item_host(svc: Service, item: DataItem) -> str:
    return item.host or svc.host


def highest_tier(tiers: Sequence[str]) -> str:
    """T1 is the highest tier. Unlisted data in a service inherits this."""
    return min(tiers)


def inherited_tier(svc: Service) -> str | None:
    tiers = [d.tier for d in svc.data if d.tier]
    return highest_tier(tiers) if tiers else None
