# fehrist Terraform module

A module with no provider. It reads the files that `fehrist render all` writes to `rendered/` and exposes them as outputs, so a Terraform root can create DNS records and tunnel ingress rules from the inventory instead of keeping its own list.

    module "fehrist" {
      source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
    }

The module opens `../rendered/*.json` relative to itself, so the rendered files must sit next to the `terraform/` directory it was fetched with. Pin a tag, and run `fehrist render all` before you plan if you consume a working copy.

## Outputs

- `dns_entries`: the internal names of non-retired components that have a URL, as a map from name to `component`, `target_host` and `exposure`. Public hostnames are not in it.
- `public_hostnames`: the hostnames of non-retired public components on every tunnel, as a map from hostname to `component`.
- `tunnel_rules`: for every tunnel defined in `fehrist.yaml`, a map from hostname to `service` and `path`. A tunnel with no rules is still present with an empty map, and `path` is null when the whole host is exposed.
- `tunnel_ingress`: the service URL per public hostname of the default tunnel, from `tunnel.v1.json`. It leaves out rules with a path and rules for other tunnels, so use `tunnel_rules` for those.

Each output fails the plan when its source file carries a `schema_version` the module does not know: 1 for `dns.v1.json` and `tunnel.v1.json`, and 2 for `tunnel.v2.json`. `example/` is a minimal consumer that the tests apply against synthetic files.
