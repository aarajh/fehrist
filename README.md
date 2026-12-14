# fehrist

fehrist is a command-line tool and file format for keeping an inventory of what runs on your hosts, where it runs, and which backup tier each piece of data belongs to. The inventory is YAML in git, read by one small tool. It is not a service and needs no database.

fehrist stores only facts that nothing else owns. It holds no image tags, ports, environment variables or sizes, because compose files and Terraform already own those and a second copy goes stale. It holds what only you know: which system a container belongs to, who owns it, whether it may face the internet, and how much you care if its data disappears.

[Keeping a homelab inventory honest](https://aarajh.github.io/fehrist/) explains the design and what the drift check found on the network it was built for.

## Install

    uv tool install git+https://github.com/aarajh/fehrist

fehrist needs Python 3.13 or newer.

## Try it

The repository ships an example with three hosts and six components.

    git clone https://github.com/aarajh/fehrist
    cd fehrist/examples/homelab
    fehrist validate
    fehrist render table

`validate` prints `ok: 6 services`, and `render table` prints the components as a Markdown table.

The commands read `./catalog-info.yaml` and the `fehrist.yaml` beside it. Set `FEHRIST_CATALOG` or pass `-i path/to/catalog-info.yaml` to read a catalog in another directory.

A component in `catalog-info.yaml` looks like this. The part under `spec.fehrist` is what fehrist works with, and the rest names the component and says who owns it.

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

## Day to day

When something changes on a host, you edit the catalog in the same commit as the change, then normalise the file and refresh the rendered files:

    fehrist fmt
    fehrist render all
    git add catalog-info.yaml rendered/

To find out whether the catalog still matches the hosts, run `fehrist check`. It prints one line per difference and exits 1 if there are any, so it works as a scheduled job or a CI step.

The full command list:

    fehrist validate                  # schema, unique names, references that resolve
    fehrist fmt [--check]             # derive spec.lifecycle and canonicalise the file
    fehrist render all [--check]      # write rendered/ beside the catalog, or check it is current
    fehrist render backup|table|systems [--live]
    fehrist render readme [--readme FILE] [--check]
    fehrist check [--consumers]       # compare with the live hosts; exit 1 on drift

`render backup`, `render table` and `render systems` print the backup lists as JSON, the services table as Markdown, and a Markdown view per system. `--live` adds the names of the running containers to the per-system view. `render readme` replaces the text between `<!-- fehrist:services:begin -->` and `<!-- fehrist:services:end -->` in a Markdown file with the services table and the notes. `validate` and `fmt` exit 2 when the catalog is invalid.

## The catalog

`catalog-info.yaml` is a stream of YAML documents, one entity each. A System groups components. A Component is a service, and a Resource is a component whose `role` is `db`, `cache`, `vm` or `storage`. `fehrist fmt` writes the file back in a canonical form and fills in the fields it derives, so you can edit by hand and let `fmt` tidy up.

### Component keys

These go under a component's `spec.fehrist`. The first 4 are required.

- `host` is a key of `hosts` in `fehrist.yaml`.
- `kind` is `compose`, `systemd`, `vm`, `lxc` or `host`.
- `source` says where the definition lives, such as `services/wiki/docker-compose.yml` or `qm:101`.
- `exposure` is `public`, `tailnet`, `lan`, `loopback` or `none`.
- `role` classifies the component, and decides whether it is written out as a Component or a Resource.
- `aliases` lists other names the component appears under on the live host.
- `on_demand: true` marks a component that is live but not expected to be running.
- `notes` holds operational knowledge that fits nowhere else. It is rendered into `notes.v1.md`.
- `data`, `drift`, and the public keys are described in the sections below.

### Status

A component is `live`, `dormant` or `retired`. It inherits its system's status unless the annotation `<annotation_prefix>/status` overrides it. Retiring a whole system is therefore 1 edit to the system followed by `fehrist fmt`, which rewrites the derived `spec.lifecycle` of every component in it.

A system may list other systems under `spec.fehrist.dependsOn`. In the rendered views this expands to those systems' components.

### Data items

Each entry in `data` is one thing that might need a backup.

- `name` is unique within the component.
- `kind` is `volume`, `path`, `pgdb`, `vm-disk` or `dataset`.
- `ref` is the volume name, path, database name, VM ID or dataset name.
- `tier` runs from `T1` (most precious) to `T5` (no backup).
- `alias_of: service/item` marks a second path to data that another item already covers. An item sets either `tier` or `alias_of`, never both.
- `backup: via-dumps` leaves the item out of file-level backups because database dumps cover it. `backup: escrow` does the same for items kept on offline media.
- `excludes` lists paths under the item to skip.
- `offsite` says where the item lands in its tier's offsite copy.

An `offsite` block needs a `dest`, which is a relative path under the offsite base without `..`, and no 2 items may share one. It also needs a `source`, the readable path to copy from, unless the item is a `path`, in which case `source` defaults to its `ref`. `producer` names the script that writes `source` when that path is not the item's own data, such as a dump file.

### Public components

A `public` component needs the annotation `<annotation_prefix>/public-approved: <who> <YYYY-MM-DD>` and a list of `public_hostnames`, and `validate` refuses it without both. The approval annotation exists so that putting something on the internet is a recorded decision.

By default the default tunnel serves those hostnames. `tunnel` picks another tunnel from `fehrist.yaml`. `public_path` is a regex that starts with `^` and ends with `$`, and limits which paths of the hostnames the tunnel exposes. `validate` refuses lookaround and backreferences in it, because Cloudflare's matcher does not support them. `ingress: direct` says the host answers on its own public address instead, so no tunnel rule may route those hostnames.

### Drift targets

`drift` tells a deploy drift check what to expect from a component, and `render all` writes it to `drift-targets.v1.json`.

On a `compose` component, `drift.containers` lists the containers. Each has a `name`, an optional `container` (its container name, which defaults to `name`) and an optional `order`. Every container needs a `repo_root` and `source_paths`, which are the checkout it is built from and the paths whose newest commit the running image must already include. It may also name the `database` it uses, that database's `schema`, and its `alembic_dir` of migrations. A key set on `drift` itself is the default for every container, and an explicit `null` on a container clears the inherited value.

On a `systemd` component, `drift.persistent: true` marks a unit that should keep running, and `drift.expected_disabled` holds the reason a disabled unit is healthy.

## fehrist.yaml

This file holds the facts about your site, so the engine itself has none built in. Every key is required except `scan_roots`, `cache_volumes` and `consumer_excludes`, and fehrist refuses a blank value. Paths must be absolute or start with `~/`. The example in `examples/homelab/fehrist.yaml` has a comment on each key.

- `annotation_prefix` is the namespace of the annotations fehrist reads, such as `fehrist.example.com`.
- `hosts` lists every host a component or data item may name, in the order the backup list renders them. A host may have a `docker_context`, which is the `docker --context` that reaches its daemon (`local` means the default daemon), and a `proxmox: true` flag for nodes that run `vm` and `lxc` components.
- `probes.proxmox_ssh` names the Proxmox host that `check` reaches over ssh, and `probes.postgres` names the host and container whose databases it lists.
- `dns.zone` is the internal zone, starting with a dot. `dns.resolver` is the resolver's name in findings, and `dns.state` is the Terraform state file that lists its host overrides.
- `tunnels` defines each tunnel with an `ingress_service` URL, plus a `cloudflare_name` when its name in Cloudflare differs from its key. `default_tunnel` names the one that takes every hostname that names no other, and `tunnel_state_dir` is the Terraform root that holds the live tunnel configuration.
- `scan_host` is the host `check` runs on. `services_dir` holds one `<name>/docker-compose.yml` per compose component, and every child of a directory in `scan_roots` must belong to some catalogued component.
- `consumer_roots` are the trees `check --consumers` searches for scripts that read the catalog directly, and `consumer_excludes` lists trees inside them that may, such as a checkout of fehrist. `readme` is the file whose marked block `render readme` refreshes.
- `cache_volumes` holds anchored regexes for toolchain cache volumes, which `check` skips and nothing backs up.
- `anonymous_volumes_tier` is the tier for volumes that no component names.
- `tiers` defines `T1` to `T5`, described next.

### Tiers

Each tier has a `desc` and retention counts (`daily`, `weekly`, `monthly`). `backup: false` marks a tier that is not backed up, and `db_dumps: daily` marks one whose databases are also dumped every day.

A tier may also describe its offsite copy in an `offsite` block. fehrist checks it and copies it into `backup-lists.v1.json` beside the tier's items, but never runs the copy itself.

- `remote` is the rclone remote the copy is written to, and `base` is an optional path on it that holds every destination.
- `root_folder_id` pins the remote to a folder, for backends that address folders by ID.
- `backend`, `scope`, `schedule` and `keep_deleted_days` describe the copy for whoever reads the list.
- `unit` and `script` name what runs it, and `keys` says where its keys live, such as a password-manager item name.

## The render contract

Other tools should read `rendered/` or call the CLI instead of parsing the catalog. `fehrist render all` writes these files:

- `backup-lists.v1.json` has the items of each tier per host, their sources, and each tier's offsite block.
- `systems.v1.json` has each system with its components and their data items.
- `dns.v1.json` has one entry per internal hostname, taken from the URL in each component's `metadata.links`.
- `tunnel.v1.json` and `tunnel.v2.json` have the tunnel ingress rules.
- `drift-targets.v1.json` has the drift targets described above.
- `services.v1.md` and `notes.v1.md` have the services table and the notes.

Each JSON file carries a `schema_version` that matches its file name, and a file named `*.vN.*` never changes shape. When a shape has to change, fehrist adds a new version and keeps writing the old one for readers that have not moved. `tunnel.v2.json` is an example. It lists every tunnel and gives each rule its tunnel and optional path, while `tunnel.v1.json` lists only the default tunnel's rules without a path, because a reader that ignores those fields would route them wrongly.

`fehrist check --consumers` lists scripts under `consumer_roots` that read the catalog directly instead of the rendered files.

## Terraform module

`terraform/` is a module with no provider. It reads `rendered/dns.v1.json`, `tunnel.v1.json` and `tunnel.v2.json`, and outputs `dns_entries`, `public_hostnames`, `tunnel_ingress` and `tunnel_rules`. It fails the plan when a file's `schema_version` is not one it understands. Pin it to a tag:

    module "fehrist" {
      source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
    }

The module reads the rendered files next to it, so a consumer vendors them with the checkout or runs `fehrist render all` first.

## How check works

`fehrist check` only reads. It never starts, stops or changes anything. It ignores containers labelled `org.testcontainers`, because their test run removes them, and volumes that match `cache_volumes`.

It needs these sources to be reachable:

- For every host with a `docker_context`, it runs `docker ps -a` and `docker volume ls` with that context.
- It runs `ssh -o BatchMode=yes <proxmox_ssh> sudo qm list`, so that host needs key login and passwordless `sudo qm`.
- It runs `psql` inside the Postgres container through `docker exec`, as that container's `POSTGRES_USER`.
- It lists `scan_roots` and `services_dir` on the machine it runs on.
- It reads the DNS state file as JSON and runs `terraform show -json` in `tunnel_state_dir`.

A source it cannot read becomes an `unreadable` or `tunnel-unknown` finding, never a guess. The other finding codes are `uncatalogued`, `missing`, `not-running`, `retired-present`, `mounted-by-live`, `no-tier`, `duplicate-path`, `alias-mismatch`, `dns-missing`, `dns-extra`, `tunnel-missing`, `tunnel-extra`, `tunnel-wrong`, `tunnel-service`, `tunnel-path` and `direct-read`.

## Limits

The DNS comparison understands Terraform state with `opnsense_unbound_host_override` resources, and the tunnel comparison understands Cloudflare's `cloudflare_zero_trust_tunnel_cloudflared_config` resources. The probes assume Docker, Proxmox and Postgres in a container. On another stack you can still use the catalog, `validate` and the rendered files, but `check` reports those sources as unreadable.

fehrist does not deploy anything, hold secrets, or record sizes, versions or ports.

## Development and license

    uv run --locked pytest -q
    uv run --locked ruff check src tests
    uv run --locked mypy --strict src

The Terraform module tests need `terraform` on your `PATH` and skip without it. fehrist is licensed under Apache-2.0; see `LICENSE`.
