"""Compare dns.v1 with the resolver's live host overrides, and tunnel.v2 with the ingress rules of every live Cloudflare tunnel.

Read-only: parses the resolver's terraform state file and `terraform show -json` of the terraform root in `tunnel_state_dir`.
"""
from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from .check import Finding
from .contract import dns_doc, tunnel_v2_doc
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
    """One ingress rule of a live tunnel. `hostname` is None for the catch-all, `path` None when the whole host is routed."""

    tunnel: str  # the tunnel's Cloudflare name
    hostname: str | None
    service: str
    path: str | None


def tunnel_rules(show_json: str) -> list[LiveRule]:
    """Every ingress rule of every tunnel config in `terraform show -json` of the `tunnel_state_dir` root, tagged with the
    Cloudflare name of the tunnel it belongs to. Reads names, hostnames, services and paths only: the same state
    holds tunnel secrets and tokens, which this never touches."""
    def resources(mod: dict[str, Any]) -> Iterator[dict[str, Any]]:
        yield from mod.get("resources", [])
        for child in mod.get("child_modules", []):
            yield from resources(child)

    doc = json.loads(show_json)
    root = (doc.get("values") or {}).get("root_module")
    if root is None:
        raise ValueError("terraform show -json has no values (empty or unreadable state)")
    found = list(resources(root))
    names = {r["values"]["id"]: r["values"]["name"] for r in found if r.get("type") == "cloudflare_zero_trust_tunnel_cloudflared"}
    configs = [r for r in found if r.get("type") == "cloudflare_zero_trust_tunnel_cloudflared_config"]
    if not configs:
        raise ValueError("no tunnel config resource in state")
    rules: list[LiveRule] = []
    for r in configs:
        tunnel_id = r["values"].get("tunnel_id")
        if tunnel_id not in names:  # a rule we cannot attribute to a tunnel would be reported against the wrong one
            raise ValueError(f"tunnel config {r.get('address', r.get('name'))} refers to a tunnel that is not in state")
        cfg = r["values"].get("config") or []
        for c in cfg if isinstance(cfg, list) else [cfg]:
            for rule in c.get("ingress_rule", []):
                rules.append(LiveRule(names[tunnel_id], rule.get("hostname") or None, rule.get("service", ""), rule.get("path") or None))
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
    """Diff tunnel.v2 against live rules, both keyed by (fehrist tunnel name, hostname). The path counts: a live rule
    without the catalog's path exposes the whole host. Catch-all rules (no hostname) are not compared."""
    want = {(r["tunnel"], r["hostname"]): r for r in doc["ingress"]}
    have = {(r.tunnel, r.hostname): r for r in rules if r.hostname}
    live_tunnels: dict[str, list[str]] = {}
    for t, h in have:
        live_tunnels.setdefault(h, []).append(t)
    f = []
    misplaced = set()  # hostnames reported as on the wrong tunnel; their live rule is not also "extra"
    for (t, h), w in sorted(want.items()):
        if (t, h) not in have:
            elsewhere = live_tunnels.get(h)
            if elsewhere:
                misplaced.add(h)
                f.append(Finding("tunnel-wrong", h, f"live on tunnel {', '.join(sorted(elsewhere))}, catalog ({w['component']}) says {t}"))
            else:
                f.append(Finding("tunnel-missing", h, f"catalog ({w['component']}) expects an ingress rule on tunnel {t}"))
            continue
        live = have[(t, h)]
        if live.service != w["service"]:
            f.append(Finding("tunnel-service", h, f"tunnel {t} targets {live.service}, catalog says {w['service']}"))
        if live.path != w.get("path"):
            f.append(Finding("tunnel-path", h, f"tunnel {t} path is {live.path or 'none (whole host)'}, catalog says {w.get('path') or 'none (whole host)'}"))
    f += [Finding("tunnel-extra", h, f"tunnel {t} routes it to {r.service} but no non-retired public component claims it there")
          for (t, h), r in sorted(have.items()) if (t, h) not in want and h not in misplaced]
    return f


def run_net_check(inv: Inventory, dns_state: Path, tunnel_dir: Path, show: Callable[[Path], str] = terraform_show) -> list[Finding]:
    out: list[Finding] = []
    try:
        out += compare_dns(dns_doc(inv), unbound_overrides(dns_state), inv.dns)
    except (OSError, ValueError) as e:
        out.append(Finding("unreadable", str(dns_state), str(e)))
    try:
        # A tunnel's Cloudflare name can differ from its key in fehrist.yaml; a live tunnel fehrist does not define keeps its own name.
        keys = {t.cloudflare_name or key: key for key, t in inv.tunnels.items()}
        live = [r._replace(tunnel=keys.get(r.tunnel, r.tunnel)) for r in tunnel_rules(show(tunnel_dir))]
        out += compare_tunnel(tunnel_v2_doc(inv), live)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        # State we cannot read says nothing about the tunnel: report unknown, never "missing".
        out.append(Finding("tunnel-unknown", str(tunnel_dir), f"cannot read live tunnel config: {e}"))
    return out
