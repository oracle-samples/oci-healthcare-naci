data "oci_core_subnet" "selected" {
  count     = local.create_network ? 0 : 1
  subnet_id = var.subnet_ocid

  lifecycle {
    precondition {
      condition     = trimspace(var.subnet_ocid) != ""
      error_message = "Select an existing private subnet."
    }

    postcondition {
      condition     = var.vcn_ocid == "" || self.vcn_id == var.vcn_ocid
      error_message = "The selected subnet must belong to the selected VCN."
    }

    postcondition {
      condition     = self.prohibit_public_ip_on_vnic || self.prohibit_internet_ingress
      error_message = "Select a private subnet that prohibits public IP assignment to VNICs."
    }

    postcondition {
      condition     = coalesce(self.availability_domain, var.availability_domain) == var.availability_domain
      error_message = "Use a regional subnet or a subnet in the selected availability domain."
    }
  }
}

resource "oci_core_network_security_group" "portal" {
  compartment_id = var.compartment_ocid
  vcn_id         = local.portal_vcn_id
  display_name   = "dragen-portal-https"
}

resource "oci_core_network_security_group_security_rule" "https" {
  for_each                  = local.create_network ? toset([]) : var.approved_https_cidrs
  network_security_group_id = oci_core_network_security_group.portal.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = each.value
  source_type               = "CIDR_BLOCK"

  tcp_options {
    destination_port_range {
      min = 443
      max = 443
    }
  }
}

resource "oci_core_network_security_group_security_rule" "bastion_https" {
  count                     = local.create_network ? 1 : 0
  network_security_group_id = oci_core_network_security_group.portal.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.bastion_https_cidr
  source_type               = "CIDR_BLOCK"

  tcp_options {
    destination_port_range {
      min = 443
      max = 443
    }
  }
}

resource "oci_core_network_security_group_security_rule" "bastion_ssh" {
  count                     = var.enable_bastion_ssh ? 1 : 0
  network_security_group_id = oci_core_network_security_group.portal.id
  direction                 = "INGRESS"
  protocol                  = "6"
  source                    = local.create_network ? local.bastion_https_cidr : var.bastion_ssh_source_cidr
  source_type               = "CIDR_BLOCK"
  stateless                 = false

  tcp_options {
    destination_port_range {
      min = 22
      max = 22
    }
  }

  lifecycle {
    precondition {
      condition     = local.operator_public_key != ""
      error_message = "Provide an administrator SSH public key when Bastion SSH is enabled."
    }
    precondition {
      condition     = local.create_network || var.bastion_ssh_source_cidr != ""
      error_message = "Provide the existing Bastion's private endpoint IPv4 /32 for administrator SSH."
    }
  }
}

resource "oci_core_volume" "work" {
  availability_domain = var.availability_domain
  compartment_id      = var.compartment_ocid
  display_name        = "dragen-portal-work"
  size_in_gbs         = var.work_volume_size_gb
  vpus_per_gb         = var.work_volume_vpus_per_gb
}

locals {
  create_network     = var.network_mode == "create"
  portal_vcn_id      = local.create_network ? oci_core_vcn.portal[0].id : data.oci_core_subnet.selected[0].vcn_id
  portal_subnet_id   = local.create_network ? oci_core_subnet.portal[0].id : data.oci_core_subnet.selected[0].id
  bastion_https_cidr = local.create_network ? "${oci_bastion_bastion.portal[0].private_endpoint_ip_address}/32" : null
  portal_https_cidrs = local.create_network ? [local.bastion_https_cidr] : sort(tolist(var.approved_https_cidrs))
  bootstrap_tag_set  = var.bootstrap_tag_namespace != "" && var.bootstrap_tag_key != "" && trimspace(var.bootstrap_tag_value) != ""
  bootstrap_tag = var.bootstrap_identity_mode == "tag" && local.bootstrap_tag_set ? {
    "${var.bootstrap_tag_namespace}.${var.bootstrap_tag_key}" = var.bootstrap_tag_value
  } : {}

  work_device = "/dev/oracleoci/oraclevdb"
  portal_configuration = {
    mode            = "oci"
    hostname        = var.portal_hostname
    state_dir       = "/work/dragen-portal"
    default_threads = min(64, var.ocpus * 2)
    max_threads     = min(64, var.ocpus * 2)
    oci = {
      region                   = var.region
      namespace                = var.object_storage_namespace
      input_bucket             = var.input_bucket
      results_bucket           = var.results_bucket
      data_source              = var.data_source
      input_prefix             = var.input_prefix
      fss_root                 = "/mnt/dragen-input"
      vault_secret_ocid        = var.vault_secret_ocid
      fastq1                   = var.fastq1
      fastq2                   = var.fastq2
      reference_archive        = var.reference_archive
      fastq1_sha256            = "0b8578457bd4f0a0503b5f3cbafff58da84ea32cc07c7caa3c553f152ac0686e"
      fastq2_sha256            = "726b987b13e05c245d373a2dc6cad64b6104bd756e6ed60e6b9052b72e0965c0"
      reference_archive_sha256 = "4f5d1dbc8c4c934d15ef3d415d545c832d7fd9f3a1fbb7d83e4b14f90becbd93"
      bic_limit                = 10
    }
  }

  stack_configuration = {
    portal          = local.portal_configuration
    artifact_bucket = var.artifact_bucket
    artifacts       = jsondecode(var.artifact_manifest_json)
    fss_export      = var.fss_export
    work = {
      compartment_ocid = var.compartment_ocid
      volume_ocid      = oci_core_volume.work.id
      device           = local.work_device
      size_gb          = var.work_volume_size_gb
    }
  }

  cloud_config = {
    write_files = [
      {
        path        = "/etc/dragen-portal/stack.json"
        permissions = "0600"
        encoding    = "b64"
        content     = base64encode(jsonencode(local.stack_configuration))
      },
      {
        path        = "/etc/dragen-portal/acme.env"
        permissions = "0600"
        encoding    = "b64"
        content = base64encode(join("\n", [
          "OCI_AUTH_TYPE=instance_principal",
          "OCI_COMPARTMENT_OCID=${var.dns_compartment_ocid}",
          "OCI_REGION=${var.region}",
          "OCI_PROPAGATION_TIMEOUT=900",
          "ACME_DNS_RESOLVER=${var.acme_dns_resolver}",
          "ACME_EMAIL=${var.acme_email}",
          "PORTAL_HOSTNAME=${var.portal_hostname}",
          ""
        ]))
      },
      {
        path        = "/etc/dragen-portal/Caddyfile"
        permissions = "0644"
        encoding    = "b64"
        content = base64encode(templatefile("${path.module}/guest/Caddyfile.tftpl", {
          hostname = var.portal_hostname
          cidrs    = join(" ", local.portal_https_cidrs)
        }))
      },
      {
        path        = "/usr/local/sbin/dragen-portal-bootstrap"
        permissions = "0700"
        encoding    = "b64"
        content     = filebase64("${path.module}/guest/bootstrap.sh")
      },
      {
        path        = "/usr/local/lib/dragen-portal-bootstrap.py"
        permissions = "0600"
        encoding    = "b64"
        content     = filebase64("${path.module}/guest/bootstrap.py")
      },
      {
        path        = "/etc/systemd/system/dragen-portal-bootstrap.service"
        permissions = "0644"
        encoding    = "b64"
        content     = filebase64("${path.module}/guest/bootstrap.service")
      },
      {
        path        = "/usr/local/sbin/dragen-portal-certificate"
        permissions = "0700"
        encoding    = "b64"
        content     = filebase64("${path.module}/guest/certificate.sh")
      },
    ]
    runcmd = [
      ["systemctl", "daemon-reload"],
      ["systemctl", "enable", "--now", "--no-block", "dragen-portal-bootstrap.service"],
    ]
  }

  operator_public_key = trimspace(var.operator_ssh_public_key)
  metadata = merge({
    user_data = base64gzip("#cloud-config\n${yamlencode(local.cloud_config)}")
  }, local.operator_public_key == "" ? {} : { ssh_authorized_keys = local.operator_public_key })
}

resource "oci_core_instance" "worker" {
  availability_domain                 = var.availability_domain
  compartment_id                      = var.compartment_ocid
  shape                               = var.shape
  display_name                        = "dragen-portal"
  defined_tags                        = merge(var.instance_defined_tags, local.bootstrap_tag)
  metadata                            = local.metadata
  is_pv_encryption_in_transit_enabled = true

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_gb
  }

  create_vnic_details {
    subnet_id        = local.portal_subnet_id
    assign_public_ip = false
    nsg_ids          = [oci_core_network_security_group.portal.id]
  }

  source_details {
    source_id               = local.portal_image_id
    source_type             = "image"
    boot_volume_size_in_gbs = 100
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }

  launch_options {
    # OCI requires the network type when launch options are supplied.
    network_type                        = var.shape == "VM.Standard.E6.Ax.Flex" ? "ACCELERATEDPV" : "PARAVIRTUALIZED"
    is_consistent_volume_naming_enabled = true
    is_pv_encryption_in_transit_enabled = true
  }

  lifecycle {
    # OCI sets the create-only field at launch and uses launch_options for updates.
    ignore_changes = [is_pv_encryption_in_transit_enabled]

    precondition {
      condition     = var.bootstrap_identity_mode == "compartment" || local.bootstrap_tag_set
      error_message = "Tag-based bootstrap IAM requires the existing tag namespace, key and exact value from your dynamic group rule."
    }
    precondition {
      condition     = local.create_network || length(var.approved_https_cidrs) > 0
      error_message = "Provide at least one approved HTTPS source CIDR for an existing network."
    }

    precondition {
      condition     = !local.create_network || var.data_source == "object"
      error_message = "Use Object Storage with a new isolated network. Select an existing routed VCN for File Storage."
    }
    precondition {
      condition     = var.data_source == "object" ? trimspace(var.input_bucket) != "" : var.fss_export != ""
      error_message = "Provide input_bucket for object input or fss_export for FSS input."
    }
    precondition {
      condition     = var.results_bucket != var.artifact_bucket && var.results_bucket != var.input_bucket
      error_message = "Use a dedicated results bucket to keep its write permissions separate from inputs and installers."
    }
    precondition {
      condition     = length(jsonencode(local.metadata)) <= 32000
      error_message = "Compressed cloud-init exceeds the OCI 32,000-byte metadata limit."
    }
  }
}

resource "oci_core_volume_attachment" "work" {
  attachment_type                     = "paravirtualized"
  instance_id                         = oci_core_instance.worker.id
  volume_id                           = oci_core_volume.work.id
  device                              = local.work_device
  is_pv_encryption_in_transit_enabled = true
}

resource "oci_dns_rrset" "portal" {
  count           = var.private_dns_zone_ocid == "" ? 0 : 1
  zone_name_or_id = var.private_dns_zone_ocid
  domain          = var.portal_hostname
  rtype           = "A"

  items {
    domain = var.portal_hostname
    rtype  = "A"
    rdata  = oci_core_instance.worker.private_ip
    ttl    = 300
  }
}
