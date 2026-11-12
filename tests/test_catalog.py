from __future__ import annotations

import copy

import yaml

from fehrist.catalog import API, from_entities, to_entities
from fehrist.model import Inventory
from fehrist.validate import validate_file

from conftest import config_of


def roundtrip(inv, raw):
    return from_entities(copy.deepcopy(to_entities(inv)), config_of(raw))


def test_roundtrip_preserves_inventory(inv, raw):
    back, errs = roundtrip(inv, raw)
    assert errs == [] and back.model_dump() == inv.model_dump()


def test_entities_carry_the_api_version_kind_and_derived_spec_fields(inv):
    docs = to_entities(inv)
    assert {d["apiVersion"] for d in docs} == {API}
    kinds = {d["metadata"]["name"]: d["kind"] for d in docs}
    assert kinds["app"] == "System" and kinds["web"] == "Component"
    assert kinds["old"] == "Component"
    web = next(d for d in docs if d["metadata"]["name"] == "web")
    assert web["spec"]["lifecycle"] == "production" and web["spec"]["system"] == "app"
    assert web["spec"]["dependsOn"] == ["resource:db"] or web["spec"]["dependsOn"] == ["component:db"]
    assert web["metadata"]["links"] == [{"url": "https://web.example.internal"}]


def test_db_and_vm_roles_become_resources(raw):
    raw["services"][1]["role"] = "db"
    raw["services"][2]["role"] = "vm"
    docs = {d["metadata"]["name"]: d for d in to_entities(Inventory.model_validate(raw))}
    assert docs["db"]["kind"] == "Resource" and docs["db"]["spec"]["type"] == "database"
    assert docs["box"]["spec"]["type"] == "virtual-machine"
    assert docs["web"]["spec"]["dependsOn"] == ["resource:db"]


def test_retired_system_maps_to_deprecated_lifecycle(inv):
    old = next(d for d in to_entities(inv) if d["metadata"]["name"] == "old")
    assert old["spec"]["lifecycle"] == "deprecated"


def test_lifecycle_must_match_effective_status(inv, raw):
    docs = to_entities(inv)
    next(d for d in docs if d["metadata"]["name"] == "old")["spec"]["lifecycle"] = "production"
    _, errs = from_entities(docs, config_of(raw))
    assert any("old: spec.lifecycle is production" in e for e in errs)


def test_status_override_annotation(raw):
    raw["services"][0]["status"] = "dormant"
    inv = Inventory.model_validate(raw)
    web = next(d for d in to_entities(inv) if d["metadata"]["name"] == "web")
    assert web["metadata"]["annotations"] == {"fehrist.example.com/status": "dormant"}
    assert web["spec"]["lifecycle"] == "experimental"
    assert roundtrip(inv, raw)[1] == []


def test_rejects_bad_entities(inv, raw):
    docs = to_entities(inv)
    docs[0]["apiVersion"] = "v1"
    docs.append({"apiVersion": API, "kind": "Group", "metadata": {"name": "g"}, "spec": {}})
    docs.append({"apiVersion": API, "kind": "Component", "metadata": {"name": "bad name!"}, "spec": {}})
    _, errs = from_entities(docs, config_of(raw))
    joined = "\n".join(errs)
    assert "apiVersion must be" in joined and "unsupported kind" in joined
    assert "invalid metadata.name" in joined and "spec.owner is required" in joined


def test_unknown_fehrist_key_rejected(inv, raw):
    docs = to_entities(inv)
    next(d for d in docs if d["metadata"]["name"] == "web")["spec"]["fehrist"]["image"] = "x:1"
    _, errs = from_entities(docs, config_of(raw))
    assert any("unknown spec.fehrist keys" in e for e in errs)


def test_validate_file_reads_multidoc_plus_config(inv, raw, tmp_path):
    (tmp_path / "catalog-info.yaml").write_text(yaml.safe_dump_all(to_entities(inv), sort_keys=False))
    (tmp_path / "fehrist.yaml").write_text(yaml.safe_dump(config_of(raw)))
    got, errs = validate_file(tmp_path / "catalog-info.yaml")
    assert errs == [] and got is not None and len(got.services) == len(inv.services)
    raw2 = copy.deepcopy(to_entities(inv))
    next(d for d in raw2 if d["metadata"]["name"] == "web")["spec"]["dependsOn"] = ["component:nope"]
    (tmp_path / "catalog-info.yaml").write_text(yaml.safe_dump_all(raw2, sort_keys=False))
    _, errs = validate_file(tmp_path / "catalog-info.yaml")
    assert any("'nope' does not resolve" in e for e in errs)
