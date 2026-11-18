from __future__ import annotations

import pytest

from fehrist.model import Inventory
from fehrist.probe import Container, ProbeError, Volume


def base_inventory() -> dict:
    return {
        "tiers": {
            "T1": {"desc": "irreplaceable", "daily": 30, "weekly": 12, "monthly": 36},
            "T2": {"desc": "app data", "daily": 7, "weekly": 4, "monthly": 12, "db_dumps": "daily"},
            "T3": {"desc": "settings", "daily": 7, "weekly": 4, "monthly": 3},
            "T4": {"desc": "rebuildable", "daily": 3, "weekly": 2},
            "T5": {"desc": "excluded", "backup": False},
        },
        "anonymous_volumes_tier": "T5",
        "annotation_prefix": "fehrist.example.com",
        "hosts": {
            "node1": {"docker_context": "local"}, "pve1": {"proxmox": True}, "pve2": {"proxmox": True}, "node2": {},
            "vm-web": {"docker_context": "ctx-a"}, "vm-tools": {"docker_context": "ctx-b"},
        },
        "probes": {"proxmox_ssh": "pve1", "postgres": {"host": "node1", "container": "pg-main"}},
        "dns": {"zone": ".lab.example.internal", "resolver": "resolver1", "state": "/srv/terraform/dns/terraform.tfstate"},
        "tunnels": {"main": {"ingress_service": "http://proxy:80"}},
        "default_tunnel": "main",
        "tunnel_state_dir": "/srv/terraform/tunnels",
        "scan_host": "node1",
        "services_dir": "/srv/compose",
        "consumer_roots": ["/srv/scripts"],
        "readme": "/srv/compose/README.md",
        "scan_roots": ["/mnt/a"],
        "systems": [
            {"name": "app", "owner": "me", "purpose": "the app"},
            {"name": "infra", "owner": "me", "purpose": "infra"},
            {"name": "gone", "owner": "me", "purpose": "retired system", "status": "retired"},
        ],
        "services": [
            {"name": "web", "system": "app", "host": "node1", "kind": "compose", "source": "services/web/docker-compose.yml",
             "exposure": "tailnet", "url": "https://web.example.internal", "owner": "me", "purpose": "web",
             "depends_on": ["db"],
             "data": [
                 {"name": "main", "kind": "volume", "ref": "web_main", "tier": "T2"},
                 {"name": "cache", "kind": "volume", "ref": "web_cache", "tier": "T4"},
             ]},
            {"name": "db", "system": "infra", "host": "node1", "kind": "compose", "source": "services/db/docker-compose.yml",
             "exposure": "loopback", "owner": "me", "purpose": "db",
             "data": [{"name": "app", "kind": "pgdb", "ref": "appdb", "tier": "T2"}]},
            {"name": "box", "system": "infra", "host": "pve1", "kind": "vm", "source": "qm:100", "exposure": "none",
             "owner": "me", "purpose": "vm",
             "data": [{"name": "disk", "kind": "vm-disk", "ref": "100", "tier": "T2", "excludes": ["/scratch"]}]},
            {"name": "store", "system": "infra", "host": "node1", "kind": "host", "source": "mount:/mnt/a", "exposure": "none",
             "owner": "me", "purpose": "files",
             "data": [{"name": "keep", "kind": "path", "ref": "/mnt/a/keep", "tier": "T1"},
                      {"name": "junk", "kind": "path", "ref": "/mnt/a/junk", "tier": "T5"}]},
            {"name": "old", "system": "gone", "host": "node1", "kind": "compose", "source": "services/old/docker-compose.yml",
             "exposure": "none", "owner": "me", "purpose": "gone"},
        ],
    }


def config_of(raw: dict) -> dict:
    """The fehrist.yaml half of an inventory dict: everything that is not an entity."""
    return {k: v for k, v in raw.items() if k not in ("systems", "services")}


@pytest.fixture
def raw() -> dict:
    return base_inventory()


@pytest.fixture
def inv(raw) -> Inventory:
    return Inventory.model_validate(raw)


class FakeProbe:
    """In-memory reality that matches base_inventory exactly; tests mutate it to plant drift."""

    def __init__(self) -> None:
        self.c = {
            "node1": [Container("web-1", "web", True), Container("db", "db", True)],
            "vm-web": [], "vm-tools": [],
        }
        self.v = {
            "node1": [Volume("web_main", "web"), Volume("web_cache", "web")],
            "vm-web": [], "vm-tools": [],
        }
        self._vms = {"100": "box"}
        self._pg = {"appdb"}
        self._dirs = {"web", "db"}
        self.fs = {"/mnt/a": ["/mnt/a/keep", "/mnt/a/junk"], "/mnt/a/keep": [], "/mnt/a/junk": []}
        self.broken: set[str] = set()
        self.ids: dict[str, tuple[int, int]] = {}

    def _chk(self, what: str) -> None:
        if what in self.broken:
            raise ProbeError(f"{what} unreadable")

    def containers(self, host):
        self._chk("containers")
        return self.c[host]

    def volumes(self, host):
        self._chk("volumes")
        return self.v[host]

    def vms(self):
        self._chk("vms")
        return self._vms

    def pgdbs(self):
        self._chk("pg")
        return self._pg

    def compose_dirs(self): return self._dirs
    def list_dir(self, path): return self.fs[path]
    def exists(self, path): return path in self.fs
    def identity(self, path): return self.ids.get(path)
