# Minimal consumer. A real one uses the git source with ?ref=<tag> instead of "..".
module "fehrist" {
  source = "../"
}

output "dns_entries" {
  value = module.fehrist.dns_entries
}

output "tunnel_rules" {
  value = module.fehrist.tunnel_rules
}

output "tunnel_ingress" {
  value = module.fehrist.tunnel_ingress
}
