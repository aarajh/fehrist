# Plain HCL, no provider. Reads fehrist's published contract (../rendered/*.v1.json).
# Consumers pin it: source = "github.com/aarajh/fehrist//terraform?ref=<tag>"
terraform {
  required_version = ">= 1.2"
}

locals {
  dns    = jsondecode(file("${path.module}/../rendered/dns.v1.json"))
  tunnel = jsondecode(file("${path.module}/../rendered/tunnel.v1.json"))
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
  description = "Public (tunnel) hostnames of non-retired public components, keyed by hostname."
  value = tomap({
    for r in local.tunnel.ingress : r.hostname => { component = r.component }
  })
  precondition {
    condition     = local.tunnel.schema_version == 1
    error_message = "tunnel.v1.json: expected schema_version 1, got ${local.tunnel.schema_version}."
  }
}

output "tunnel_ingress" {
  description = "Ingress service URL per public hostname."
  value       = tomap({ for r in local.tunnel.ingress : r.hostname => r.service })
  precondition {
    condition     = local.tunnel.schema_version == 1
    error_message = "tunnel.v1.json: expected schema_version 1, got ${local.tunnel.schema_version}."
  }
}
