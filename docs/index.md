---
title: Keeping a homelab inventory honest
---

# Keeping a homelab inventory honest

A homelab starts as one machine and a compose file. A year later it is a hypervisor, a few VMs, a database server
that four services share, two Cloudflare tunnels, and a backup job whose include list was written in a hurry. At that
point nobody can answer simple questions from memory. Which volumes would you miss if the disk died? Which services
can the internet reach, and who decided that? Is the container still running on the old VM, or did it move?

fehrist is the tool I wrote to answer those questions on my own network. It is a YAML catalog in git, a small CLI
that validates and renders it, and a check that compares the catalog with what is running. This page describes the
ideas behind it, because they matter more than the code. The code is at
[github.com/aarajh/fehrist](https://github.com/aarajh/fehrist) under Apache-2.0.

## Store only what nothing else owns

The first version of any inventory copies everything: image tags, ports, environment variables, disk sizes. All of
those already live somewhere, in a compose file, in Terraform, or on the disk itself. A second copy is wrong the day
someone edits the first one, and nobody notices because nothing reads the copy.

So the catalog holds only facts that have no other home. Those are which system a container belongs to, who owns
it, how it is exposed, and how much each piece of its data matters. Everything else is either measured at runtime or
read from the file that owns it.

A component looks like this:

```yaml
apiVersion: fehrist/v1
kind: Component
metadata:
  name: wiki
  description: Household wiki
spec:
  type: service
  lifecycle: production
  owner: alice
  system: home
  fehrist:
    host: node1
    kind: compose
    source: services/wiki/docker-compose.yml
    exposure: tailnet
    data:
    - name: uploads
      kind: volume
      ref: wiki_uploads
      tier: T2
```

Every data item gets a tier from T1 (irreplaceable) to T5 (not backed up), and the tiers carry the retention policy.
Deciding a tier is a one-line edit made when the service is added, which is the only time anyone remembers what the
data is.

Putting a service on the internet takes an annotation that names who approved it and when. `validate` refuses a
public component without one. That turns exposure into a recorded decision instead of a side effect of a Traefik
label.

## One parser, versioned outputs

The catalog would become a second source of truth if every script parsed it in its own way. fehrist avoids that
with a rule: only fehrist reads `catalog-info.yaml`. Everything else reads the files that `fehrist render all`
writes, such as `backup-lists.v1.json`, `dns.v1.json` and `tunnel.v2.json`, or calls the CLI.

The rendered files are a contract. Each one carries a `schema_version` that matches its name, and a file never
changes shape after it ships. When the tunnel rules needed a path and a tunnel name per rule, fehrist added
`tunnel.v2.json` and kept writing `tunnel.v1.json` for the reader that had not moved. A reader that ignored the new
fields would have routed traffic it should not have, so the old file lists only the rules it can represent safely.

On my network the rendered files feed:

- the offsite backup job, which takes its item list from `backup-lists.v1.json`,
- 2 Terraform roots, which build the resolver's host overrides and the Cloudflare tunnel ingress from the bundled
  module,
- a deploy drift check, which reads the containers and source paths it should compare from `drift-targets.v1.json`,
- the services table in the server's README, which `fehrist render readme` refreshes.

The rule is enforced, not just written down. `fehrist check --consumers` searches the script directories for
anything that opens the catalog directly and reports it as drift.

## Checking against the hosts

An inventory that nobody verifies decays at the rate the network changes. `fehrist check` compares the catalog with
the live hosts every day. It lists containers and volumes through Docker contexts, VMs through Proxmox, databases
through Postgres, the resolver's overrides through Terraform state, and the tunnel's live rules through
`terraform show`. It only reads, and it reports one line per difference. A source it cannot reach becomes an
`unreadable` finding instead of a guess.

The result goes to Prometheus as a single number, the count of findings. Zero means the catalog matches the hosts.

The first full run on my network reported 404 findings. Most of them were noise that taught me what the check had to
understand. CI jobs leave per-checkout build caches as Docker volumes, so the config gained `cache_volumes`, a list
of name patterns the check skips and nothing backs up. Test suites start throwaway containers, which carry the
`org.testcontainers` label and are now ignored. The rest were real. There were volumes left behind by services I had
removed, backup directories that no catalog entry claimed, a tunnel I had stopped on purpose that the catalog still
called live, and a browser container that only runs when something needs it. Each finding ended as either a catalog
edit or a rule in the engine, and the count is now 0.

## Who keeps it current

My server is run day to day by Claude Code sessions, with me approving anything risky. Agents are good at making
changes and bad at remembering to update documentation, which is the same failure people have. The standing
instruction is that a change to what runs, or where, updates the catalog in the same commit, and that a task is done
only when `fehrist check` is clean. The check is what makes the instruction enforceable. An agent that forgets the
catalog leaves a finding that the next session sees.

## Limits

fehrist is built for one operator and one site. The probes assume Docker, Proxmox, Postgres in a container, an
OPNsense resolver managed by Terraform, and Cloudflare tunnels. On another stack the catalog, `validate` and the
rendered files still work, but `check` reports the sources it cannot read as unreadable. It does not deploy
anything, hold secrets, or record versions, sizes or ports.

## Try it

```sh
uv tool install git+https://github.com/aarajh/fehrist
git clone https://github.com/aarajh/fehrist
cd fehrist/examples/homelab
fehrist validate
fehrist render table
```

The [README](https://github.com/aarajh/fehrist#readme) documents every catalog and config key.
