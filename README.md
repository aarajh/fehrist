# fehrist

fehrist is a command-line tool and file format for keeping an inventory of what runs on your hosts, where it runs, and which backup tier each piece of data belongs to. The inventory is YAML in git, read by one small tool. It is not a service and needs no database.

fehrist stores only facts that nothing else owns. It holds no image tags, ports, environment variables or sizes, because compose files and Terraform already own those and a second copy goes stale. It holds what only you know: which system a container belongs to, who owns it, whether it may face the internet, and how much you care if its data disappears.

## Install

    uv tool install git+https://github.com/aarajh/fehrist

fehrist needs Python 3.13 or newer.

## Try it

The repository ships an example with three hosts and six components.

    git clone https://github.com/aarajh/fehrist
    cd fehrist/examples/homelab
    fehrist validate
    fehrist render all --check

`validate` prints `ok: 6 services`, and `render all --check` prints nothing and exits 0 because `rendered/` is current. `fehrist render table` prints the components as a Markdown table.

The commands read `./catalog-info.yaml` and the `fehrist.yaml` beside it. Set `FEHRIST_CATALOG` or pass `-i path/to/catalog-info.yaml` to read another catalog from any directory.

## The catalog

`catalog-info.yaml` holds the entities, one YAML document each. A System groups components. A Component is a service, and a Resource is a component whose `role` is `db`, `cache`, `vm` or `storage`. Everything fehrist adds sits under `spec.fehrist`, so the standard entity fields keep their meaning.

A component's `spec.fehrist` takes these keys. `host` names a key of `hosts` in `fehrist.yaml`, and `kind` is `compose`, `systemd`, `vm`, `lxc` or `host`. `source` says where the definition lives, such as `services/wiki/docker-compose.yml` or `qm:101`. `exposure` is `public`, `tailnet`, `lan`, `loopback` or `none`. Optional keys are `role`, `aliases` (other names it appears under live), `on_demand` (live but not expected to run), `notes` (operational knowledge that fits nowhere else), `drift` and `data`.

Each `data` item has a `name`, a `kind` (`volume`, `path`, `pgdb`, `vm-disk` or `dataset`), a `ref` and a `tier` from `T1` (most precious) to `T5` (no backup). `backup: via-dumps` leaves an item out of file-level backups because database dumps cover it, and `backup: escrow` does the same for items kept on offline media. `alias_of: service/item` marks a second path to the same data, `excludes` lists paths to skip, and `offsite` says where the item lands in its tier's offsite copy.

An item's `offsite` block needs a `dest`, a relative path without `..` under the offsite base, and no two items may share one. It also needs a `source`, the readable path to copy from, unless the item is a `path`, in which case `source` defaults to its `ref`. `producer` names a script that writes `source` when that path is not the item's own data.

`drift` tells a deploy drift check what to expect for a component, and `render all` writes it to `drift-targets.v1.json`. On a `compose` component, `drift.containers` lists containers, each with a `name`, an optional `container` (its container name, which defaults to `name`) and an optional `order`. Every container needs a `repo_root` and `source_paths`, the checkout it is built from and the paths whose newest commit the running image must already include. It may also name the `database` it uses, that database's `schema` and its `alembic_dir` of migrations. Set any of these keys on `drift` itself to give every container a default, and write an explicit `null` on a container to clear an inherited value. On a `systemd` component, `drift.persistent: true` marks the unit as one that should keep running, and `drift.expected_disabled` holds the reason a disabled unit is healthy.

Status is `live`, `dormant` or `retired`. A component inherits its system's status unless the annotation `<annotation_prefix>/status` overrides it, so retiring a system is one edit followed by `fehrist fmt`, which rewrites the derived `spec.lifecycle` fields. A system may also list other systems under `spec.fehrist.dependsOn`, which expands to those systems' components in the rendered views.

A `public` component needs the annotation `<annotation_prefix>/public-approved: <who> <YYYY-MM-DD>` and a list of `public_hostnames`, and `validate` refuses it without both. By default a tunnel serves those hostnames. `tunnel` picks one of the tunnels defined in `fehrist.yaml`, and `public_path` is a regex that starts with `^` and ends with `$` and limits which paths of the hostnames the tunnel exposes. `validate` refuses lookaround and backreferences in it because Cloudflare's matcher does not support them. `ingress: direct` says the host answers on its own public address, so no tunnel rule may route those hostnames.

## fehrist.yaml

Every key below is required except `scan_roots` and `cache_volumes`, and fehrist refuses a blank value. Paths must be absolute or start with `~/`.

- `annotation_prefix`: the namespace of the annotations fehrist reads, such as `fehrist.example.com`.
- `hosts`: every host a component or data item may name, in the order the backup list renders them. A host has an optional `docker_context` (the `docker --context` that reaches its daemon, or `local` for the default one) and a `proxmox` flag for nodes that host `vm` and `lxc` components.
- `probes`: `proxmox_ssh` names the Proxmox host `check` reaches over ssh, and `postgres` names the host and container whose databases it lists.
- `dns`: `zone` (starting with a dot), `resolver` (its name in findings) and `state` (the Terraform state file that lists the resolver's host overrides).
- `tunnels`, `default_tunnel` and `tunnel_state_dir`: each tunnel has an `ingress_service` URL and an optional `cloudflare_name` for when its name in Cloudflare differs from its key. `tunnel_state_dir` is the Terraform root that holds the live tunnel configuration.
- `scan_host`, `services_dir`, `scan_roots`: the host `check` runs on, the directory with one `<name>/docker-compose.yml` per compose component, and the directories whose children `check` expects to find catalogued.
- `consumer_roots` and `readme`: the trees `check --consumers` searches, and the file whose marked block `render readme` refreshes. The optional `consumer_excludes` lists trees inside those roots that may read the files, such as a checkout of fehrist itself.
- `tiers` and `anonymous_volumes_tier`: `T1` to `T5`, each with a `desc`, retention counts (`daily`, `weekly`, `monthly`), `backup: false` for no backup, and `db_dumps: daily` for tiers that also dump databases. A tier may carry an `offsite` block that describes its offsite copy: `remote` (the rclone remote it is written to), `backend`, `scope`, `schedule`, `unit` and `script` (what runs it), `keep_deleted_days` and `keys` (where the keys live, such as a password-manager item name). `base` is an optional path under the remote that holds all destinations, and `root_folder_id` pins the remote to a folder for backends that address folders by ID. fehrist checks these and copies them into the `offsite` key of `backup-lists.v1.json` beside the tier's items and sources. It never runs the copy.
- `cache_volumes`: anchored regexes for toolchain cache volumes that `check` skips and nothing backs up.

## Commands

    fehrist validate                  # schema, unique names, references that resolve
    fehrist fmt [--check]             # derive spec.lifecycle and canonicalise the file
    fehrist render all [--check]      # write rendered/ beside the catalog, or check it is current
    fehrist render backup|table|systems [--live]
    fehrist render readme [--readme FILE] [--check]
    fehrist check [--consumers]       # compare with the live hosts; exit 1 on drift

`render backup`, `render table` and `render systems` print the backup lists as JSON, the services table as Markdown and a Markdown view per system. `--live` adds the names of the running containers to the last one.

`validate` and `fmt` exit 2 when the catalog is invalid. `render readme` replaces the text between `<!-- fehrist:services:begin -->` and `<!-- fehrist:services:end -->` in a Markdown file with the services table and the notes.

## The render contract

Other tools should read `rendered/` or call the CLI instead of parsing the catalog. `fehrist render all` writes `backup-lists.v1.json`, `systems.v1.json`, `dns.v1.json`, `tunnel.v1.json`, `tunnel.v2.json`, `drift-targets.v1.json`, `services.v1.md` and `notes.v1.md`. Each JSON file carries a `schema_version` that matches its file name.

`drift-targets.v1.json` is for a deploy drift check. `container_services` lists each container with its `name`, `container`, `repo_root`, `source_paths`, `schema`, `alembic_dir` and `database`, sorted by `order` and then name. `persistent_systemd` lists the sources of the units that should keep running, and `expected_disabled` maps the source of each unit that is expected to be disabled to the reason.

A file named `*.vN.*` is never edited in shape. When a shape has to change, fehrist adds a new version and keeps the old file for readers that have not moved. `tunnel.v2.json` is the example: it lists every tunnel and gives each rule its tunnel and optional path, while `tunnel.v1.json` keeps listing only the default tunnel's rules that have no path, because a reader that ignores those fields would misroute them. `fehrist check --consumers` lists scripts under `consumer_roots` that read the catalog directly.

## Terraform module

`terraform/` is a module with no provider. It reads `rendered/dns.v1.json`, `tunnel.v1.json` and `tunnel.v2.json` and outputs `dns_entries`, `public_hostnames`, `tunnel_ingress` and `tunnel_rules`. It fails the plan when a file's `schema_version` is not the one it understands. Pin it to a tag:

    module "fehrist" {
      source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
    }

The module reads the rendered files next to it, so a consumer vendors them with the checkout or runs `fehrist render all` first.

## How check works

`fehrist check` compares the catalog with the live hosts and prints one line per difference, then the count. It exits 1 when it finds any. It only reads: it never starts, stops or changes anything. It ignores containers that carry the label `org.testcontainers`, because their test run removes them, and volumes that match `cache_volumes`.

It needs several things to be reachable. For every host with a `docker_context` it runs `docker ps -a` and `docker volume ls` with that context. It runs `ssh -o BatchMode=yes <proxmox_ssh> sudo qm list`, so that host needs key login and passwordless `sudo qm`. It runs `psql` inside the configured Postgres container through `docker exec`, using the `POSTGRES_USER` variable of that container. It lists the `scan_roots` and `services_dir` on the machine it runs on. It reads the DNS state file as JSON, and it runs `terraform show -json` in `tunnel_state_dir`.

A source it cannot read becomes an `unreadable` or `tunnel-unknown` finding, never a guess. The other finding codes are `uncatalogued`, `missing`, `not-running`, `retired-present`, `mounted-by-live`, `no-tier`, `duplicate-path`, `alias-mismatch`, `dns-missing`, `dns-extra`, `tunnel-missing`, `tunnel-extra`, `tunnel-wrong`, `tunnel-service`, `tunnel-path` and `direct-read`.

## Limits

The DNS comparison understands Terraform state with `opnsense_unbound_host_override` resources, and the tunnel comparison understands Cloudflare's `cloudflare_zero_trust_tunnel_cloudflared_config` resources. The probes assume Docker, Proxmox and Postgres in a container. For another stack you can still use the catalog, `validate` and the rendered files, but `check` will report those sources as unreadable.

fehrist does not deploy anything, hold secrets, or record sizes, versions or ports.

## Development and license

    uv run --locked pytest -q
    uv run --locked ruff check src tests
    uv run --locked mypy --strict src

The Terraform module tests need `terraform` on your `PATH` and skip without it. Apache-2.0, see `LICENSE`.
