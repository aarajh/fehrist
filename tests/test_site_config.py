"""Guards on the site facts in fehrist.yaml and where they flow: required, non-blank and well-formed values, host
references that must resolve, the annotation prefix, and the probe targets taken from the inventory."""
from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from fehrist import cli
from fehrist import probe as probe_module
from fehrist.catalog import dump_catalog, from_entities, to_entities
from fehrist.check import run_check
from fehrist.model import Inventory, PostgresProbe
from fehrist.probe import ProbeError, RealProbe
from fehrist.readme import BEGIN, END
from fehrist.validate import load, problems

from conftest import FakeProbe, config_of

REQUIRED = ["annotation_prefix", "hosts", "probes", "dns", "tunnels", "default_tunnel", "tunnel_state_dir",
            "scan_host", "services_dir", "consumer_roots", "readme"]


def test_unknown_host_on_a_service_is_refused_on_load(raw):
    raw["services"][0]["host"] = "mars"
    with pytest.raises(ValidationError, match="web: host 'mars' is not defined in hosts"):
        Inventory.model_validate(raw)


def test_unknown_host_on_a_data_item_is_refused_on_load(raw):
    raw["services"][0]["data"][0]["host"] = "mars"
    with pytest.raises(ValidationError, match="web/main: host 'mars' is not defined in hosts"):
        Inventory.model_validate(raw)


def test_scan_host_must_be_a_defined_host(raw):
    raw["scan_host"] = "mars"
    with pytest.raises(ValidationError, match="scan_host: host 'mars' is not defined in hosts"):
        Inventory.model_validate(raw)


@pytest.mark.parametrize("key", REQUIRED)
def test_a_missing_config_key_is_refused_on_load(inv, raw, key):
    config = config_of(raw)
    del config[key]
    loaded, errs = from_entities(to_entities(inv), config)
    assert loaded is None and any(key in e for e in errs)


@pytest.mark.parametrize("path,value", [
    (("annotation_prefix",), ""),
    (("hosts",), {}),
    (("hosts", "node1", "docker_context"), ""),
    (("probes", "proxmox_ssh"), ""),
    (("probes", "postgres", "container"), ""),
    (("dns", "zone"), ""),
    (("dns", "resolver"), ""),
    (("dns", "state"), ""),
    (("default_tunnel",), ""),
    (("tunnel_state_dir",), ""),
    (("scan_host",), ""),
    (("services_dir",), ""),
    (("readme",), ""),
    (("consumer_roots",), []),
    (("consumer_roots",), [""]),
    (("annotation_prefix",), "  "),
    (("hosts", "node1", "docker_context"), " "),
    (("probes", "postgres", "container"), "\t"),
    (("dns", "resolver"), " "),
    (("default_tunnel",), "  "),
    (("scan_host",), " "),
    (("dns", "zone"), "lab.example.internal"),
    (("dns", "state"), "terraform.tfstate"),
    (("tunnel_state_dir",), "infra/tunnels"),
    (("services_dir",), "services"),
    (("readme",), "~other/README.md"),
    (("consumer_roots",), ["scripts"]),
])
def test_a_blank_or_malformed_config_value_is_refused_on_load(inv, raw, path, value):
    config = config_of(raw)
    parent = config
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    loaded, errs = from_entities(to_entities(inv), config)
    assert loaded is None and any(path[-1] in e for e in errs)


@pytest.mark.parametrize("path", [("hosts", "node1", "docker_context"), ("probes", "postgres", "container"),
                                  ("probes", "proxmox_ssh"), ("probes", "postgres", "host"), ("scan_host",)])
def test_a_name_that_would_read_as_an_option_is_refused_on_load(inv, raw, path):
    config = config_of(raw)
    parent = config
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = "-oProxyCommand=x"
    loaded, errs = from_entities(to_entities(inv), config)
    assert loaded is None and any(path[-1] in e for e in errs)


def test_a_host_key_that_would_read_as_an_option_is_refused_on_load(inv, raw):
    config = config_of(raw)
    config["hosts"]["-oProxyCommand=x"] = {}
    loaded, errs = from_entities(to_entities(inv), config)
    assert loaded is None and any("-oProxyCommand=x" in e for e in errs)


def test_a_service_host_that_would_read_as_an_option_is_refused_on_load(raw):
    raw["hosts"]["-oProxyCommand=x"] = {}
    raw["services"][0]["host"] = "-oProxyCommand=x"
    with pytest.raises(ValidationError, match="-oProxyCommand=x"):
        Inventory.model_validate(raw)


def test_proxmox_ssh_must_name_a_proxmox_host(raw):
    raw["probes"]["proxmox_ssh"] = "node1"
    with pytest.raises(ValidationError, match="probes.proxmox_ssh: 'node1' is not a host with proxmox"):
        Inventory.model_validate(raw)


def test_proxmox_ssh_must_be_a_defined_host(raw):
    raw["probes"]["proxmox_ssh"] = "mars"
    with pytest.raises(ValidationError, match="probes.proxmox_ssh: host 'mars' is not defined in hosts"):
        Inventory.model_validate(raw)


def test_postgres_host_must_have_a_docker_context(raw):
    raw["probes"]["postgres"]["host"] = "pve1"
    with pytest.raises(ValidationError, match="probes.postgres.host: 'pve1' is not a host with a docker_context"):
        Inventory.model_validate(raw)


def test_a_blank_fehrist_yaml_is_refused_with_a_schema_error(inv, raw, tmp_path):
    (tmp_path / "catalog-info.yaml").write_text(dump_catalog(inv))
    (tmp_path / "fehrist.yaml").write_text("")
    loaded, errs = load(tmp_path / "catalog-info.yaml")
    assert loaded is None and errs == ["schema: fehrist.yaml must be a mapping of config keys"]


def _cli(tmp_path, inv, raw):
    (tmp_path / "catalog-info.yaml").write_text(dump_catalog(inv))
    (tmp_path / "fehrist.yaml").write_text(yaml.safe_dump(config_of(raw)))
    return ["-i", str(tmp_path / "catalog-info.yaml")]


def test_check_reports_a_consumer_root_that_is_not_a_directory(raw, tmp_path, monkeypatch, capsys):
    missing = tmp_path / "gone"
    raw["consumer_roots"] = [str(tmp_path), str(missing)]
    inv = Inventory.model_validate(raw)
    monkeypatch.setattr(cli, "run_check", lambda inv, probe: [])
    monkeypatch.setattr(cli, "run_net_check", lambda *a: [])
    monkeypatch.setattr(cli.RealProbe, "for_inventory", lambda inv: None)
    assert cli.main([*_cli(tmp_path, inv, raw), "check", "--consumers"]) == 1
    out = capsys.readouterr().out
    assert f"{missing}: consumer root is not a directory" in out and "1 drift finding(s)" in out


def test_compose_dirs_refuses_a_missing_services_dir(tmp_path):
    p = RealProbe({}, "pve1", PostgresProbe(host="node1", container="pg-main"), tmp_path / "gone")
    with pytest.raises(ProbeError, match=f"services_dir {tmp_path / 'gone'} is not a directory"):
        p.compose_dirs()


def test_check_reports_a_missing_services_dir_as_unreadable(inv, tmp_path):
    class Probe(FakeProbe):
        def compose_dirs(self):
            return RealProbe({}, "pve1", inv.probes.postgres, tmp_path / "gone").compose_dirs()

    findings = run_check(inv, Probe())
    assert [f.subject for f in findings if f.code == "unreadable"] == ["compose_dirs@node1"]
    assert "gone" in next(f.msg for f in findings if f.code == "unreadable")


def test_render_readme_falls_back_to_the_readme_config_key(raw, tmp_path, capsys):
    readme = tmp_path / "README.md"
    readme.write_text(f"intro\n{BEGIN}\nold\n{END}\n")
    raw["readme"] = str(readme)
    inv = Inventory.model_validate(raw)
    args = _cli(tmp_path, inv, raw)
    assert cli.main([*args, "render", "readme", "--check"]) == 1
    assert f"{readme} is stale" in capsys.readouterr().err
    assert cli.main([*args, "render", "readme"]) == 0
    assert cli.main([*args, "render", "readme", "--check"]) == 0


def test_default_tunnel_must_be_a_defined_tunnel(raw):
    raw["default_tunnel"] = "ghost"
    assert any("tunnel ghost is not defined" in p for p in problems(Inventory.model_validate(raw)))


def test_annotation_prefix_names_the_keys_and_the_header(raw):
    raw["annotation_prefix"] = "acme.test"
    raw["services"][0]["status"] = "dormant"
    inv = Inventory.model_validate(raw)
    web = next(d for d in to_entities(inv) if d["metadata"]["name"] == "web")
    assert web["metadata"]["annotations"] == {"acme.test/status": "dormant"}
    assert "annotation acme.test/status." in dump_catalog(inv)
    back, errs = from_entities(to_entities(inv), config_of(raw))
    assert back is not None and errs == [] and back.services[0].status == "dormant"


@pytest.mark.parametrize("field,suffix", [("status", "status"), ("public_approved", "public-approved")])
def test_an_annotation_under_another_prefix_is_ignored_not_refused(raw, field, suffix):
    raw["annotation_prefix"] = "acme.test"
    raw["services"][0][field] = "dormant" if field == "status" else "me 2026-01-01"
    config = config_of(raw)
    config["annotation_prefix"] = "other.test"
    loaded, errs = from_entities(to_entities(Inventory.model_validate(raw)), config)
    assert not any("annotation" in e for e in errs)
    assert loaded is not None and getattr(loaded.services[0], field) is None


@pytest.mark.parametrize("typo", ["fehrist.example.com/stauts", "fehrist.example.com/public_approved"])
def test_a_misspelt_annotation_under_the_configured_prefix_is_refused_not_dropped(inv, raw, typo):
    docs = to_entities(inv)
    next(d for d in docs if d["metadata"]["name"] == "web")["metadata"]["annotations"] = {typo: "dormant"}
    loaded, errs = from_entities(docs, config_of(raw))
    assert loaded is None
    assert any(f"annotation '{typo}' is not a known fehrist.example.com key" in e for e in errs)


def test_probe_targets_come_from_the_inventory(raw, monkeypatch):
    raw["probes"] = {"proxmox_ssh": "pve2", "postgres": {"host": "vm-web", "container": "pg"}}
    calls: list[list[str]] = []
    monkeypatch.setattr(probe_module, "_run", lambda cmd: calls.append(cmd) or "")
    p = RealProbe.for_inventory(Inventory.model_validate(raw))
    p.vms()
    p.pgdbs()
    p.containers("node1")
    assert calls[0][:4] == ["ssh", "-o", "BatchMode=yes", "pve2"]
    assert calls[1][:5] == ["docker", "--context", "ctx-a", "exec", "pg"]
    assert calls[2][:2] == ["docker", "ps"]
