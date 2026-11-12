"""Pins the exact shape of every published output. Changing a shape means a new vN file."""
from __future__ import annotations

import json

import yaml

from fehrist.catalog import dump_catalog
from fehrist.cli import main
from fehrist.consumers import find_consumers
from fehrist.contract import dns_doc, outputs, systems_doc
from fehrist.model import Inventory

from conftest import config_of


def test_output_file_names_are_the_contract(inv):
    assert sorted(outputs(inv)) == ["backup-lists.v1.json", "dns.v1.json", "services.v1.md", "systems.v1.json"]


def test_every_json_output_carries_schema_version(inv):
    for name, text in outputs(inv).items():
        if name.endswith(".json"):
            assert json.loads(text)["schema_version"] == int(name.split(".v")[1].split(".")[0]), name


def test_dns_v1_exact_shape(inv):
    assert dns_doc(inv) == {"schema_version": 1, "entries": [
        {"name": "web.example.internal", "component": "web", "target_host": "node1", "exposure": "tailnet"}]}


def test_dns_skips_ip_literals_retired_and_url_less(raw):
    raw["services"][1]["url"] = "http://127.0.0.1:5432"
    raw["services"][4]["url"] = "https://old.example.internal"  # retired
    assert [e["name"] for e in dns_doc(Inventory.model_validate(raw))["entries"]] == ["web.example.internal"]


def test_dns_keeps_dormant_and_drops_retired(raw):
    raw["services"][0]["status"] = "dormant"
    assert [e["name"] for e in dns_doc(Inventory.model_validate(raw))["entries"]] == ["web.example.internal"]
    raw["services"][0]["status"] = "retired"
    assert dns_doc(Inventory.model_validate(raw))["entries"] == []


def test_dns_v1_one_entry_per_name_first_claimant(raw):
    raw["services"][0]["url"] = "https://shared.example.internal"
    raw["services"][1]["url"] = "https://shared.example.internal:9001"
    doc = dns_doc(Inventory.model_validate(raw))
    assert doc["entries"] == [{"name": "shared.example.internal", "component": "db", "target_host": "node1", "exposure": "loopback"}]


def test_url_host_claimed_with_conflicting_target_is_invalid(raw):
    from fehrist.validate import problems
    raw["services"][0]["url"] = "https://shared.example.internal"
    raw["services"][1]["url"] = "https://shared.example.internal"
    raw["services"][1]["host"] = "vm-web"
    assert any("claimed with different target hosts" in p for p in problems(Inventory.model_validate(raw)))


def test_systems_v1_exact_shape(inv):
    doc = systems_doc(inv)
    assert doc["schema_version"] == 1
    assert [s["name"] for s in doc["systems"]] == ["app", "gone", "infra"]
    assert doc["systems"][0] == {
        "name": "app", "owner": "me", "purpose": "the app", "status": "live",
        "components": [{
            "name": "web", "role": None, "host": "node1", "kind": "compose", "status": "live",
            "exposure": "tailnet", "url": "https://web.example.internal", "owner": "me", "depends_on": ["db"],
            "data": [
                {"name": "main", "kind": "volume", "ref": "web_main", "tier": "T2", "alias_of": None, "host": "node1"},
                {"name": "cache", "kind": "volume", "ref": "web_cache", "tier": "T4", "alias_of": None, "host": "node1"},
            ]}]}
    assert doc["systems"][1]["components"][0]["status"] == "retired"


def test_backup_lists_v1_exact_shape(inv):
    doc = json.loads(outputs(inv)["backup-lists.v1.json"])
    assert list(doc) == ["schema_version", "retention", "anonymous_volumes_tier", "hosts"]
    assert doc["retention"]["T2"] == {"backup": True, "daily": 7, "weekly": 4, "monthly": 12, "db_dumps": "daily"}
    assert doc["hosts"]["node1"]["T2"] == {
        "include": [{"kind": "pgdb", "ref": "appdb", "service": "db", "name": "app", "excludes": []},
                    {"kind": "volume", "ref": "web_main", "service": "web", "name": "main", "excludes": []}],
        "exclude": [], "via_dumps": [], "no_backup": []}
    assert doc["hosts"]["node1"]["T5"]["no_backup"] == [{"kind": "path", "ref": "/mnt/a/junk", "service": "store"}]


def test_services_v1_md_header(inv):
    assert outputs(inv)["services.v1.md"].startswith("| Component | Host | Kind | Exposure | URL | Owner | Status | Tiers | Purpose |")


def test_outputs_are_deterministic(inv):
    assert outputs(inv) == outputs(inv)


# ---- fmt and the render gate: each must fire on a planted violation

def _write(tmp_path, inv, raw):
    (tmp_path / "catalog-info.yaml").write_text(dump_catalog(inv))
    (tmp_path / "fehrist.yaml").write_text(yaml.safe_dump(config_of(raw)))
    return ["-i", str(tmp_path / "catalog-info.yaml")]


def test_fmt_check_passes_on_canonical_file(inv, raw, tmp_path):
    assert main([*_write(tmp_path, inv, raw), "fmt", "--check"]) == 0


def test_fmt_repairs_a_hand_edited_lifecycle(inv, raw, tmp_path):
    args = _write(tmp_path, inv, raw)
    text = (tmp_path / "catalog-info.yaml").read_text().replace("lifecycle: deprecated", "lifecycle: production")
    (tmp_path / "catalog-info.yaml").write_text(text)
    assert main([*args, "fmt", "--check"]) == 1  # plant fires
    assert main([*args, "fmt"]) == 0
    assert "lifecycle: deprecated" in (tmp_path / "catalog-info.yaml").read_text()
    assert main([*args, "fmt", "--check"]) == 0


def test_retiring_a_system_is_one_edit_plus_fmt(inv, raw, tmp_path):
    args = _write(tmp_path, inv, raw)
    p = tmp_path / "catalog-info.yaml"
    docs = list(yaml.safe_load_all(p.read_text()))
    next(d for d in docs if d["metadata"]["name"] == "app")["metadata"]["annotations"] = {"fehrist.example.com/status": "retired"}
    p.write_text(yaml.safe_dump_all(docs, sort_keys=False))
    assert main([*args, "validate"]) == 2  # lifecycle now disagrees
    assert main([*args, "fmt"]) == 0
    assert main([*args, "validate"]) == 0
    web = next(d for d in yaml.safe_load_all(p.read_text()) if d["metadata"]["name"] == "web")
    assert web["spec"]["lifecycle"] == "deprecated"


def test_render_all_check_detects_stale_output(inv, raw, tmp_path):
    args = _write(tmp_path, inv, raw)
    assert main([*args, "render", "all", "--check"]) == 1  # nothing rendered yet
    assert main([*args, "render", "all"]) == 0
    assert main([*args, "render", "all", "--check"]) == 0
    (tmp_path / "rendered" / "dns.v1.json").write_text("{}")
    assert main([*args, "render", "all", "--check"]) == 1


# ---- consumers

def test_find_consumers_flags_outside_readers_only(tmp_path):
    own = tmp_path / "fehrist"
    own.mkdir()
    (own / "README.md").write_text("catalog-info.yaml is parsed here")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "bad.sh").write_text("#!/bin/sh\nyq . ../inventory/catalog-info.yaml\n")
    (tmp_path / "scripts" / "good.sh").write_text("jq . rendered/dns.v1.json\n")
    (tmp_path / "scripts" / "node_modules").mkdir()
    (tmp_path / "scripts" / "node_modules" / "x.js").write_text("fehrist.yaml")
    hits = find_consumers([tmp_path], own)
    assert hits == [f"{tmp_path / 'scripts' / 'bad.sh'}:2"]


def test_find_consumers_ignores_terraform_module_cache_repo_copies_and_markdown(tmp_path):
    own = tmp_path / "inventory"
    own.mkdir(parents=True)
    root = tmp_path / "ops"
    cache = root / "edge" / ".terraform" / "modules" / "fehrist"
    cache.mkdir(parents=True)
    (cache / "main.tf").write_text('file("catalog-info.yaml")')
    copy = root / "vendored-fehrist"
    copy.mkdir(parents=True)
    (copy / "catalog-info.yaml").write_text("x")
    (copy / "fehrist.yaml").write_text("x")
    (copy / "reader.py").write_text("open('catalog-info.yaml')")
    (root / "NOTES.md").write_text("see catalog-info.yaml for details")
    assert find_consumers([root], own) == []
    # non-vacuity: a real reader next to all of that is still found
    (root / "reader.sh").write_text("yq . catalog-info.yaml\n")
    assert find_consumers([root], own) == [f"{root / 'reader.sh'}:1"]
