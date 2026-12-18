data "oci_core_services" "portal" {
  count = local.create_network ? 1 : 0

  lifecycle {
    postcondition {
      condition = length([
        for service in self.services : service if endswith(service.cidr_block, "-services-in-oracle-services-network")
      ]) == 1
      error_message = "The selected region must offer the All Services in Oracle Services Network service gateway label."
    }
  }
}

locals {
  portal_service = local.create_network ? one([
    for service in data.oci_core_services.portal[0].services : service
    if endswith(service.cidr_block, "-services-in-oracle-services-network")
  ]) : null
}

resource "oci_core_vcn" "portal" {
  count          = local.create_network ? 1 : 0
  compartment_id = var.compartment_ocid
  cidr_blocks    = [var.vcn_cidr]
  display_name   = "dragen-portal-vcn"
  dns_label      = "dragenportal"
}

resource "oci_core_nat_gateway" "portal" {
  count          = local.create_network ? 1 : 0
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.portal[count.index].id
  display_name   = "dragen-portal-nat"
}

resource "oci_core_service_gateway" "portal" {
  count          = local.create_network ? 1 : 0
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.portal[count.index].id
  display_name   = "dragen-portal-service-gateway"

  services {
    service_id = local.portal_service.id
  }
}

resource "oci_core_route_table" "portal" {
  count          = local.create_network ? 1 : 0
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.portal[count.index].id
  display_name   = "dragen-portal-private-routes"

  route_rules {
    description       = "Private access to regional OCI services"
    destination       = local.portal_service.cidr_block
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.portal[count.index].id
  }

  route_rules {
    description       = "Outbound public HTTPS and DNS"
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_nat_gateway.portal[count.index].id
  }
}

resource "oci_core_security_list" "portal" {
  count          = local.create_network ? 1 : 0
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.portal[count.index].id
  display_name   = "dragen-portal-private-egress"

  egress_security_rules {
    description      = "HTTPS to package repositories, OCI, Illumina, and Let's Encrypt"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "6"
    stateless        = false

    tcp_options {
      min = 443
      max = 443
    }
  }

  egress_security_rules {
    description      = "Public DNS over UDP for ACME validation"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "17"
    stateless        = false

    udp_options {
      min = 53
      max = 53
    }
  }

  egress_security_rules {
    description      = "Public DNS over TCP for ACME validation"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    protocol         = "6"
    stateless        = false

    tcp_options {
      min = 53
      max = 53
    }
  }

  dynamic "egress_security_rules" {
    for_each = var.enable_bastion_ssh ? [var.private_subnet_cidr] : []

    content {
      description      = "Allow the Bastion to initiate administrator SSH within the dedicated subnet"
      destination      = egress_security_rules.value
      destination_type = "CIDR_BLOCK"
      protocol         = "6"
      stateless        = false

      tcp_options {
        min = 22
        max = 22
      }
    }
  }
}

resource "oci_core_subnet" "portal" {
  count                      = local.create_network ? 1 : 0
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.portal[count.index].id
  cidr_block                 = var.private_subnet_cidr
  display_name               = "dragen-portal-private"
  dns_label                  = "portal"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.portal[count.index].id
  security_list_ids          = [oci_core_security_list.portal[count.index].id]

  lifecycle {
    precondition {
      # A subnet fits when it uses a longer or equal prefix and shares the VCN's network address at the VCN prefix length.
      condition = try(
        tonumber(split("/", var.private_subnet_cidr)[1]) >= tonumber(split("/", var.vcn_cidr)[1]) &&
        cidrhost("${cidrhost(var.private_subnet_cidr, 0)}/${split("/", var.vcn_cidr)[1]}", 0) == cidrhost(var.vcn_cidr, 0),
        false
      )
      error_message = "The private subnet CIDR must be contained in the new VCN CIDR."
    }
  }
}

resource "oci_bastion_bastion" "portal" {
  count                        = local.create_network ? 1 : 0
  compartment_id               = var.compartment_ocid
  target_subnet_id             = oci_core_subnet.portal[count.index].id
  bastion_type                 = "standard"
  name                         = "dragenportal"
  client_cidr_block_allow_list = sort(tolist(var.bastion_client_cidrs))
  max_session_ttl_in_seconds   = 10800

  lifecycle {
    precondition {
      condition     = length(var.bastion_client_cidrs) >= 1 && length(var.bastion_client_cidrs) <= 20
      error_message = "Provide 1 to 20 approved IPv4 client ranges for the new Bastion."
    }
  }
}
