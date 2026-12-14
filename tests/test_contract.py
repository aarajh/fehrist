"""Pins the exact shape of every published output. Changing a shape means a new vN file."""
from __future__ import annotations

import json

import yaml

from fehrist.catalog import dump_catalog, to_entities
from fehrist.cli import main
from fehrist.consumers import find_consumers
from fehrist.contract import dns_doc, outputs, systems_doc, tunnel_v2_doc
from fehrist.model import Inventory

from conftest import config_of


def test_output_file_names_are_the_contract(inv):
    assert sorted(outputs(inv)) == ["backup-lists.v1.json", "dns.v1.json", "drift-targets.v1.json", "notes.v1.md", "services.v1.md", "systems.v1.json", "tunnel.v1.json", "tunnel.v2.json"]


def test_every_json_output_carries_schema_version(inv):
    for name, text in outputs(inv).items():
        if name.endswith(".json"):
            assert json.loads(text)["schema_version"] == int(name.split(".v")[1].split(".")[0]), name


def test_dns_v1_exact_shape(inv):
    assert dns_doc(inv) == {"schema_version": 1, "entries": [
        {"name": "web.example.internal", "component": "web", "target_host": "node1", "exposure": "tailnet"}]}


def test_tunnel_v2_exact_shape_lists_every_tunnel_even_one_without_rules(raw):
    raw["tunnels"] = {"main": {"ingress_service": "http://proxy:80"}, "spare": {"ingress_service": "http://spare:80"}}
    raw["services"][0].update(exposure="public", public_hostnames=["hook.example.com"], public_approved="alice 2026-11-12",
                              public_path="^/hook$")
    assert tunnel_v2_doc(Inventory.model_validate(raw)) == {"schema_version": 2, "tunnels": ["main", "spare"], "ingress": [
        {"hostname": "hook.example.com", "component": "web", "tunnel": "main", "service": "http://proxy:80", "path": "^(?:^/hook$)$"}]}


def test_dns_skips_ip_literals_retired_and_url_less(raw):
    raw["services"][1]["url"] = "http://127.0.0.1:5432"
    raw["services"][4]["url"] = "https://old.example.internal"  # retired
    assert [e["name"] for e in dns_doc(Inventory.model_validate(raw))["entries"]] == ["web.example.internal"]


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


# ---- drift-targets.v1

def _drift_inv(raw):
    web = raw["services"][0]
    web["drift"] = {"containers": [
        {"name": "web-b", "container": "web-b", "repo_root": "~/p", "source_paths": ["b"], "order": 2},
        {"name": "web-a", "container": "web-a", "repo_root": "~/p", "source_paths": ["a", "Dockerfile"],
         "schema": "s", "alembic_dir": "~/p/alembic/versions", "database": "d", "order": 1}]}
    raw["services"].append({"name": "u1", "system": "app", "host": "node1", "kind": "systemd", "source": "u1.service",
                            "exposure": "none", "owner": "me", "purpose": "unit",
                            "drift": {"persistent": True, "order": 2}})
    raw["services"].append({"name": "u2", "system": "app", "host": "node1", "kind": "systemd", "source": "u2.service",
                            "exposure": "none", "owner": "me", "purpose": "unit", "status": "dormant",
                            "drift": {"persistent": True, "expected_disabled": "paused", "order": 1}})
    return Inventory.model_validate(raw)


def test_drift_targets_v1_exact_shape(raw):
    from fehrist.contract import drift_doc
    assert drift_doc(_drift_inv(raw)) == {
        "schema_version": 1,
        "container_services": [
            {"name": "web-a", "container": "web-a", "repo_root": "~/p", "source_paths": ["a", "Dockerfile"],
             "schema": "s", "alembic_dir": "~/p/alembic/versions", "database": "d"},
            {"name": "web-b", "container": "web-b", "repo_root": "~/p", "source_paths": ["b"],
             "schema": None, "alembic_dir": None, "database": None}],
        "persistent_systemd": ["u2.service", "u1.service"],
        "expected_disabled": {"u2.service": "paused"}}


def test_components_without_drift_block_are_not_watched(inv):
    from fehrist.contract import drift_doc
    assert drift_doc(inv) == {"schema_version": 1, "container_services": [], "persistent_systemd": [], "expected_disabled": {}}


def test_drift_block_kind_rules(raw):
    from fehrist.validate import problems
    raw["services"][0]["drift"] = {"persistent": True}  # compose component
    assert any("only apply to systemd" in p for p in problems(Inventory.model_validate(raw)))
    raw["services"][0]["drift"] = None
    raw["services"][2]["drift"] = {"containers": [{"name": "x", "container": "x", "repo_root": "~", "source_paths": []}]}
    assert any("only applies to compose" in p for p in problems(Inventory.model_validate(raw)))


def test_drift_block_survives_the_entity_roundtrip(raw):
    from fehrist.catalog import from_entities
    i = _drift_inv(raw)
    back, errs = from_entities(to_entities(i), config_of(raw))
    assert errs == [] and back.model_dump() == i.model_dump()


# ---- readme block

def test_update_block_replaces_only_between_markers():
    from fehrist.readme import BEGIN, END, MarkerError, update_block
    import pytest
    text = f"intro\n{BEGIN}\nOLD\n{END}\noutro\n"
    new = update_block(text, "| t |\n")
    assert new.startswith("intro\n") and new.endswith(f"{END}\noutro\n") and "OLD" not in new and "| t |" in new
    assert update_block(new, "| t |\n") == new  # idempotent
    with pytest.raises(MarkerError):
        update_block("no markers", "x")
    with pytest.raises(MarkerError):
        update_block(f"{BEGIN}\n{BEGIN}\n{END}", "x")


def test_render_readme_check_fires_when_stale(inv, raw, tmp_path):
    from fehrist.readme import BEGIN, END
    args = _write(tmp_path, inv, raw)
    rd = tmp_path / "README.md"
    rd.write_text(f"keep me\n{BEGIN}\nstale\n{END}\n")
    assert main([*args, "render", "readme", "--readme", str(rd), "--check"]) == 1
    assert main([*args, "render", "readme", "--readme", str(rd)]) == 0
    assert main([*args, "render", "readme", "--readme", str(rd), "--check"]) == 0
    assert "keep me" in rd.read_text() and "| web |" in rd.read_text()
    rd.write_text("no markers")
    assert main([*args, "render", "readme", "--readme", str(rd)]) == 2


# ---- notes

def test_notes_v1_md_groups_by_system_and_skips_noteless(raw):
    from fehrist.render import notes_md
    raw["services"][0]["notes"] = "Deploy with bin/up.sh."
    raw["services"][3]["notes"] = "Never rsync this."
    text = notes_md(Inventory.model_validate(raw))
    assert text == ("### Notes\n\n#### app\n\n- **web**: Deploy with bin/up.sh.\n\n"
                    "#### infra\n\n- **store**: Never rsync this.\n")


def test_notes_roundtrip_and_readme_block_carries_them(inv, raw, tmp_path):
    from fehrist.catalog import from_entities
    from fehrist.readme import BEGIN, END
    raw["services"][0]["notes"] = "Careful."
    i = Inventory.model_validate(raw)
    back, errs = from_entities(to_entities(i), config_of(raw))
    assert errs == [] and back.services[0].notes == "Careful."
    args = _write(tmp_path, i, raw)
    rd = tmp_path / "README.md"
    rd.write_text(f"{BEGIN}\n{END}\n")
    assert main([*args, "render", "readme", "--readme", str(rd)]) == 0
    assert "- **web**: Careful." in rd.read_text()


# ---- DRY drift blocks

def _dry(raw):
    raw["services"][0]["drift"] = {
        "repo_root": "~/p", "source_paths": ["app", "Dockerfile"], "schema": "s", "alembic_dir": "~/p/alembic", "database": "d",
        "containers": [
            {"name": "api", "order": 1},
            {"name": "mcp", "container": "web-mcp", "order": 2},
            {"name": "fe", "order": 3, "source_paths": ["frontend"], "schema": None, "alembic_dir": None, "database": None}]}
    return Inventory.model_validate(raw)


def test_containers_inherit_shared_fields_and_override_only_what_differs(raw):
    from fehrist.contract import drift_doc
    cs = {c["name"]: c for c in drift_doc(_dry(raw))["container_services"]}
    assert cs["api"] == {"name": "api", "container": "api", "repo_root": "~/p", "source_paths": ["app", "Dockerfile"],
                         "schema": "s", "alembic_dir": "~/p/alembic", "database": "d"}
    assert cs["mcp"]["container"] == "web-mcp" and cs["mcp"]["schema"] == "s"
    # explicit null beats the inherited value; an unset field does not
    assert cs["fe"]["source_paths"] == ["frontend"] and cs["fe"]["schema"] is None
    assert cs["fe"]["alembic_dir"] is None and cs["fe"]["database"] is None and cs["fe"]["repo_root"] == "~/p"


def test_dry_and_expanded_forms_render_identically(raw):
    from fehrist.contract import drift_doc
    dry = drift_doc(_dry(raw))
    raw["services"][0]["drift"] = {"containers": [
        {"name": c["name"], "container": c["container"], "repo_root": c["repo_root"], "source_paths": c["source_paths"],
         "schema": c["schema"], "alembic_dir": c["alembic_dir"], "database": c["database"], "order": i}
        for i, c in enumerate(dry["container_services"], 1)]}
    assert drift_doc(Inventory.model_validate(raw)) == dry


def test_drift_without_repo_root_or_source_paths_is_invalid(raw):
    from fehrist.validate import problems
    raw["services"][0]["drift"] = {"containers": [{"name": "x"}]}
    assert any("needs repo_root and source_paths" in p for p in problems(Inventory.model_validate(raw)))


def test_explicit_null_survives_the_entity_roundtrip(raw):
    from fehrist.catalog import from_entities
    i = _dry(raw)
    docs = to_entities(i)
    web = next(d for d in docs if d["metadata"]["name"] == "web")
    fe = next(c for c in web["spec"]["fehrist"]["drift"]["containers"] if c["name"] == "fe")
    assert fe["schema"] is None and "repo_root" not in fe  # null kept, inherited field not repeated
    back, errs = from_entities(docs, config_of(raw))
    assert errs == [] and back.model_dump() == i.model_dump()


# ---- optional offsite key in backup-lists.v1

OFFSITE = {"remote": "r-crypt", "backend": "s3 via rclone crypt", "root_folder_id": "F", "scope": "write-only", "schedule": "nightly",
           "unit": "x.timer", "script": "~/x.sh", "keep_deleted_days": 60, "keys": "item"}


def test_backup_lists_has_no_offsite_key_unless_configured(inv):
    assert "offsite" not in json.loads(outputs(inv)["backup-lists.v1.json"])


def test_t1_offsite_is_exposed_as_an_optional_key_without_changing_existing_ones(raw):
    before = json.loads(outputs(Inventory.model_validate(raw))["backup-lists.v1.json"])
    raw["tiers"]["T1"]["offsite"] = OFFSITE
    after = json.loads(outputs(Inventory.model_validate(raw))["backup-lists.v1.json"])
    assert {k: v for k, v in after.items() if k != "offsite"} == before  # existing keys byte-for-byte
    assert after["offsite"] == {"T1": {**OFFSITE, "base": None, "items": [], "sources": [
        {"host": "node1", "kind": "path", "ref": "/mnt/a/keep", "excludes": []}]}}


def test_offsite_sources_skip_aliases_and_via_dumps(raw):
    raw["tiers"]["T1"]["offsite"] = OFFSITE
    raw["services"][3]["data"] += [
        {"name": "also", "kind": "path", "ref": "/mnt/a/also", "alias_of": "store/keep"},
        {"name": "pg", "kind": "volume", "ref": "pgraw", "tier": "T1", "backup": "via-dumps"}]
    refs = [s["ref"] for s in json.loads(outputs(Inventory.model_validate(raw))["backup-lists.v1.json"])["offsite"]["T1"]["sources"]]
    assert refs == ["/mnt/a/keep"]


def test_per_item_offsite_destinations_become_items(raw):
    raw["tiers"]["T1"]["offsite"] = {**OFFSITE, "base": "backup"}
    raw["services"][3]["data"][0]["offsite"] = {"dest": "tier1/keep"}
    raw["services"][0]["data"][0]["offsite"] = {"dest": "tier2/web", "source": "/stage/web", "producer": "~/stage.sh web"}
    items = json.loads(outputs(Inventory.model_validate(raw))["backup-lists.v1.json"])["offsite"]["T1"]["items"]
    assert items == [
        {"source": "/mnt/a/keep", "dest": "tier1/keep", "service": "store", "name": "keep", "producer": None},
        {"source": "/stage/web", "dest": "tier2/web", "service": "web", "name": "main", "producer": "~/stage.sh web"}]


def test_offsite_dest_rules(raw):
    from fehrist.validate import problems
    raw["services"][3]["data"][0]["offsite"] = {"dest": "/abs"}
    raw["services"][3]["data"][1]["offsite"] = {"dest": "a/../b"}
    ps = problems(Inventory.model_validate(raw))
    assert sum("must be a relative path" in p for p in ps) == 2
    raw["services"][3]["data"][0]["offsite"] = {"dest": "same"}
    raw["services"][3]["data"][1]["offsite"] = {"dest": "same"}
    assert any("used by more than one item" in p for p in problems(Inventory.model_validate(raw)))
    raw["services"][3]["data"][1]["offsite"] = {"dest": "ok"}
    raw["services"][0]["data"][0]["offsite"] = {"dest": "vol"}  # volume item without a source
    assert any("needs an explicit source" in p for p in problems(Inventory.model_validate(raw)))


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


def test_find_consumers_skips_excluded_trees_but_not_their_siblings(tmp_path):
    own = tmp_path / "inventory"
    own.mkdir()
    engine = tmp_path / "projects" / "fehrist-engine"
    (engine / "src").mkdir(parents=True)
    (engine / "src" / "load.py").write_text("open('catalog-info.yaml')")
    other = tmp_path / "projects" / "app"
    other.mkdir()
    (other / "read.sh").write_text("cat fehrist.yaml\n")
    assert find_consumers([tmp_path / "projects"], own, [engine]) == [f"{other / 'read.sh'}:1"]
    assert find_consumers([engine], own, [engine]) == []
