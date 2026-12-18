mock_provider "oci" {
  mock_data "oci_core_subnet" {
    defaults = {
      vcn_id                     = "ocid1.vcn.oc1.iad.test"
      availability_domain        = ""
      prohibit_public_ip_on_vnic = true
    }
  }
  mock_data "oci_core_services" {
    defaults = {
      services = [{
        cidr_block = "all-iad-services-in-oracle-services-network"
        id         = "ocid1.service.oc1.iad.test"
        name       = "All IAD Services in Oracle Services Network"
      }]
    }
  }
  mock_resource "oci_bastion_bastion" {
    defaults = {
      private_endpoint_ip_address = "10.90.1.10"
    }
  }
}

variables {
  region                   = "us-ashburn-1"
  compartment_ocid         = "ocid1.compartment.oc1..test"
  availability_domain      = "TEST:US-ASHBURN-AD-1"
  image_ocid               = "ocid1.image.oc1.iad.test"
  subnet_ocid              = "ocid1.subnet.oc1.iad.test"
  approved_https_cidrs     = ["10.50.0.20/32"]
  portal_hostname          = "dragen.example.com"
  acme_email               = "ops@example.com"
  dns_compartment_ocid     = "ocid1.compartment.oc1..test"
  object_storage_namespace = "examplenamespace"
  artifact_bucket          = "private-test-artifacts"
  input_bucket             = "private-test-inputs"
  results_bucket           = "private-test-results"
  vault_secret_ocid        = "ocid1.vaultsecret.oc1.iad.test"
  artifact_manifest_json = jsonencode({
    for name in ["portal", "dragen_rpm", "reports_rpm", "caddy", "lego"] :
    name => { object = name, sha256 = sha256(name) }
  })
}

run "tagged_vm_launch_and_private_ssh" {
  command = plan

  variables {
    bootstrap_identity_mode = "tag"
    bootstrap_tag_namespace = "TestDeployment"
    bootstrap_tag_key       = "Instance"
    bootstrap_tag_value     = "portal-test"
    enable_bastion_ssh      = true
    bastion_ssh_source_cidr = "10.50.0.20/32"
    operator_ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBD+f1dJ5HhC3NoUtHmfC0zfhpNpdystA1vGbgBGdih8 test-fixture"
  }

  assert {
    condition     = oci_core_instance.worker.defined_tags["TestDeployment.Instance"] == "portal-test"
    error_message = "The tag used for bootstrap IAM must be assigned in the VM launch configuration."
  }

  assert {
    condition     = oci_core_instance.worker.launch_options[0].is_consistent_volume_naming_enabled && oci_core_volume_attachment.work.device == "/dev/oracleoci/oraclevdb"
    error_message = "The work attachment and the instance must use consistent device naming."
  }

  assert {
    condition = (
      oci_core_network_security_group_security_rule.bastion_ssh[0].source == "10.50.0.20/32" &&
      oci_core_network_security_group_security_rule.bastion_ssh[0].tcp_options[0].destination_port_range[0].min == 22 &&
      oci_core_network_security_group_security_rule.bastion_ssh[0].tcp_options[0].destination_port_range[0].max == 22 &&
      !tobool(oci_core_instance.worker.create_vnic_details[0].assign_public_ip)
    )
    error_message = "Administrator SSH should be restricted to the approved Bastion and port on the private VM."
  }

  assert {
    condition     = contains([for file in local.cloud_config.write_files : file.path], "/etc/systemd/system/dragen-portal-bootstrap.service")
    error_message = "First boot must install the independently restartable bootstrap service."
  }
}

run "compartment_identity_and_no_ssh_by_default" {
  command = plan

  assert {
    condition     = length(local.bootstrap_tag) == 0 && length(oci_core_network_security_group_security_rule.bastion_ssh) == 0
    error_message = "Compartment-based access uses no bootstrap tag and enables no SSH ingress by default."
  }
}

run "missing_bootstrap_tag_is_rejected" {
  command = plan

  variables {
    bootstrap_identity_mode = "tag"
  }

  expect_failures = [oci_core_instance.worker]
}

run "ssh_without_public_key_is_rejected" {
  command = plan

  variables {
    enable_bastion_ssh      = true
    bastion_ssh_source_cidr = "10.50.0.20/32"
  }

  expect_failures = [oci_core_network_security_group_security_rule.bastion_ssh]
}

run "missing_existing_bastion_endpoint_is_rejected" {
  command = plan

  variables {
    enable_bastion_ssh      = true
    operator_ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBD+f1dJ5HhC3NoUtHmfC0zfhpNpdystA1vGbgBGdih8 test-fixture"
  }

  expect_failures = [oci_core_network_security_group_security_rule.bastion_ssh]
}

run "broad_ssh_cidr_is_rejected" {
  command = plan

  variables {
    bastion_ssh_source_cidr = "10.50.0.0/24"
  }

  expect_failures = [var.bastion_ssh_source_cidr]
}

run "new_vcn_ssh_uses_the_stack_bastion_endpoint" {
  command = apply

  variables {
    network_mode            = "create"
    bastion_client_cidrs    = ["203.0.113.16/32"]
    enable_bastion_ssh      = true
    operator_ssh_public_key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBD+f1dJ5HhC3NoUtHmfC0zfhpNpdystA1vGbgBGdih8 test-fixture"
  }

  assert {
    condition     = oci_core_network_security_group_security_rule.bastion_ssh[0].source == "10.90.1.10/32"
    error_message = "The newly created Bastion's private endpoint must be the sole SSH source."
  }

  assert {
    condition = anytrue([
      for rule in oci_core_security_list.portal[0].egress_security_rules :
      rule.destination == "10.90.1.0/24" && rule.protocol == "6" && !rule.stateless &&
      try(one(rule.tcp_options).min == 22 && one(rule.tcp_options).max == 22, false)
    ])
    error_message = "The dedicated Bastion subnet must allow outbound SSH to the private VM subnet when enabled."
  }
}
