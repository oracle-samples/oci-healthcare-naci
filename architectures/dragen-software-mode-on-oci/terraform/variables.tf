variable "region" {
  type        = string
  description = "OCI region containing the subnet, artifacts, input and results buckets."

  validation {
    condition     = can(regex("^[a-z]{2,4}(-[a-z0-9]+)+-[0-9]+$", var.region))
    error_message = "Select Deployment region in the stack form or pass an OCI region identifier such as us-ashburn-1 to Terraform CLI."
  }
}

variable "compartment_ocid" {
  type        = string
  description = "Compartment for the instance, NSG and new work volume."
}

variable "availability_domain" {
  type        = string
  description = "Availability domain in which to launch the instance and work volume."
}

variable "network_mode" {
  type        = string
  description = "Select an existing private subnet or create a VCN, private subnet and Bastion."
  default     = "existing"

  validation {
    condition     = contains(["existing", "create"], var.network_mode)
    error_message = "Choose existing or create."
  }
}

variable "vcn_compartment_ocid" {
  type        = string
  description = "Compartment of the existing VCN, used by the Resource Manager picker."
  default     = ""
}

variable "vcn_ocid" {
  type        = string
  description = "Optional existing VCN identifier for checking the selected subnet."
  default     = ""
}

variable "subnet_compartment_ocid" {
  type        = string
  description = "Legacy optional input retained for saved stack variables. Subnet lookup uses the subnet OCID."
  default     = ""
}

variable "subnet_ocid" {
  type        = string
  description = "Existing private subnet with access to Object Storage, OCI APIs and required outbound HTTPS."
  default     = ""
}

variable "vcn_cidr" {
  type        = string
  description = "IPv4 CIDR block for a new VCN. Use an allocation suitable for the tenancy."
  default     = "10.90.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.vcn_cidr))
    error_message = "Enter an IPv4 VCN CIDR such as 10.90.0.0/16."
  }
}

variable "private_subnet_cidr" {
  type        = string
  description = "IPv4 CIDR block for the new regional private subnet within the VCN."
  default     = "10.90.1.0/24"

  validation {
    condition     = can(cidrnetmask(var.private_subnet_cidr))
    error_message = "Enter an IPv4 private subnet CIDR such as 10.90.1.0/24."
  }
}

variable "bastion_client_cidrs" {
  type        = set(string)
  description = "Approved client egress ranges for SSH to the Bastion in a new VCN."
  default     = []

  validation {
    condition     = alltrue([for cidr in var.bastion_client_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 8, false)])
    error_message = "Enter one approved Bastion client IPv4 CIDR per entry with a /8 to /32 prefix. For a single approved IP, append /32."
  }
}

variable "enable_bastion_ssh" {
  type        = bool
  description = "Allow administrator SSH to the private VM from one Bastion private endpoint."
  default     = false
  nullable    = false
}

variable "bastion_ssh_source_cidr" {
  type        = string
  description = "Existing Bastion private endpoint IPv4 address with /32. A stack-created Bastion supplies its own endpoint."
  default     = ""
  nullable    = false

  validation {
    condition     = var.bastion_ssh_source_cidr == "" || (can(cidrnetmask(var.bastion_ssh_source_cidr)) && endswith(var.bastion_ssh_source_cidr, "/32"))
    error_message = "Enter the Bastion private endpoint as a single IPv4 /32."
  }
}

variable "image_ocid" {
  type        = string
  description = "Optional Oracle Linux 8.8+ x86_64 image OCID. Leave blank to select a compatible Oracle Linux 8.10 platform image."
  default     = ""
}

variable "bootstrap_identity_mode" {
  type        = string
  description = "Use an existing instance-principal dynamic group that matches this workload compartment or the defined tag supplied below."
  default     = "compartment"
  nullable    = false

  validation {
    condition     = contains(["compartment", "tag"], var.bootstrap_identity_mode)
    error_message = "Choose compartment or tag to match the prepared bootstrap dynamic group."
  }
}

variable "bootstrap_tag_namespace" {
  type        = string
  description = "Existing defined tag namespace for tag-based bootstrap IAM."
  default     = ""
  nullable    = false

  validation {
    condition     = var.bootstrap_tag_namespace == "" || (can(regex("^[!-~]{1,100}$", var.bootstrap_tag_namespace)) && !strcontains(var.bootstrap_tag_namespace, "."))
    error_message = "Enter an existing tag namespace of up to 100 printable ASCII characters without spaces or periods."
  }
}

variable "bootstrap_tag_key" {
  type        = string
  description = "Existing defined tag key for tag-based bootstrap IAM."
  default     = ""
  nullable    = false

  validation {
    condition     = var.bootstrap_tag_key == "" || (can(regex("^[!-~]{1,100}$", var.bootstrap_tag_key)) && !strcontains(var.bootstrap_tag_key, "."))
    error_message = "Enter an existing tag key of up to 100 printable ASCII characters without spaces or periods."
  }
}

variable "bootstrap_tag_value" {
  type        = string
  description = "Exact defined tag value required by the bootstrap dynamic group's matching rule."
  default     = ""
  nullable    = false
}

variable "instance_defined_tags" {
  type        = map(string)
  description = "Additional defined tags for CLI deployments. In tag mode the explicit bootstrap tag takes precedence."
  default     = {}
}

variable "operator_ssh_public_key" {
  type        = string
  description = "Optional single-line OpenSSH public key for private administrator access."
  default     = ""
  nullable    = false

  validation {
    condition     = can(regex("^(?:(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))[ \t]+[A-Za-z0-9+/]+={0,2}([ \t]+[^\r\n]+)?)?$", trimspace(var.operator_ssh_public_key)))
    error_message = "Upload or paste one OpenSSH public key, or leave the field blank."
  }
}

variable "shape" {
  type        = string
  description = "An x86 standard flex shape that the tenancy and selected image support."
  default     = "VM.Standard.E5.Flex"

  validation {
    condition     = can(regex("^VM[.]Standard[.]E(3|4|5|6|6[.]Ax)[.]Flex$", var.shape))
    error_message = "Use one of the AMD E3, E4, E5, E6 or E6.Ax Standard Flex shapes."
  }
}

variable "ocpus" {
  type        = number
  description = "Number of allocated OCPUs. Review shape limits and current availability before applying."
  default     = 32

  validation {
    condition     = var.ocpus >= 8 && floor(var.ocpus) == var.ocpus
    error_message = "Specify a whole OCPU allocation of at least 8."
  }
}

variable "memory_gb" {
  type        = number
  description = "RAM allocation in GB. Additional memory headroom is checked on the VM."
  default     = 256

  validation {
    condition     = var.memory_gb >= 128 && floor(var.memory_gb) == var.memory_gb
    error_message = "Specify a whole RAM allocation of at least 128 GB."
  }
}

variable "work_volume_size_gb" {
  type        = number
  description = "Size of the new, dedicated XFS work volume in GB."
  default     = 1024

  validation {
    condition     = var.work_volume_size_gb >= 512 && floor(var.work_volume_size_gb) == var.work_volume_size_gb
    error_message = "Specify a work volume of at least 512 GB."
  }
}

variable "work_volume_vpus_per_gb" {
  type        = number
  description = "Configured performance units per GB. The validated deployment used 60."
  default     = 60

  validation {
    condition     = var.work_volume_vpus_per_gb >= 0 && var.work_volume_vpus_per_gb <= 120 && var.work_volume_vpus_per_gb % 10 == 0
    error_message = "Choose a multiple of 10 from 0 through 120."
  }
}

variable "portal_hostname" {
  type        = string
  description = "Lowercase public-domain hostname with a private A record visible on the approved client networks."

  validation {
    condition     = length(var.portal_hostname) <= 253 && can(regex("^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?[.])+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$", var.portal_hostname))
    error_message = "Use a lowercase, fully qualified DNS hostname without a scheme, port, or trailing dot."
  }
}

variable "private_dns_zone_ocid" {
  type        = string
  description = "Optional existing OCI private DNS zone OCID where the stack may create a new dedicated portal A record."
  default     = ""

  validation {
    condition     = var.private_dns_zone_ocid == "" || can(regex("^ocid1[.]dns-zone[.][A-Za-z0-9.-]+$", var.private_dns_zone_ocid))
    error_message = "Supply an existing OCI private DNS zone OCID or leave this blank to create the A record separately."
  }
}

variable "approved_https_cidrs" {
  type        = set(string)
  description = "Approved IPv4 sources for HTTPS in existing network mode. These users share run and result access."
  default     = []

  validation {
    condition     = alltrue([for cidr in var.approved_https_cidrs : can(cidrnetmask(cidr)) && try(tonumber(split("/", cidr)[1]) >= 8, false)])
    error_message = "Enter one approved HTTPS source IPv4 CIDR per entry with a /8 to /32 prefix. For a single approved IP, append /32."
  }
}

variable "acme_email" {
  type        = string
  description = "Operator email for the Let's Encrypt account."

  validation {
    condition     = can(regex("^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,}$", var.acme_email))
    error_message = "Supply a valid email address."
  }
}

variable "dns_compartment_ocid" {
  type        = string
  description = "Compartment containing the authoritative OCI public DNS zone for DNS-01."

  validation {
    condition     = can(regex("^ocid1[.](compartment|tenancy)[.][A-Za-z0-9.-]+$", var.dns_compartment_ocid))
    error_message = "Supply the compartment or tenancy OCID containing the public DNS zone."
  }
}

variable "acme_dns_resolver" {
  type        = string
  description = "Resolver for the public DNS view, including the port. Use a reachable resolver that sees the authoritative TXT record."
  default     = "1.1.1.1:53"

  validation {
    condition     = can(regex("^[A-Za-z0-9.-]+:[0-9]{1,5}$", var.acme_dns_resolver)) && try(tonumber(split(":", var.acme_dns_resolver)[1]) >= 1 && tonumber(split(":", var.acme_dns_resolver)[1]) <= 65535, false)
    error_message = "Use a DNS resolver in host:port format."
  }
}

variable "object_storage_namespace" {
  type        = string
  description = "Existing Object Storage namespace in the customer tenancy."
}

variable "artifact_bucket" {
  type        = string
  description = "Existing private bucket containing the deployment bundle, two approved RPM objects and two server binaries."
}

variable "artifact_manifest_json" {
  type        = string
  description = "JSON containing portal, dragen_rpm, reports_rpm, caddy and lego entries, each with object and sha256."

  validation {
    condition = try(
      toset(keys(jsondecode(var.artifact_manifest_json))) == toset(["portal", "dragen_rpm", "reports_rpm", "caddy", "lego"]) &&
      alltrue([for artifact in values(jsondecode(var.artifact_manifest_json)) :
        can(regex("^[A-Fa-f0-9]{64}$", artifact.sha256)) && trimspace(artifact.object) != ""
      ]),
      false
    )
    error_message = "Supply the five named artifact records in JSON, each with an Object Storage object name and SHA-256."
  }
}

variable "results_bucket" {
  type        = string
  description = "Existing private bucket for completed report and result packages."
}

variable "vault_secret_ocid" {
  type        = string
  description = "Existing OCI Vault secret OCID that holds a single Illumina DRAGEN API key line."

  validation {
    condition     = can(regex("^ocid1[.]vaultsecret[.][A-Za-z0-9.-]+$", var.vault_secret_ocid))
    error_message = "Supply a Vault secret OCID. Enter the key value into Vault separately."
  }
}

variable "data_source" {
  type        = string
  description = "Origin of the verified HG002 reads and hg38 archive."
  default     = "object"

  validation {
    condition     = contains(["object", "fss"], var.data_source)
    error_message = "Choose object or fss."
  }
}

variable "input_bucket" {
  type        = string
  description = "Existing private bucket containing the pinned input files when data_source is object."
  default     = ""
}

variable "input_prefix" {
  type        = string
  description = "Optional Object Storage directory-style prefix for all three data objects."
  default     = ""

  validation {
    condition     = var.input_prefix == "" || (can(regex("^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", var.input_prefix)) && !anytrue([for part in split("/", var.input_prefix) : contains([".", ".."], part)]))
    error_message = "Use a relative input prefix without leading or trailing slash."
  }
}

variable "fss_export" {
  type        = string
  description = "An existing reachable IPv4 or DNS NFS mount target and export, for example host:/export."
  default     = ""

  validation {
    condition     = var.fss_export == "" || can(regex("^[A-Za-z0-9.-]+:/(?:[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)?$", var.fss_export))
    error_message = "Use an existing FSS endpoint in host:/export format."
  }
}

variable "fastq1" {
  type        = string
  description = "R1 object or path relative to the selected input source."
  default     = "HG002.novaseq.pcr-free.35x.R1.fastq.gz"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", var.fastq1)) && !anytrue([for part in split("/", var.fastq1) : contains([".", ".."], part)])
    error_message = "Supply a relative R1 path without traversal components."
  }
}

variable "fastq2" {
  type        = string
  description = "R2 object or path relative to the selected input source."
  default     = "HG002.novaseq.pcr-free.35x.R2.fastq.gz"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", var.fastq2)) && !anytrue([for part in split("/", var.fastq2) : contains([".", ".."], part)])
    error_message = "Supply a relative R2 path without traversal components."
  }
}

variable "reference_archive" {
  type        = string
  description = "Pinned Illumina hg38 archive object or path relative to the selected input source."
  default     = "hg38-alt_masked.cnv.graph.hla.methyl_cg.rna-12-r6.0-1.tar.gz"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*$", var.reference_archive)) && !anytrue([for part in split("/", var.reference_archive) : contains([".", ".."], part)])
    error_message = "Supply a relative reference path without traversal components."
  }
}
