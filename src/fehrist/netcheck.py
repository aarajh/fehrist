"""Compare dns.v1 with the resolver's live host overrides, and tunnel.v1 with the ingress rules of the live Cloudflare tunnel.

Read-only: parses the resolver's terraform state file and `terraform show -json` of the terraform root in `tunnel_state_dir`.
"""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from .check import Finding
from .contract import dns_doc, tunnel_doc
from .model import Dns, Inventory


def unbound_overrides(state: Path) -> set[str]:
    """FQDNs of enabled Unbound host overrides in the state file."""
    doc = json.loads(state.read_text())
    out = set()
    for r in doc.get("resources", []):
        if r.get("type") != "opnsense_unbound_host_override":
            continue
        for inst in r.get("instances", []):
            a = inst.get("attributes") or {}
            if a.get("enabled", True) and a.get("hostname"):
                out.add(f"{a['hostname']}.{a['domain']}")
    return out


class LiveRule(NamedTuple):
    """One ingress rule of the live tunnel. `hostname` is None for the catch-all."""

    hostname: str | None
    service: str


def tunnel_rules(show_json: str) -> list[LiveRule]:
    """Every ingress rule of every tunnel config in `terraform show -json` of the `tunnel_state_dir` root. Reads hostnames
    and services only: the same state holds tunnel secrets and tokens, which this never touches."""
    def resources(mod: dict[str, Any]) -> Iterator[dict[str, Any]]:
        yield from mod.get("resources", [])
        for child in mod.get("child_modules", []):
            yield from resources(child)

    doc = json.loads(show_json)
    root = (doc.get("values") or {}).get("root_module")
    if root is None:
        raise ValueError("terraform show -json has no values (empty or unreadable state)")
    configs = [r for r in resources(root) if r.get("type") == "cloudflare_zero_trust_tunnel_cloudflared_config"]
    if not configs:
        raise ValueError("no tunnel config resource in state")
    rules: list[LiveRule] = []
    for r in configs:
        cfg = r["values"].get("config") or []
        for c in cfg if isinstance(cfg, list) else [cfg]:
            for rule in c.get("ingress_rule", []):
                rules.append(LiveRule(rule.get("hostname") or None, rule.get("service", "")))
    return rules


def terraform_show(chdir: Path) -> str:
    """Read-only: renders the state file; plans and applies nothing."""
    r = subprocess.run(["terraform", f"-chdir={chdir}", "show", "-json"], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise OSError(f"terraform show -json failed: {r.stderr.strip()[:200]}")
    return r.stdout


def compare_dns(doc: dict[str, Any], overrides: set[str], dns: Dns) -> list[Finding]:
    # Only names under the zone are host overrides; other names are served another way (a wildcard or DHCP
    # registration) and have no override to compare.
    want = {e["name"]: e["component"] for e in doc["entries"] if e["name"].endswith(dns.zone)}
    have = {o for o in overrides if o.endswith(dns.zone)}
    f = [Finding("dns-missing", name, f"catalog ({comp}) expects a {dns.resolver} override") for name, comp in sorted(want.items()) if name not in have]
    f += [Finding("dns-extra", name, f"{dns.resolver} has an override no non-retired catalog component expects") for name in sorted(have - want.keys())]
    return f


def compare_tunnel(doc: dict[str, Any], rules: list[LiveRule]) -> list[Finding]:
    """Diff tunnel.v1 against the live rules by hostname. Catch-all rules (no hostname) are not compared."""
    want = {r["hostname"]: r for r in doc["ingress"]}
    have = {r.hostname: r for r in rules if r.hostname}
    f = []
    for h, w in sorted(want.items()):
        if h not in have:
            f.append(Finding("tunnel-missing", h, f"catalog ({w['component']}) expects an ingress rule"))
        elif have[h].service != w["service"]:
            f.append(Finding("tunnel-service", h, f"tunnel targets {have[h].service}, catalog says {w['service']}"))
    f += [Finding("tunnel-extra", h, f"tunnel routes it to {r.service} but no non-retired public component claims it")
          for h, r in sorted(have.items()) if h not in want]
    return f


def run_net_check(inv: Inventory, dns_state: Path, tunnel_dir: Path, show: Callable[[Path], str] = terraform_show) -> list[Finding]:
    out: list[Finding] = []
    try:
        out += compare_dns(dns_doc(inv), unbound_overrides(dns_state), inv.dns)
    except (OSError, ValueError) as e:
        out.append(Finding("unreadable", str(dns_state), str(e)))
    try:
        out += compare_tunnel(tunnel_doc(inv), tunnel_rules(show(tunnel_dir)))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        # State we cannot read says nothing about the tunnel: report unknown, never "missing".
        out.append(Finding("tunnel-unknown", str(tunnel_dir), f"cannot read live tunnel config: {e}"))
    return out
