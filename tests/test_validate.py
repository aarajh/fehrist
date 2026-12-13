from __future__ import annotations

import pytest
from pydantic import ValidationError

from fehrist.model import Inventory, highest_tier, inherited_tier
from fehrist.validate import problems

from conftest import config_of


def test_clean_inventory_has_no_problems(inv):
    assert problems(inv) == []


def test_duplicate_service_name(raw):
    raw["services"].append(dict(raw["services"][0]))
    assert any("duplicate service name: web" in p for p in problems(Inventory.model_validate(raw)))


def test_depends_on_must_resolve(raw):
    raw["services"][0]["depends_on"] = ["nope"]
    assert any("'nope' does not resolve" in p for p in problems(Inventory.model_validate(raw)))


def test_duplicate_item_name_within_service(raw):
    raw["services"][0]["data"][1]["name"] = "main"
    assert any("duplicate data item name main" in p for p in problems(Inventory.model_validate(raw)))


def test_same_ref_owned_twice(raw):
    raw["services"][1]["data"].append({"name": "again", "kind": "volume", "ref": "web_main", "tier": "T4", "host": "node1"})
    assert any("already owned by web" in p for p in problems(Inventory.model_validate(raw)))


def test_same_ref_on_different_hosts_is_fine(raw):
    raw["services"][1]["data"].append({"name": "stale", "kind": "volume", "ref": "web_main", "tier": "T4", "host": "vm-web"})
    assert problems(Inventory.model_validate(raw)) == []


def test_alias_colliding_with_name_on_same_host(raw):
    raw["services"][0]["aliases"] = ["db"]
    assert any("collides" in p for p in problems(Inventory.model_validate(raw)))


def test_alias_equal_to_name_on_other_host_is_fine(raw):
    raw["services"].append({"name": "web2", "system": "app", "aliases": ["web"], "host": "vm-web", "kind": "compose",
                            "source": "services/web2/docker-compose.yml", "exposure": "none", "owner": "me", "purpose": "x"})
    assert problems(Inventory.model_validate(raw)) == []


def test_missing_tier_definition(raw):
    del raw["tiers"]["T3"]
    assert any("tier T3 is not defined" in p for p in problems(Inventory.model_validate(raw)))


@pytest.mark.parametrize("field,value", [("exposure", "dmz"), ("kind", "pod"), ("status", "maybe")])
def test_schema_rejects_bad_enums(raw, field, value):
    raw["services"][0][field] = value
    with pytest.raises(ValidationError):
        Inventory.model_validate(raw)


def test_schema_rejects_unknown_fields(raw):
    raw["services"][0]["image_tag"] = "1.2.3"
    with pytest.raises(ValidationError):
        Inventory.model_validate(raw)


def test_highest_tier_is_lowest_number():
    assert highest_tier(["T4", "T2", "T5"]) == "T2"


def test_unlisted_data_inherits_services_highest_tier(inv):
    web = next(s for s in inv.services if s.name == "web")
    assert inherited_tier(web) == "T2"
    old = next(s for s in inv.services if s.name == "old")
    assert inherited_tier(old) is None


def test_item_needs_exactly_one_of_tier_or_alias(raw):
    raw["services"][3]["data"][0]["alias_of"] = "store/junk"
    with pytest.raises(ValidationError):
        Inventory.model_validate(raw)
    del raw["services"][3]["data"][0]["alias_of"], raw["services"][3]["data"][0]["tier"]
    with pytest.raises(ValidationError):
        Inventory.model_validate(raw)


def test_alias_must_resolve_to_path_item(raw):
    raw["services"][3]["data"].append({"name": "x", "kind": "path", "ref": "/mnt/a/x", "alias_of": "store/nope"})
    assert any("alias_of" in p for p in problems(Inventory.model_validate(raw)))
    raw["services"][3]["data"][-1]["alias_of"] = "web/main"
    assert any("alias_of" in p for p in problems(Inventory.model_validate(raw)))


def test_alias_is_excluded_from_render(raw):
    from fehrist.render import backup_lists
    raw["services"][3]["data"].append({"name": "x", "kind": "path", "ref": "/mnt/a/x", "alias_of": "store/keep"})
    out = backup_lists(Inventory.model_validate(raw))
    assert "/mnt/a/x" not in str(out)


def test_component_requires_a_system(raw):
    del raw["services"][0]["system"]
    with pytest.raises(ValidationError):
        Inventory.model_validate(raw)


def test_component_with_unknown_system(raw):
    raw["services"][0]["system"] = "nope"
    assert any("system 'nope' does not exist" in p for p in problems(Inventory.model_validate(raw)))


def test_system_without_components(raw):
    raw["systems"].append({"name": "empty", "owner": "me", "purpose": "x"})
    assert any("system empty has no components" in p for p in problems(Inventory.model_validate(raw)))


def test_duplicate_system(raw):
    raw["systems"].append(dict(raw["systems"][0]))
    assert any("duplicate system name: app" in p for p in problems(Inventory.model_validate(raw)))


def test_component_inherits_system_status(inv):
    old = next(s for s in inv.services if s.name == "old")
    web = next(s for s in inv.services if s.name == "web")
    assert old.status is None and inv.status_of(old) == "retired"
    assert inv.status_of(web) == "live"


def test_retiring_a_system_retires_its_components(raw):
    raw["systems"][0]["status"] = "retired"
    i = Inventory.model_validate(raw)
    assert {i.status_of(s) for s in i.services if s.system == "app"} == {"retired"}


def test_component_may_override_to_less_alive(raw):
    raw["services"][0]["status"] = "dormant"
    i = Inventory.model_validate(raw)
    assert problems(i) == [] and i.status_of(i.services[0]) == "dormant"


def test_component_cannot_be_more_alive_than_its_system(raw):
    raw["services"][4]["status"] = "live"  # 'old' sits in the retired system
    assert any("more alive than system gone" in p for p in problems(Inventory.model_validate(raw)))


def _sys_dep_raw(raw):
    raw["systems"][0]["depends_on"] = ["infra"]  # app -> infra
    return raw


def test_system_dependency_expands_to_components(raw):
    i = Inventory.model_validate(_sys_dep_raw(raw))
    web = next(s for s in i.services if s.name == "web")
    # explicit [db] first, then every component of the infra system, de-duplicated
    assert i.effective_depends_on(web) == ["db", "box", "store"]
    box = next(s for s in i.services if s.name == "box")
    assert i.effective_depends_on(box) == []  # infra depends on nothing; no reverse edge


def test_system_depends_on_must_resolve_and_not_self(raw):
    raw["systems"][0]["depends_on"] = ["nope", "app"]
    ps = problems(Inventory.model_validate(raw))
    assert any("system app: depends_on 'nope' does not resolve" in p for p in ps)
    assert any("system app: depends on itself" in p for p in ps)


def test_system_dependency_roundtrips_through_entities(raw):
    from fehrist.catalog import from_entities, to_entities
    i = Inventory.model_validate(_sys_dep_raw(raw))
    docs = to_entities(i)
    app = next(d for d in docs if d["kind"] == "System" and d["metadata"]["name"] == "app")
    assert app["spec"]["fehrist"] == {"dependsOn": ["system:infra"]}
    back, errs = from_entities(docs, config_of(raw))
    assert errs == [] and back.model_dump() == i.model_dump()


def test_rendered_systems_view_shows_expanded_dependencies(raw):
    from fehrist.contract import systems_doc
    doc = systems_doc(Inventory.model_validate(_sys_dep_raw(raw)))
    web = doc["systems"][0]["components"][0]
    assert web["name"] == "web" and web["depends_on"] == ["db", "box", "store"]


def test_lxc_must_live_on_pve1_and_datasets_are_a_data_kind(raw):
    ct = {"name": "ct", "system": "app", "host": "node1", "kind": "lxc", "source": "pct:301", "exposure": "tailnet",
          "owner": "me", "purpose": "container",
          "data": [{"name": "share", "kind": "dataset", "ref": "rpool/x", "tier": "T1"}]}
    raw["services"].append(ct)
    assert any("must be on host pve1" in p for p in problems(Inventory.model_validate(raw)))
    ct["host"] = "pve1"
    assert problems(Inventory.model_validate(raw)) == []


def test_lxc_may_also_live_on_pve2(raw):
    ct = {"name": "ct", "system": "app", "host": "pve2", "kind": "lxc", "source": "pct:302", "exposure": "tailnet",
          "owner": "me", "purpose": "container"}
    raw["services"].append(ct)
    assert problems(Inventory.model_validate(raw)) == []


@pytest.mark.parametrize("pat", ["^ci_.*", "ci_.*$", "^ci_(.*$"])
def test_cache_volume_pattern_must_be_an_anchored_valid_regex(raw, pat):
    raw["cache_volumes"] = [pat]
    assert any(p.startswith("cache_volumes:") for p in problems(Inventory.model_validate(raw)))
