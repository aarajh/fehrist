"""Runs the terraform/ module against synthetic rendered/ files. Skipped when terraform is absent."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TF = shutil.which("terraform")
MODULE = Path(__file__).resolve().parents[1] / "terraform"
pytestmark = pytest.mark.skipif(TF is None, reason="terraform not installed")


def stage(tmp_path: Path, dns_version=1, tunnel_version=1, tunnel_v2_version=2) -> Path:
    shutil.copytree(MODULE, tmp_path / "terraform", ignore=shutil.ignore_patterns(".terraform*", "*.tfstate*"))
    (tmp_path / "rendered").mkdir()
    (tmp_path / "rendered" / "dns.v1.json").write_text(json.dumps({"schema_version": dns_version, "entries": [
        {"name": "a.example.internal", "component": "a", "target_host": "node1", "exposure": "tailnet"}]}))
    (tmp_path / "rendered" / "tunnel.v1.json").write_text(json.dumps({"schema_version": tunnel_version, "ingress": [
        {"hostname": "a.example.com", "component": "a", "service": "http://proxy:80"}]}))
    (tmp_path / "rendered" / "tunnel.v2.json").write_text(json.dumps({"schema_version": tunnel_v2_version, "tunnels": ["edge", "main", "spare"], "ingress": [
        {"hostname": "h.example.com", "component": "h", "tunnel": "edge", "service": "http://edge-proxy:80", "path": "^/hook$"},
        {"hostname": "a.example.com", "component": "a", "tunnel": "main", "service": "http://proxy:80"}]}))
    return tmp_path / "terraform" / "example"


def tf(ex: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([TF, f"-chdir={ex}", *args, "-no-color"], capture_output=True, text=True)


def test_module_outputs_typed_maps(tmp_path):
    ex = stage(tmp_path)
    assert tf(ex, "init", "-backend=false", "-input=false").returncode == 0
    assert tf(ex, "validate").returncode == 0
    assert tf(ex, "apply", "-auto-approve", "-input=false").returncode == 0
    out = json.loads(subprocess.run([TF, f"-chdir={ex}", "output", "-json"], capture_output=True, text=True).stdout)
    assert out["dns_entries"]["value"] == {"a.example.internal": {"component": "a", "target_host": "node1", "exposure": "tailnet"}}
    assert out["tunnel_ingress"]["value"] == {"a.example.com": "http://proxy:80"}
    assert out["tunnel_rules"]["value"] == {
        "edge": {"h.example.com": {"service": "http://edge-proxy:80", "path": "^/hook$"}},
        "main": {"a.example.com": {"service": "http://proxy:80", "path": None}},
        "spare": {}}  # a tunnel with no rules is still keyed, so a consumer's tunnel_rules["spare"] plans


@pytest.mark.parametrize("versions,expected,needle", [
    ((2, 1, 2), 1, "dns.v1.json"), ((1, 2, 2), 1, "tunnel.v1.json"), ((1, 1, 1), 2, "tunnel.v2.json")])
def test_wrong_schema_version_fails_the_precondition(tmp_path, versions, expected, needle):
    ex = stage(tmp_path, *versions)
    tf(ex, "init", "-backend=false", "-input=false")
    r = tf(ex, "plan", "-input=false")
    assert r.returncode != 0 and f"expected schema_version {expected}" in r.stdout + r.stderr and needle in r.stdout + r.stderr
