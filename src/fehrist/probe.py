"""Reality readers. The only module that touches the box; read-only commands only."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .model import Inventory, PostgresProbe


class ProbeError(Exception):
    """A reality source could not be read; check reports it rather than guessing."""


@dataclass(frozen=True)
class Container:
    name: str
    project: str | None
    running: bool
    volumes: frozenset[str] = frozenset()  # named volumes (and bind paths) it mounts
    ephemeral: bool = False  # a test fixture (label org.testcontainers) that its test run removes


@dataclass(frozen=True)
class Volume:
    name: str
    project: str | None


class Probe(Protocol):
    def containers(self, host: str) -> list[Container]: ...
    def volumes(self, host: str) -> list[Volume]: ...
    def vms(self) -> dict[str, str]: ...  # vmid -> name
    def pgdbs(self) -> set[str]: ...
    def compose_dirs(self) -> set[str]: ...
    def list_dir(self, path: str) -> list[str]: ...  # absolute child paths
    def exists(self, path: str) -> bool: ...
    def identity(self, path: str) -> tuple[int, int] | None: ...  # (st_dev, st_ino), symlinks resolved


def _run(cmd: list[str]) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProbeError(f"{' '.join(cmd[:4])}: {e}") from e
    if r.returncode != 0:
        raise ProbeError(f"{' '.join(cmd[:4])}: exit {r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout


class RealProbe:
    def __init__(self, docker_contexts: dict[str, str | None], proxmox_ssh: str, postgres: PostgresProbe,
                 services_dir: Path) -> None:
        self.docker_contexts = docker_contexts  # host -> `docker --context` (None: the local daemon)
        self.proxmox_ssh = proxmox_ssh
        self.postgres = postgres
        self.services_dir = services_dir

    @classmethod
    def for_inventory(cls, inv: Inventory) -> RealProbe:
        return cls(inv.docker_contexts(), inv.probes.proxmox_ssh, inv.probes.postgres, Path(inv.services_dir).expanduser())

    def _docker(self, host: str, *args: str) -> str:
        if host not in self.docker_contexts:
            raise ProbeError(f"no docker access to {host}")
        ctx = self.docker_contexts[host]
        return _run(["docker", *(["--context", ctx] if ctx else []), *args])

    def containers(self, host: str) -> list[Container]:
        fmt = '{{.Names}}\t{{.Label "com.docker.compose.project"}}\t{{.State}}\t{{.Mounts}}\t{{.Label "org.testcontainers"}}'
        out = self._docker(host, "ps", "-a", "--format", fmt)
        rows = [line.split("\t") for line in out.splitlines() if line]
        return [Container(n, p or None, st == "running", frozenset(m.split(",")) if m else frozenset(), tc == "true")
                for n, p, st, m, tc in rows]

    def volumes(self, host: str) -> list[Volume]:
        out = self._docker(host, "volume", "ls", "--format", '{{.Name}}\t{{.Label "com.docker.compose.project"}}')
        return [Volume(n, p or None) for n, p in (line.split("\t") for line in out.splitlines() if line)]

    def vms(self) -> dict[str, str]:
        out = _run(["ssh", "-o", "BatchMode=yes", self.proxmox_ssh, "sudo", "qm", "list"])
        res = {}
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                res[parts[0]] = parts[1]
        return res

    def pgdbs(self) -> set[str]:
        sql = "select datname from pg_database where not datistemplate"
        cmd = f'psql -U "$POSTGRES_USER" -d postgres -Atc "{sql}"'
        out = self._docker(self.postgres.host, "exec", self.postgres.container, "sh", "-c", cmd)
        return {line for line in out.splitlines() if line}

    def compose_dirs(self) -> set[str]:
        if not self.services_dir.is_dir():  # glob on a missing dir yields nothing, which would read as "no uncatalogued dirs"
            raise ProbeError(f"services_dir {self.services_dir} is not a directory")
        return {p.parent.name for p in self.services_dir.glob("*/docker-compose.yml")}

    def list_dir(self, path: str) -> list[str]:
        try:
            return sorted(os.path.join(path, n) for n in os.listdir(path))
        except OSError as e:
            raise ProbeError(f"list {path}: {e}") from e

    def exists(self, path: str) -> bool:
        return os.path.lexists(path)

    def identity(self, path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_dev, st.st_ino)
