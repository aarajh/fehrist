# fehrist Terraform module

A module with no provider. It reads the files that `fehrist render all` writes to `rendered/` and exposes them as outputs, so a Terraform root can create DNS records and tunnel ingress rules from the inventory instead of keeping its own list.

    module "fehrist" {
      source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
    }

The module opens `../rendered/*.json` relative to itself, so the rendered files must sit next to the `terraform/` directory it was fetched with. Pin a tag, and run `fehrist render all` before you plan if you consume a working copy.

## Outputs

- `dns_entries`: the internal names of non-retired components that have a URL, as a map from name to `component`, `target_host` and `exposure`. Public hostnames are not in it.
- `public_hostnames`: the hostnames of non-retired public components, as a map from hostname to `component`.
- `tunnel_ingress`: the service URL per public hostname, from `tunnel.v1.json`.

Each output fails the plan when its source file carries a `schema_version` the module does not know, which is 1 for both `dns.v1.json` and `tunnel.v1.json`. `example/` is a minimal consumer that the tests apply against synthetic files.
