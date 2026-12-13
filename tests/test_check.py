"""Every check has a clean case and a planted violation (non-vacuity)."""
from __future__ import annotations

from fehrist.check import run_check
from fehrist.model import Inventory
from fehrist.probe import Container, Volume

from conftest import FakeProbe


def codes(inv, probe):
    return {(f.code, f.subject) for f in run_check(inv, probe)}


def test_clean_reality_has_no_drift(inv):
    assert run_check(inv, FakeProbe()) == []


def test_findings_name_the_configured_hosts_not_the_default_ones(raw):
    """The scan host, the proxmox host and the postgres host are 3 different names, none of them a built-in."""
    rename = {"node1": "alpha", "pve1": "beta", "vm-web": "gamma"}
    raw["hosts"] = {rename.get(h, h): c for h, c in raw["hosts"].items()}
    for s in raw["services"]:
        s["host"] = rename.get(s["host"], s["host"])
    raw["services"][1]["host"] = "gamma"  # db: the postgres host is not the scan host
    raw["scan_host"] = "alpha"
    raw["probes"] = {"proxmox_ssh": "beta", "postgres": {"host": "gamma", "container": "pg-main"}}
    p = FakeProbe()
    p.c = {"alpha": [Container("web-1", "web", True)], "gamma": [Container("db", "db", True)],
           "vm-tools": []}
    p.v = {"alpha": p.v["node1"], "gamma": [], "vm-tools": []}
    inv = Inventory.model_validate(raw)
    assert run_check(inv, p) == []
    p.c["alpha"].append(Container("stray", "stray", True))
    p._vms["101"] = "new"
    p._pg.add("extra")
    p._dirs.add("newsvc")
    p.fs["/mnt/a"].append("/mnt/a/surprise")
    del p.fs["/mnt/a/keep"]
    assert {f.subject for f in run_check(inv, p)} == {
        "alpha/stray", "beta/vm 101", "gamma/pgdb extra", "alpha/compose/newsvc",
        "alpha/path /mnt/a/surprise", "alpha/path /mnt/a/keep",
    }


def test_uncatalogued_container_project(inv):
    p = FakeProbe()
    p.c["node1"].append(Container("stray", "stray", True))
    assert ("uncatalogued", "node1/stray") in codes(inv, p)


def test_missing_live_service(inv):
    p = FakeProbe()
    p.c["node1"] = [c for c in p.c["node1"] if c.project != "web"]
    assert ("missing", "node1/web") in codes(inv, p)


def test_live_service_not_running_and_on_demand_exemption(inv, raw):
    p = FakeProbe()
    p.c["node1"][0] = Container("web-1", "web", False)
    assert ("not-running", "node1/web") in codes(inv, p)
    raw["services"][0]["on_demand"] = True
    from fehrist.model import Inventory
    assert run_check(Inventory.model_validate(raw), p) == []


def test_retired_service_still_present(inv):
    p = FakeProbe()
    p.c["node1"].append(Container("old-1", "old", True))
    assert ("retired-present", "node1/old") in codes(inv, p)


def test_uncatalogued_volume(inv):
    p = FakeProbe()
    p.v["node1"].append(Volume("mystery", None))
    assert ("uncatalogued", "node1/volume mystery") in codes(inv, p)


def test_volume_of_catalogued_project_inherits(inv):
    p = FakeProbe()
    p.v["node1"].append(Volume("web_logs", "web"))
    assert run_check(inv, p) == []


def test_volume_of_project_without_data_cannot_inherit(inv):
    p = FakeProbe()
    p.v["node1"].append(Volume("old_data", "old"))
    assert ("no-tier", "node1/volume old_data") in codes(inv, p)


def test_anonymous_volume_is_covered_by_default_tier(inv):
    p = FakeProbe()
    p.v["node1"].append(Volume("a" * 64, None))
    assert run_check(inv, p) == []


def test_catalogued_volume_missing(inv):
    p = FakeProbe()
    p.v["node1"] = [v for v in p.v["node1"] if v.name != "web_cache"]
    assert ("missing", "node1/volume web_cache") in codes(inv, p)


def test_uncatalogued_and_missing_vm(inv):
    p = FakeProbe()
    p._vms["101"] = "new"
    assert ("uncatalogued", "pve1/vm 101") in codes(inv, p)
    p = FakeProbe()
    p._vms = {}
    assert ("missing", "pve1/vm 100") in codes(inv, p)
    assert ("missing", "pve1/vm-disk 100") in codes(inv, p)


def test_uncatalogued_and_missing_pgdb(inv):
    p = FakeProbe()
    p._pg.add("extra")
    assert ("uncatalogued", "node1/pgdb extra") in codes(inv, p)
    p = FakeProbe()
    p._pg = set()
    assert ("missing", "node1/pgdb appdb") in codes(inv, p)


def test_uncatalogued_compose_dir(inv):
    p = FakeProbe()
    p._dirs.add("newsvc")
    assert ("uncatalogued", "node1/compose/newsvc") in codes(inv, p)


def test_uncatalogued_path_under_scan_root(inv):
    p = FakeProbe()
    p.fs["/mnt/a"].append("/mnt/a/surprise")
    assert ("uncatalogued", "node1/path /mnt/a/surprise") in codes(inv, p)


def test_path_below_a_catalogued_ref_is_covered(inv):
    p = FakeProbe()
    p.fs["/mnt/a"] = ["/mnt/a/keep", "/mnt/a/junk"]
    p.fs["/mnt/a/keep"] = ["/mnt/a/keep/deep"]
    assert run_check(inv, p) == []


def test_catalogued_path_missing(inv):
    p = FakeProbe()
    del p.fs["/mnt/a/keep"]
    assert ("missing", "node1/path /mnt/a/keep") in codes(inv, p)


def test_unreadable_source_is_reported_not_swallowed(inv):
    p = FakeProbe()
    p.broken.add("vms")
    assert any(c == "unreadable" for c, _ in codes(inv, p))


def test_retired_service_compose_dir_is_not_drift(inv):
    p = FakeProbe()
    p._dirs.add("old")
    assert run_check(inv, p) == []


def test_testcontainers_fixture_is_not_drift_but_an_unlabelled_stray_is(inv):
    p = FakeProbe()
    p.c["node1"] += [Container("testcontainers-ryuk-1", None, True, ephemeral=True), Container("stray", None, True)]
    assert codes(inv, p) == {("uncatalogued", "node1/stray")}


def test_volume_matching_a_cache_pattern_is_not_drift_but_others_still_are(raw):
    from fehrist.model import Inventory
    raw["cache_volumes"] = [r"^.+_gocache$"]
    p = FakeProbe()
    p.v["node1"] += [Volume("ci1_gocache", None), Volume("ci1_gocache_old", None)]
    assert codes(Inventory.model_validate(raw), p) == {("uncatalogued", "node1/volume ci1_gocache_old")}


def test_retired_service_volume_still_exists(inv, raw):
    from fehrist.model import Inventory
    raw["services"][4]["data"] = [{"name": "v", "kind": "volume", "ref": "old_data", "tier": "T4"}]
    p = FakeProbe()
    assert run_check(Inventory.model_validate(raw), p) == []
    p.v["node1"].append(Volume("old_data", None))
    assert ("retired-present", "node1/volume old_data") in codes(Inventory.model_validate(raw), p)


def test_two_path_items_same_inode_flagged(inv):
    p = FakeProbe()
    p.ids = {"/mnt/a/keep": (1, 5), "/mnt/a/junk": (1, 5)}
    assert ("duplicate-path", "node1/path /mnt/a/junk") in codes(inv, p)
    p.ids = {"/mnt/a/keep": (1, 5), "/mnt/a/junk": (1, 6)}
    assert run_check(inv, p) == []


def test_alias_item_is_not_a_duplicate_and_must_match(raw):
    from fehrist.model import Inventory
    raw["services"][3]["data"].append({"name": "also", "kind": "path", "ref": "/mnt/a/also", "alias_of": "store/keep"})
    raw["scan_roots"] = ["/mnt/a"]
    i = Inventory.model_validate(raw)
    p = FakeProbe()
    p.fs["/mnt/a/also"] = []
    p.fs["/mnt/a"].append("/mnt/a/also")
    p.ids = {"/mnt/a/keep": (1, 5), "/mnt/a/also": (1, 5)}
    assert run_check(i, p) == []
    p.ids["/mnt/a/also"] = (1, 9)
    assert ("alias-mismatch", "node1/path /mnt/a/also") in codes(i, p)


def test_dormant_service_is_not_flagged_stopped_or_absent(inv, raw):
    from fehrist.model import Inventory
    raw["services"][0]["status"] = "dormant"
    i = Inventory.model_validate(raw)
    p = FakeProbe()
    p.c["node1"][0] = Container("web-1", "web", False)
    assert run_check(i, p) == []
    p.c["node1"] = [c for c in p.c["node1"] if c.project != "web"]
    assert run_check(i, p) == []
    raw["services"][0]["status"] = "live"
    assert ("missing", "node1/web") in codes(Inventory.model_validate(raw), p)


def test_volume_mounted_by_live_container_is_never_retired_present(inv, raw):
    from fehrist.model import Inventory
    raw["services"][4]["data"] = [{"name": "v", "kind": "volume", "ref": "old_data", "tier": "T4"}]
    i = Inventory.model_validate(raw)
    p = FakeProbe()
    p.v["node1"].append(Volume("old_data", None))
    assert ("retired-present", "node1/volume old_data") in codes(i, p)  # nobody mounts it
    p.c["node1"][1] = Container("db", "db", True, frozenset({"old_data"}))
    found = codes(i, p)
    assert ("mounted-by-live", "node1/volume old_data") in found
    assert ("retired-present", "node1/volume old_data") not in found
    p.c["node1"][1] = Container("db", "db", False, frozenset({"old_data"}))  # stopped: not live
    assert ("retired-present", "node1/volume old_data") in codes(i, p)
