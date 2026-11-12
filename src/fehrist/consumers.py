"""Find direct reads of the fehrist files by anything outside the fehrist repo."""
from __future__ import annotations

import os
from pathlib import Path

NEEDLES = (b"catalog-info.yaml", b"fehrist.yaml")
PRUNE = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", ".terraform"}  # .terraform: module cache holds vendored copies
MAX_BYTES = 512 * 1024
# Readers are code and config; prose (.md) only mentions the files, and skipping source trees keeps the scan fast.
SUFFIXES = {"", ".sh", ".bash", ".py", ".yml", ".yaml", ".json", ".toml", ".service", ".timer", ".path",
            ".js", ".mjs", ".ts", ".cfg", ".ini", ".conf", ".env", ".txt", ".tf", ".hcl", ".j2"}


def find_consumers(roots: list[Path], own_repo: Path) -> list[str]:
    own = own_repo.resolve()
    hits: list[str] = []
    for root in roots:
        for dirpath, dirs, files in os.walk(root):
            here = Path(dirpath).resolve()
            if here != own and {"catalog-info.yaml", "fehrist.yaml"} <= set(files):
                dirs[:] = []  # a copy of the fehrist repo itself, not a consumer
                continue
            dirs[:] = [d for d in dirs if d not in PRUNE and (here / d).resolve() != own]
            for name in files:
                p = Path(dirpath, name)
                if p.suffix not in SUFFIXES:
                    continue
                try:
                    if p.is_symlink() or p.stat().st_size > MAX_BYTES:
                        continue
                    data = p.read_bytes()
                except OSError:
                    continue
                if b"\0" in data[:4096] or not any(n in data for n in NEEDLES):
                    continue
                for no, line in enumerate(data.split(b"\n"), 1):
                    if any(n in line for n in NEEDLES):
                        hits.append(f"{p}:{no}")
                        break
    return sorted(hits)
