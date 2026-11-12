# fehrist

fehrist is a command-line tool and file format for keeping an inventory of what runs on your hosts, where it runs, and which backup tier each piece of data belongs to. The inventory is YAML in git, read by one small tool. It is not a service and needs no database.

fehrist stores only facts that nothing else owns. It holds no image tags, ports, environment variables or sizes, because compose files and Terraform already own those and a second copy goes stale. It holds what only you know: which system a container belongs to, who owns it, whether it may face the internet, and how much you care if its data disappears.

## Install

    uv tool install git+https://github.com/aarajh/fehrist

fehrist needs Python 3.13 or newer.

## Running it

The commands read `./catalog-info.yaml` and the `fehrist.yaml` beside it. Set `FEHRIST_CATALOG` or pass `-i path/to/catalog-info.yaml` to read another catalog from any directory.

## The catalog

`catalog-info.yaml` holds the entities, one YAML document each. A System groups components. A Component is a service, and a Resource is a component whose `role` is `db`, `cache`, `vm` or `storage`. Everything fehrist adds sits under `spec.fehrist`, so the standard entity fields keep their meaning.

A component's `spec.fehrist` takes these keys. `host` names a key of `hosts` in `fehrist.yaml`, and `kind` is `compose`, `systemd`, `vm`, `lxc` or `host`. `source` says where the definition lives, such as `services/wiki/docker-compose.yml` or `qm:101`. `exposure` is `public`, `tailnet`, `lan`, `loopback` or `none`. Optional keys are `role`, `aliases` (other names it appears under live), `on_demand` (live but not expected to run) and `data`.

Each `data` item has a `name`, a `kind` (`volume`, `path`, `pgdb`, `vm-disk` or `dataset`), a `ref` and a `tier` from `T1` (most precious) to `T5` (no backup). `backup: via-dumps` leaves an item out of file-level backups because database dumps cover it. `alias_of: service/item` marks a second path to the same data and `excludes` lists paths to skip.

Status is `live`, `dormant` or `retired`. A component inherits its system's status unless the annotation `<annotation_prefix>/status` overrides it, so retiring a system is one edit followed by `fehrist fmt`, which rewrites the derived `spec.lifecycle` fields.

## fehrist.yaml

Every key below is required except `scan_roots`, and fehrist refuses a blank value. Paths must be absolute or start with `~/`.

- `annotation_prefix`: the namespace of the annotations fehrist reads, such as `fehrist.example.com`.
- `hosts`: every host a component or data item may name, in the order the backup list renders them. A host has an optional `docker_context` (the `docker --context` that reaches its daemon, or `local` for the default one) and a `proxmox` flag for nodes that host `vm` and `lxc` components.
- `probes`: `proxmox_ssh` names the Proxmox host `check` reaches over ssh, and `postgres` names the host and container whose databases it lists.
- `scan_host`, `services_dir`, `scan_roots`: the host `check` runs on, the directory with one `<name>/docker-compose.yml` per compose component, and the directories whose children `check` expects to find catalogued.
- `consumer_roots`: the trees `check --consumers` searches for scripts that read the catalog directly.
- `tiers` and `anonymous_volumes_tier`: `T1` to `T5`, each with a `desc`, retention counts (`daily`, `weekly`, `monthly`), `backup: false` for no backup, and `db_dumps: daily` for tiers that also dump databases.

## Commands

    fehrist validate                  # schema, unique names, references that resolve
    fehrist fmt [--check]             # derive spec.lifecycle and canonicalise the file
    fehrist render all [--check]      # write rendered/ beside the catalog, or check it is current
    fehrist render backup|table|systems [--live]
    fehrist check [--consumers]       # compare with the live hosts; exit 1 on drift

`render backup`, `render table` and `render systems` print the backup lists as JSON, the services table as Markdown and a Markdown view per system. `--live` adds the names of the running containers to the last one.

`validate` and `fmt` exit 2 when the catalog is invalid.

## The render contract

Other tools should read `rendered/` or call the CLI instead of parsing the catalog. `fehrist render all` writes `backup-lists.v1.json`, `systems.v1.json`, `dns.v1.json` and `services.v1.md`. Each JSON file carries a `schema_version` that matches its file name.

A file named `*.vN.*` is never edited in shape. When a shape has to change, fehrist adds a new version and keeps the old file for readers that have not moved. `fehrist check --consumers` lists scripts under `consumer_roots` that read the catalog directly.


## How check works

`fehrist check` compares the catalog with the live hosts and prints one line per difference, then the count. It exits 1 when it finds any. It only reads: it never starts, stops or changes anything.

It needs several things to be reachable. For every host with a `docker_context` it runs `docker ps -a` and `docker volume ls` with that context. It runs `ssh -o BatchMode=yes <proxmox_ssh> sudo qm list`, so that host needs key login and passwordless `sudo qm`. It runs `psql` inside the configured Postgres container through `docker exec`, using the `POSTGRES_USER` variable of that container. It lists the `scan_roots` and `services_dir` on the machine it runs on.

A source it cannot read becomes an `unreadable` finding, never a guess. The other finding codes are `uncatalogued`, `missing`, `not-running`, `retired-present`, `mounted-by-live`, `no-tier`, `duplicate-path`, `alias-mismatch` and `direct-read`.

## Limits

The probes assume Docker, Proxmox and Postgres in a container. For another stack you can still use the catalog, `validate` and the rendered files, but `check` will report those sources as unreadable.

fehrist does not deploy anything, hold secrets, or record sizes, versions or ports.

## Development and license

    uv run pytest -q
    uvx ruff check src tests
    uvx --with pydantic --with pyyaml --with types-PyYAML mypy --strict src

Apache-2.0, see `LICENSE`.
