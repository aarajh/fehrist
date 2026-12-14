from __future__ import annotations

import json

import pytest

from fehrist.contract import dns_doc, tunnel_doc, tunnel_v2_doc
from fehrist.model import Inventory
from fehrist.netcheck import LiveRule, compare_dns, compare_tunnel, run_net_check, tunnel_rules, unbound_overrides
from fehrist.validate import problems

from conftest import config_of


def pub(raw, approved="alice 2026-11-12 (pre-existing)", hosts=("web.example.com", "alias.example.com")):
    raw["services"][0]["exposure"] = "public"
    raw["services"][0]["public_hostnames"] = list(hosts)
    if approved:
        raw["services"][0]["public_approved"] = approved
    return Inventory.model_validate(raw)


def test_tunnel_v1_exact_shape(raw):
    assert tunnel_doc(pub(raw)) == {"schema_version": 1, "ingress": [
        {"hostname": "alias.example.com", "component": "web", "service": "http://proxy:80"},
        {"hostname": "web.example.com", "component": "web", "service": "http://proxy:80"}]}


def test_tunnel_keeps_dormant_drops_retired_and_non_public(raw):
    raw["services"][0]["status"] = "dormant"
    assert [r["hostname"] for r in tunnel_doc(pub(raw))["ingress"]] == ["alias.example.com", "web.example.com"]
    raw["services"][0]["status"] = "retired"
    assert tunnel_doc(pub(raw))["ingress"] == []
    raw["services"][0]["status"] = "live"
    raw["services"][0]["exposure"] = "tailnet"
    raw["services"][0]["public_hostnames"] = []
    assert tunnel_doc(Inventory.model_validate(raw))["ingress"] == []


def test_public_component_needs_approval_annotation(raw):
    assert any("public-approved" in p for p in problems(pub(raw, approved=None)))
    assert any("public-approved" in p for p in problems(pub(raw, approved="someone")))  # no date
    assert problems(pub(raw)) == []


def test_public_component_needs_hostnames_and_only_public_may_have_them(raw):
    assert any("needs spec.fehrist.public_hostnames" in p for p in problems(pub(raw, hosts=())))
    raw["services"][0]["exposure"] = "tailnet"
    raw["services"][0]["public_hostnames"] = ["x.example.com"]
    assert any("only apply to exposure public" in p for p in problems(Inventory.model_validate(raw)))


def test_hostname_claimed_twice(raw):
    pub(raw)
    raw["services"][1]["exposure"] = "public"
    raw["services"][1]["public_hostnames"] = ["web.example.com"]
    raw["services"][1]["public_approved"] = "alice 2026-11-12"
    assert any("claimed by more than one" in p for p in problems(Inventory.model_validate(raw)))


def test_public_approval_survives_entity_roundtrip(raw):
    from fehrist.catalog import from_entities, to_entities
    i = pub(raw)
    docs = to_entities(i)
    web = next(d for d in docs if d["metadata"]["name"] == "web")
    assert web["metadata"]["annotations"]["fehrist.example.com/public-approved"].startswith("alice")
    back, errs = from_entities(docs, config_of(raw))
    assert errs == [] and back.model_dump() == i.model_dump()


TWO_TUNNELS = {"main": {"ingress_service": "http://proxy:80"}, "edge": {"ingress_service": "http://edge-proxy:80"}}


def two_tunnels(raw, tunnel="edge", path=None, **extra):
    raw["tunnels"] = TWO_TUNNELS
    raw["services"][0].update(tunnel=tunnel, public_path=path, **extra)
    return pub(raw)


def test_tunnel_v2_carries_tunnel_and_path_and_v1_keeps_only_what_a_v1_reader_can_route(raw):
    raw["services"][1].update(exposure="public", public_hostnames=["plain.example.com"], public_approved="alice 2026-11-12")
    inv = two_tunnels(raw, path="^/api/hook$|^/api/ping$")  # an alternation: the emitted path wraps it so neither arm escapes the anchors
    hooked = {"component": "web", "tunnel": "edge", "service": "http://edge-proxy:80", "path": "^(?:^/api/hook$|^/api/ping$)$"}
    assert tunnel_v2_doc(inv) == {"schema_version": 2, "tunnels": ["edge", "main"], "ingress": [
        {"hostname": "alias.example.com", **hooked}, {"hostname": "web.example.com", **hooked},
        {"hostname": "plain.example.com", "component": "db", "tunnel": "main", "service": "http://proxy:80"}]}
    assert [r["hostname"] for r in tunnel_doc(inv)["ingress"]] == ["plain.example.com"]
    inv.services[0].tunnel = None  # main tunnel, but path-restricted: still not for a v1 reader
    assert [r["hostname"] for r in tunnel_doc(inv)["ingress"]] == ["plain.example.com"]


@pytest.mark.parametrize("edit,needle", [
    (dict(tunnel="nope"), "tunnel 'nope' is not defined"),
    (dict(tunnel=""), "tunnel '' is not defined"),
    (dict(public_path=""), "must start with ^ and end with $"),
    (dict(public_path="/api$"), "must start with ^ and end with $"),
    (dict(public_path="^/api"), "must start with ^ and end with $"),
    (dict(public_path="^/api\\$"), "must start with ^ and end with $"),  # the `$` is an escaped literal
    (dict(public_path="^/a$|/admin"), "must start with ^ and end with $"),
    (dict(public_path="^/api($"), "not a valid regex"),
    (dict(public_path="^/(?!admin)\\w+$"), "uses '(?!'"),
    (dict(public_path="^/(a)\\1$"), "uses '\\\\1'"),
    (dict(exposure="tailnet", public_hostnames=[], public_path="^/x"), "public_path only applies to exposure public"),
    (dict(exposure="tailnet", public_hostnames=[], tunnel="edge"), "tunnel only applies to exposure public"),
    (dict(exposure="tailnet", public_hostnames=[], ingress="direct"), "ingress only applies to exposure public"),
    (dict(ingress="direct", tunnel="edge"), "tunnel needs ingress tunnel, not direct"),
    (dict(ingress="direct", public_path="^/x$"), "public_path needs ingress tunnel, not direct"),
])
def test_tunnel_and_path_guards(raw, edit, needle):
    raw["tunnels"] = TWO_TUNNELS
    raw["services"][0].update(edit)
    assert any(needle in p for p in problems(pub(raw) if edit.get("exposure") != "tailnet" else Inventory.model_validate(raw)))


def test_default_tunnel_must_be_defined(raw):
    raw["tunnels"] = {"edge": TWO_TUNNELS["edge"]}
    assert any("tunnel main is not defined" in p for p in problems(Inventory.model_validate(raw)))


def test_direct_ingress_hostnames_get_no_tunnel_rule_but_still_need_approval(raw):
    raw["services"][0]["ingress"] = "direct"
    i = pub(raw)
    assert tunnel_doc(i)["ingress"] == [] and tunnel_v2_doc(i)["ingress"] == []
    raw["services"][0].pop("public_approved")
    assert any("public component needs annotation" in p for p in problems(Inventory.model_validate(raw)))


def test_direct_ingress_hostname_gets_no_dns_entry_and_stays_unique(raw):
    raw["services"][0]["ingress"] = "direct"
    raw["services"][0]["url"] = "https://web.example.com"
    assert "web.example.com" not in {e["name"] for e in dns_doc(pub(raw))["entries"]}
    raw["services"][1].update(exposure="public", ingress="direct", public_hostnames=["web.example.com"],
                              public_approved="alice 2026-12-14 (test)")
    assert "public hostname web.example.com claimed by more than one component" in problems(pub(raw))


def test_direct_ingress_survives_entity_roundtrip(raw):
    from fehrist.catalog import from_entities, to_entities
    raw["services"][0]["ingress"] = "direct"
    i = pub(raw)
    back, errs = from_entities(to_entities(i), config_of(raw))
    assert errs == [] and back is not None and back.services[0].ingress == "direct"


def test_tunnel_and_path_survive_entity_roundtrip(raw):
    from fehrist.catalog import from_entities, to_entities
    i = two_tunnels(raw, path="^/api/hook$")
    back, errs = from_entities(to_entities(i), config_of(raw))
    assert errs == [] and back.model_dump() == i.model_dump()


# ---- readers and comparisons (synthetic state / tf)

def test_unbound_overrides_reads_enabled_unbound_overrides_only(tmp_path):
    st = tmp_path / "s.tfstate"
    st.write_text(json.dumps({"resources": [
        {"type": "opnsense_unbound_host_override", "instances": [
            {"attributes": {"hostname": "a", "domain": "lab.example.internal", "enabled": True}},
            {"attributes": {"hostname": "off", "domain": "lab.example.internal", "enabled": False}}]},
        {"type": "opnsense_firewall_filter", "instances": [{"attributes": {"hostname": "x", "domain": "y"}}]}]}))
    assert unbound_overrides(st) == {"a.lab.example.internal"}


def _show(tunnels, module=False, config_tunnel_id=None):
    """`terraform show -json` for {tunnel name: [(hostname, service[, path])]}."""
    res = []
    for name, rules in tunnels.items():
        res.append({"type": "cloudflare_zero_trust_tunnel_cloudflared", "values": {"id": f"id-{name}", "name": name}})
        ingress = [{"hostname": h, "service": s, "path": (p[0] if p else "")} for h, s, *p in rules]
        res.append({"type": "cloudflare_zero_trust_tunnel_cloudflared_config",
                    "values": {"tunnel_id": config_tunnel_id or f"id-{name}", "config": [{"ingress_rule": ingress}]}})
    root = {"child_modules": [{"resources": res}]} if module else {"resources": [*res, {"type": "other", "values": {}}]}
    return json.dumps({"values": {"root_module": root}})


def test_tunnel_rules_reads_state_json_including_child_modules():
    tunnels = {"edge": [("h.dev", "http://edge-proxy:80", "^/hook$"), ("", "http_status:404")], "main-cf": [("a.dev", "http://proxy:80")]}
    expect = [LiveRule("edge", "h.dev", "http://edge-proxy:80", "^/hook$"), LiveRule("edge", None, "http_status:404", None),
              LiveRule("main-cf", "a.dev", "http://proxy:80", None)]
    assert tunnel_rules(_show(tunnels)) == expect
    assert tunnel_rules(_show(tunnels, module=True)) == expect


@pytest.mark.parametrize("bad", ['{"format_version": "1.0"}', json.dumps({"values": {"root_module": {"resources": []}}}),
                                 _show({"edge": []}, config_tunnel_id="id-gone")])
def test_tunnel_rules_rejects_state_without_the_tunnel(bad):
    with pytest.raises(ValueError):
        tunnel_rules(bad)


def test_unreadable_tunnel_state_is_unknown_not_missing(inv, tmp_path):
    state = tmp_path / "s.tfstate"
    state.write_text('{"resources": []}')

    def boom(_):
        raise OSError("no state")
    codes = [f.code for f in run_net_check(inv, state, tmp_path, show=boom)]
    assert "tunnel-unknown" in codes and "tunnel-missing" not in codes


def test_readable_tunnel_state_missing_rule_is_missing(raw, tmp_path):
    state = tmp_path / "s.tfstate"
    state.write_text('{"resources": []}')
    i = pub(raw)
    codes = [f.code for f in run_net_check(i, state, tmp_path, show=lambda _: _show({"main": [("web.example.com", "http://proxy:80")]}))]
    assert codes == ["tunnel-missing"]  # alias.example.com absent from live state


def test_live_tunnel_rules_are_compared_per_tunnel_and_path(raw, tmp_path):
    """main's Cloudflare name is main-cf. web.example.com sits on main although the catalog puts it on edge;
    alias.example.com is on edge but without the catalog's path, so it would expose the whole host."""
    state = tmp_path / "s.tfstate"
    state.write_text('{"resources": []}')
    raw["tunnels"] = {"main": {**TWO_TUNNELS["main"], "cloudflare_name": "main-cf"}, "edge": TWO_TUNNELS["edge"]}
    i = two_tunnels(raw, path="^/hook$")
    live = {"main-cf": [("web.example.com", "http://proxy:80")], "edge": [("alias.example.com", "http://edge-proxy:80")]}
    f = run_net_check(i, state, tmp_path, show=lambda _: _show(live))
    assert [(x.code, x.subject) for x in f] == [("tunnel-path", "alias.example.com"), ("tunnel-wrong", "web.example.com")]


def test_compare_dns_only_names_in_the_configured_zone_need_overrides(inv):
    doc = {"entries": [{"name": "a.lab.example.internal", "component": "a"}, {"name": "b.lab.example.internal", "component": "b"},
                       {"name": "legacy.example.internal", "component": "l"}, {"name": "git.example.internal", "component": "git"}]}
    f = compare_dns(doc, {"a.lab.example.internal", "z.lab.example.internal", "lab.example.internal"}, inv.dns)
    assert [(x.code, x.subject) for x in f] == [("dns-missing", "b.lab.example.internal"), ("dns-extra", "z.lab.example.internal")]
    assert compare_dns({"entries": [{"name": "a.lab.example.internal", "component": "a"}]}, {"a.lab.example.internal"}, inv.dns) == []
    other = inv.dns.model_copy(update={"zone": ".lab.test", "resolver": "unbound1"})
    f = compare_dns({"entries": [{"name": "a.lab.test", "component": "a"}, {"name": "a.lab.example.internal", "component": "a"}]}, set(), other)
    assert [(x.code, x.subject, x.msg) for x in f] == [("dns-missing", "a.lab.test", "catalog (a) expects a unbound1 override")]


def test_compare_tunnel_finds_missing_extra_and_service_mismatch():
    main = {"tunnel": "main", "service": "http://proxy:80"}
    doc = {"ingress": [{"hostname": "a.dev", "component": "a", **main}, {"hostname": "b.dev", "component": "b", **main},
                       {"hostname": "c.dev", "component": "c", **main}]}
    rules = [LiveRule("main", "a.dev", "http://proxy:80", None), LiveRule("main", "b.dev", "http://other:1", None),
             LiveRule("main", "z.dev", "http://proxy:80", None), LiveRule("main", None, "http_status:404", None)]
    f = compare_tunnel(doc, rules)
    assert sorted((x.code, x.subject) for x in f) == [
        ("tunnel-extra", "z.dev"), ("tunnel-missing", "c.dev"), ("tunnel-service", "b.dev")]
    assert compare_tunnel({"ingress": doc["ingress"][:1]}, rules[:1]) == []


def test_dns_v1_excludes_public_hostnames_but_keeps_dormant(raw):
    from fehrist.contract import dns_doc
    raw["services"][0]["url"] = "https://web.example.com"
    assert dns_doc(pub(raw))["entries"] == []  # a public hostname belongs to tunnel.v1
    raw["services"][0]["url"] = "https://web.example.internal"
    raw["services"][0]["status"] = "dormant"
    assert [e["name"] for e in dns_doc(pub(raw))["entries"]] == ["web.example.internal"]
    raw["services"][0]["status"] = "retired"
    assert dns_doc(pub(raw))["entries"] == []


def test_dns_v1_one_entry_per_name_first_claimant(raw):
    from fehrist.contract import dns_doc
    raw["services"][0]["url"] = "https://shared.example.internal"
    raw["services"][1]["url"] = "https://shared.example.internal:9001"
    doc = dns_doc(Inventory.model_validate(raw))
    assert doc["entries"] == [{"name": "shared.example.internal", "component": "db", "target_host": "node1", "exposure": "loopback"}]


def test_url_host_claimed_with_conflicting_target_is_invalid(raw):
    raw["services"][0]["url"] = "https://shared.example.internal"
    raw["services"][1]["url"] = "https://shared.example.internal"
    raw["services"][1]["host"] = "vm-web"
    assert any("claimed with different target hosts" in p for p in problems(Inventory.model_validate(raw)))
