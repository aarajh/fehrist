from __future__ import annotations

import pytest

from fehrist.model import DataItem
from fehrist.render import backup_lists, services_table


def test_an_item_with_neither_tier_nor_alias_fails_the_backup_lists_instead_of_vanishing(inv):
    inv.services[0].data.append(DataItem.model_construct(name="orphan", kind="path", ref="/mnt/a/orphan"))  # bypasses DataItem's own check
    with pytest.raises(ValueError, match="web/orphan: no tier and no alias_of"):
        backup_lists(inv)


def test_backup_lists_group_by_host_and_tier(inv):
    out = backup_lists(inv)
    node1 = out["hosts"]["node1"]
    assert [i["ref"] for i in node1["T2"]["include"]] == ["appdb", "web_main"]
    assert [i["ref"] for i in node1["T1"]["include"]] == ["/mnt/a/keep"]
    assert out["hosts"]["pve1"]["T2"]["exclude"] == ["/scratch"]


def test_t5_is_never_in_include(inv):
    t5 = backup_lists(inv)["hosts"]["node1"]["T5"]
    assert t5["include"] == []
    assert [i["ref"] for i in t5["no_backup"]] == ["/mnt/a/junk"]


def test_retention_comes_from_the_inventory(inv):
    r = backup_lists(inv)["retention"]
    assert r["T1"] == {"backup": True, "daily": 30, "weekly": 12, "monthly": 36, "db_dumps": None}
    assert r["T2"]["db_dumps"] == "daily"
    assert r["T5"]["backup"] is False


def test_item_host_override_moves_item_to_that_host(raw):
    from fehrist.model import Inventory
    raw["services"][0]["data"][0]["host"] = "vm-web"
    out = backup_lists(Inventory.model_validate(raw))
    assert "web_main" in [i["ref"] for i in out["hosts"]["vm-web"]["T2"]["include"]]
    assert "web_main" not in [i["ref"] for i in out["hosts"]["node1"]["T2"]["include"]]


def test_services_table_has_row_per_service_with_tiers(inv):
    lines = services_table(inv).splitlines()
    assert len(lines) == 2 + len(inv.services)
    web = next(row for row in lines if row.startswith("| web "))
    assert "T2,T4" in web and "https://web.example.internal" in web
    assert "| old |" in services_table(inv) and "retired" in next(row for row in lines if row.startswith("| old "))


def test_systems_view_lists_components_containers_and_tiers(inv):
    from conftest import FakeProbe
    from fehrist.render import systems_view
    text = systems_view(inv, FakeProbe())
    assert "## app (live)" in text and "## gone (retired)" in text
    web = next(row for row in text.splitlines() if row.startswith("| web "))
    assert "web-1" in web and "main (T2)" in web and "cache (T4)" in web
    old = next(row for row in text.splitlines() if row.startswith("| old "))
    assert "retired" in old


def test_via_dumps_volume_is_not_in_file_level_include(raw):
    from fehrist.model import Inventory
    raw["services"][1]["data"].append({"name": "pgdata", "kind": "volume", "ref": "db_raw", "tier": "T2", "backup": "via-dumps"})
    t2 = backup_lists(Inventory.model_validate(raw))["hosts"]["node1"]["T2"]
    assert "db_raw" not in [i["ref"] for i in t2["include"]]
    assert [i["ref"] for i in t2["via_dumps"]] == ["db_raw"]


def test_escrow_item_is_never_in_include_and_the_key_is_optional(raw):
    from fehrist.model import Inventory
    base = backup_lists(Inventory.model_validate(raw))
    assert all("escrow" not in t for h in base["hosts"].values() for t in h.values())
    raw["services"][1]["data"].append({"name": "keys", "kind": "path", "ref": "/var/db/keys", "tier": "T1", "backup": "escrow", "host": "node2"})
    t1 = backup_lists(Inventory.model_validate(raw))["hosts"]["node2"]["T1"]
    assert t1["include"] == [] and t1["escrow"] == [{"kind": "path", "ref": "/var/db/keys", "service": "db"}]
