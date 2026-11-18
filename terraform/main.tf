# Plain HCL, no provider. Reads fehrist's published contract (../rendered/*.v1.json and ../rendered/tunnel.v2.json).
# Consumers pin it: source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
terraform {
  required_version = ">= 1.2"
}

locals {
  dns    = jsondecode(file("${path.module}/../rendered/dns.v1.json"))
  tunnel = jsondecode(file("${path.module}/../rendered/tunnel.v1.json"))

  # tunnel.v2 carries every tunnel's rules; tunnel.v1 holds only the default tunnel's path-less rules.
  tunnel_v2 = jsondecode(file("${path.module}/../rendered/tunnel.v2.json"))
}

output "dns_entries" {
  description = "Internal DNS names of non-retired components with a URL, keyed by name."
  value = tomap({
    for e in local.dns.entries : e.name => {
      component   = e.component
      target_host = e.target_host
      exposure    = e.exposure
    }
  })
  precondition {
    condition     = local.dns.schema_version == 1
    error_message = "dns.v1.json: expected schema_version 1, got ${local.dns.schema_version}."
  }
}

output "public_hostnames" {
  description = "Public (tunnel) hostnames of non-retired public components on every tunnel, keyed by hostname."
  value = tomap({
    for r in local.tunnel_v2.ingress : r.hostname => { component = r.component }
  })
  precondition {
    condition     = local.tunnel_v2.schema_version == 2
    error_message = "tunnel.v2.json: expected schema_version 2, got ${local.tunnel_v2.schema_version}."
  }
}

output "tunnel_rules" {
  description = "Ingress rules per defined tunnel (an empty map for one with no rules): hostname => { service, path }. path is null when the whole host is exposed."
  # An object, not tomap(): an empty tunnel's rules and another tunnel's rules are different types and cannot share a map.
  value = {
    for t in local.tunnel_v2.tunnels : t => {
      for r in local.tunnel_v2.ingress : r.hostname => {
        service = r.service
        path    = try(r.path, null)
      } if r.tunnel == t
    }
  }
  precondition {
    condition     = local.tunnel_v2.schema_version == 2
    error_message = "tunnel.v2.json: expected schema_version 2, got ${local.tunnel_v2.schema_version}."
  }
}

output "tunnel_ingress" {
  description = "Ingress service URL per public hostname of the default tunnel (tunnel.v1: no path-restricted rules). Use tunnel_rules for other tunnels."
  value       = tomap({ for r in local.tunnel.ingress : r.hostname => r.service })
  precondition {
    condition     = local.tunnel.schema_version == 1
    error_message = "tunnel.v1.json: expected schema_version 1, got ${local.tunnel.schema_version}."
  }
}
