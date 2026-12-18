output "portal_url" {
  description = "Portal address after private DNS resolves and cloud-init completes certificate issuance."
  value       = "https://${var.portal_hostname}"
}

output "portal_private_ip" {
  description = "Target for the private DNS A record."
  value       = oci_core_instance.worker.private_ip
}

output "portal_vcn_ocid" {
  value = local.portal_vcn_id
}

output "portal_subnet_ocid" {
  value = local.portal_subnet_id
}

output "portal_image_ocid" {
  value = local.portal_image_id
}

output "portal_bastion_ocid" {
  description = "Create a TCP 443 port-forwarding session on this Bastion when using a new VCN."
  value       = local.create_network ? oci_bastion_bastion.portal[0].id : null
}

output "instance_ocid" {
  value = oci_core_instance.worker.id
}

output "work_volume_ocid" {
  value = oci_core_volume.work.id
}
