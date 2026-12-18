# DRAGEN Software-Mode on OCI

An OCI Health and Life Sciences Solutions Engineering quickstart for evaluating Illumina DRAGEN secondary analysis on Oracle Cloud Infrastructure. Choose a compatible OCI Flex shape, deploy a private CPU-based VM, run the 35× HG002 germline workflow, and review the native DRAGEN report.

[![Deploy to Oracle Cloud](https://oci-resourcemanager-plugin.plugins.oci.oraclecloud.com/latest/deploy-to-oracle-cloud.svg)](https://cloud.oracle.com/resourcemanager/stacks/create?zipUrl=https%3A%2F%2Fgithub.com%2Foracle-samples%2Foci-healthcare-naci%2Fraw%2Fmain%2Farchitectures%2Fdragen-software-mode-on-oci%2Freleases%2Fv0.3.0%2Fresource-manager-stack.zip)

[Stack ZIP](releases/v0.3.0/resource-manager-stack.zip) · [Stack checksum](releases/v0.3.0/resource-manager-stack.zip.sha256) · [Portal bundle](releases/v0.3.0/portal.tar.gz) · [Portal checksum](releases/v0.3.0/portal.tar.gz.sha256)

The button opens the **Create stack** form in OCI Resource Manager with the Terraform ZIP selected. You supply your tenancy settings and review the Plan before provisioning. You start the licensed sample run after the VM and portal are ready. [Deploy button documentation](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/deploybutton.htm)

## Why use this quickstart

Genomics teams can use the same pinned sample, reference, and workflow to evaluate DRAGEN software mode with their own OCI networking, storage, and compute sizing. Terraform makes the infrastructure repeatable, and the portal gives researchers a view of the run logs, history, and outputs. The sample is designed for an evaluation in one tenancy on a single VM. The stack uses `--sw-mode` on x86-64 CPU compute. [Illumina DRAGEN Software Mode](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/software-mode)

The pilot completed the licensed 35× HG002 run on DRAGEN 4.6.2 using a private subnet and Object Storage staging to Block Volume. It verified live logs and report downloads. Select a shape and configuration that meet the software requirements and are available in your tenancy.

## Reference architecture

The diagrams use service icons from the [OCI Architecture Diagram Toolkit](https://docs.oracle.com/en-us/iaas/Content/General/Reference/graphicsfordiagrams.htm).

### Installation

![Resource Manager deploys a DRAGEN VM in a private subnet of an existing or stack-created VCN. An encrypted Block Volume attaches to the VM, an artifact bucket supplies software, and OCI DNS supports certificate validation.](images/dragen-installation.png)

Resource Manager provisions a private Compute VM with an attached encrypted Block Volume. At startup, the VM retrieves and verifies the software from your private artifact bucket, installs DRAGEN and the portal, and uses OCI DNS to validate the portal hostname for its HTTPS certificate. Choose the Compute shape and sizing when configuring the stack. [Deployment artifacts](terraform/DEPLOYMENT.md#prepare-the-deployment-artifacts)

Reuse your VCN and private subnet or let the stack create both. The new-network option includes a route table with a NAT Gateway for public outbound dependencies and a Service Gateway for regional OCI services. In an existing network, your approved routes and security rules provide that access. The default storage is a 100 GB boot volume and a 1,024 GB encrypted XFS work volume at 60 VPUs/GB. [Network configuration](terraform/DEPLOYMENT.md#choose-a-network) · [OCI Block Volume performance](https://docs.oracle.com/en-us/iaas/Content/Block/Concepts/blockvolumeperformance.htm)

### Research run

![The researcher uses the HTTPS portal through private access. DRAGEN stages HG002 reads and the hg38 reference onto Block Volume, retrieves its license key from OCI Vault, contacts Illumina BioInsight, and exports the report and QC ZIP to a private results bucket.](images/dragen-runtime.png)

1. The researcher submits the 35× HG002 run in the HTTPS portal over an approved private network or OCI Bastion.
2. The worker stages and verifies the paired reads and hg38 reference from Object Storage or read-only File Storage onto the attached Block Volume. It retrieves the API key from OCI Vault and checks the metering estimate with Illumina BioInsight before running DRAGEN in software mode. [Illumina licensing and metering](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/licensing/api_key_licensing)
3. The portal shows the run's progress and gives the researcher access to the native HTML report and QC ZIP. The worker also exports those files to a private results bucket. Run history and the BAM and VCF outputs are stored on the work volume. Access to the portal's run history and downloads is shared across users on the approved network.

### First access through OCI Bastion

![Two port-forwarding sessions target the VM's private IP. The portal forwards local port 18443 to TCP 443, and optional administrator SSH forwards local port 12222 to TCP 22. Both sessions reach the VM through the Bastion private endpoint.](images/dragen-bastion.png)

For a Bastion-based evaluation, copy `portal_private_ip` and `portal_url` from the stack outputs after Apply. Use the Bastion identified by `portal_bastion_ocid` in a stack-created network, or choose an existing Bastion that reaches the VM. Create one SSH port-forwarding session per target port and run each copied SSH command in its own terminal. [Create a port-forwarding session](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/create-session-port-forwarding.htm)

| Session | Example local listener | VM target | Purpose |
| --- | --- | --- | --- |
| Portal HTTPS | `127.0.0.1:18443` | `portal_private_ip` on TCP 443 | Verify and use the portal. Keep the hostname from `portal_url` for HTTPS certificate validation. [Portal tunnel](terraform/DEPLOYMENT.md#verify-through-oci-bastion) |
| Administrator SSH | `127.0.0.1:12222` | `portal_private_ip` on TCP 22 | Inspect the VM when **Allow private administrator SSH through Bastion** is enabled. [Administrator tunnel](terraform/DEPLOYMENT.md#open-the-administrator-shell-through-bastion) |

The Bastion client allowlist uses your workstation network's public egress CIDR. The VM's network security group allows the Bastion private endpoint `/32` on the selected ports. With the stack-created network, the VM and that endpoint share a private subnet. In an existing VCN, check that the Bastion subnet's routing and egress rules reach the VM on each target port. [Bastion network access](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/connectingtosessions.htm)

## Before you deploy

| Prepare | What you need |
| --- | --- |
| OCI tenancy and capacity | A region, availability domain, workload compartment, and permissions and service limits for the selected VM and volumes. Leave the image selection blank to resolve a compatible Oracle Linux 8.10 x86-64 image. [OCI compute shapes](https://docs.oracle.com/en-us/iaas/Content/Compute/References/computeshapes.htm) |
| Private network and HTTPS | An existing routed private subnet, or a stack-created VCN, subnet, gateways, and Bastion. Supply a hostname in a public authoritative OCI DNS zone, an ACME email, and approved portal access ranges. Set **OCI public DNS zone compartment** to the compartment that owns the authoritative public zone. It can differ from the VM's compartment. The VM requires outbound access to OCI APIs, package repositories, public DNS, Let's Encrypt, and the Illumina licensing endpoint. [Network and DNS setup](terraform/DEPLOYMENT.md#choose-a-network) |
| OCI IAM | A deployer identity for Resource Manager and an instance-principal dynamic group that will match the VM at launch. Scope the VM's policies to its attachment, buckets, Vault secret, and DNS challenge record. [Example policies](terraform/DEPLOYMENT.md#instance-principal-permissions) |
| Illumina BYOL | Access to the DRAGEN 4.6.2 EL8 software-mode x86-64 RPM, the DRAGEN Output Reports 4.5.4 RPM, and a DRAGEN-scoped BioInsight API key with credits. Store the key as an OCI Vault secret and enter its OCID in the stack. [Software-mode downloads](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/software-mode#download-and-install) · [BioInsight licensing](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/licensing/api_key_licensing) |
| Private storage | An artifact bucket, a separate results bucket, and a sample-input bucket or an existing routed File Storage export. Select Object Storage for inputs when creating a VCN with the stack. [OCI Object Storage](https://docs.oracle.com/en-us/iaas/Content/Object/Concepts/objectstorageoverview.htm) |

OCI infrastructure charges and Illumina BioInsight charges are separate. Review your account terms and the job's licensing estimate before authorizing a run. [OCI pricing](https://www.oracle.com/cloud/price-list/) · [Illumina metering](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/software-mode#licensing)

## Deploy and run the sample

### 1. Stage the sample data and reference

Download and verify the three pinned files below, about 86.6 GiB combined. For Object Storage, upload them under a prefix such as `hg002-35x/` and enter `hg002-35x` in **Optional input object prefix**. Use the exact filenames below in the stack, or enter each path relative to your prefix. For File Storage, place the same files in the selected read-only export. The worker verifies their SHA-256 values again on the work volume. [NIST dataset record](https://data.nist.gov/od/id/mds2-2336) · [Illumina DRAGEN product files](https://support.illumina.com/sequencing/sequencing_software/dragen-bio-it-platform/product_files.html)

| Download | SHA-256 |
| --- | --- |
| [HG002.novaseq.pcr-free.35x.R1.fastq.gz](https://data.nist.gov/od/ds/ark:/88434/mds2-2336/input_fastqs/HG002.novaseq.pcr-free.35x.R1.fastq.gz) | `0b8578457bd4f0a0503b5f3cbafff58da84ea32cc07c7caa3c553f152ac0686e` |
| [HG002.novaseq.pcr-free.35x.R2.fastq.gz](https://data.nist.gov/od/ds/ark:/88434/mds2-2336/input_fastqs/HG002.novaseq.pcr-free.35x.R2.fastq.gz) | `726b987b13e05c245d373a2dc6cad64b6104bd756e6ed60e6b9052b72e0965c0` |
| [hg38-alt_masked.cnv.graph.hla.methyl_cg.rna-12-r6.0-1.tar.gz](https://webdata.illumina.com/downloads/software/dragen/resource-files/4.5/hash-tables/hg38-alt_masked.cnv.graph.hla.methyl_cg.rna-12-r6.0-1.tar.gz) | `4f5d1dbc8c4c934d15ef3d415d545c832d7fd9f3a1fbb7d83e4b14f90becbd93` |

Before Apply, verify each full object name in your input bucket. For example, if R1 is stored at `hg002-35x/reads/HG002.novaseq.pcr-free.35x.R1.fastq.gz`, set **Optional input object prefix** to `hg002-35x` and the R1 path to `reads/HG002.novaseq.pcr-free.35x.R1.fastq.gz`. Use the same prefix-plus-relative-path rule for R2 and the reference archive.

### 2. Stage the five deployment artifacts

Upload the files below to your private artifact bucket. In **Deployment artifact manifest JSON**, enter each object's full name including its prefix, plus the SHA-256 of the exact uploaded file. Use `sha256sum FILE` on Linux or `shasum -a 256 FILE` on macOS. [Manifest example](terraform/terraform.tfvars.example) · [Artifact staging details](terraform/DEPLOYMENT.md#prepare-the-deployment-artifacts)

| Manifest entry | File |
| --- | --- |
| `portal` | `portal.tar.gz` from the release above. Use its matching checksum sidecar. |
| `dragen_rpm` | DRAGEN 4.6.2 EL8 x86-64 software-mode RPM from your Illumina account. |
| `reports_rpm` | Illumina DRAGEN Output Reports 4.5.4 RPM for the full report. |
| `caddy` | Standalone Linux amd64 `caddy` executable. Hash the extracted executable. [Caddy releases](https://github.com/caddyserver/caddy/releases) |
| `lego` | Standalone Linux amd64 `lego` executable with the `oraclecloud` DNS provider. Hash the extracted executable. [lego releases](https://github.com/go-acme/lego/releases) |

### 3. Create the stack, review Plan, and Apply

1. Sign in to the OCI Console and select the region where you will deploy. Select **Deploy to Oracle Cloud** above. You can also upload the [stack ZIP](releases/v0.3.0/resource-manager-stack.zip) from **Developer Services → Resource Manager → Stacks → Create stack**.
2. Configure the workload compartment and availability domain, network, compute and storage, Vault secret, DNS and HTTPS, and artifact and input settings. Select a compatible shape and size from the stack's compute settings. Enable administrator SSH through Bastion if you need an operator shell. [Stack configuration guide](terraform/DEPLOYMENT.md)
3. On **Review**, clear **Run apply**, then select **Create**. Run a **Plan** and review the proposed resources, region, network rules, and VM and volume sizes. Apply the reviewed plan. [Plan jobs](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-plan.htm) · [Apply jobs](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-apply.htm)

### 4. Verify the portal and run HG002

1. After Apply, check the guest bootstrap status, attached work volume, and HTTPS response. Open the `portal_url` output from an approved private network, or forward TCP 443 through OCI Bastion to `portal_private_ip` and preserve the hostname for TLS. [Verify the guest and HTTPS](terraform/DEPLOYMENT.md#check-the-guest-after-an-approved-deployment) · [Bastion verification](terraform/DEPLOYMENT.md#verify-through-oci-bastion)
2. In **New run**, confirm **HG002 · 35×** and **Germline small variants**. Use the default thread count shown for your deployment, or enter a value in the supported range. Enter a label, authorize BioInsight credit usage, and choose **Start run**. The worker stages the files and starts analysis when the licensing estimate is within the configured limit.
3. Follow the logs and elapsed time in **Run activity**. When the run completes, choose **Open report** for the native DRAGEN HTML or **Download results ZIP** for the report and QC evidence. The worker exports those downloads to the private results bucket. BAM and VCF files are held on the work volume. Use **Run history** to revisit the run.

Before destroying the stack, export any results and intermediate files you want to retain. Destroy removes stack-owned infrastructure, including its work volume. [OCI Resource Manager Destroy](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-destroy.htm)

## Build and try the local demo

From this architecture directory, use Python 3.11 or later. The demo uses synthetic logs and outputs and consumes zero Illumina credits.

```bash
python3 -m unittest discover -s tests -v
python3 build_bundle.py
python3 -m portal.demo
```

Open [the local demo](http://127.0.0.1:8080). The build writes `resource-manager-stack.zip`, `portal.tar.gz`, and their SHA-256 sidecars to `dist/`.

## More information

- [DRAGEN Software Mode requirements and tuning](https://help.connected.illumina.com/dragen/dragen-v4.6/reference/software-mode) · [Illumina DRAGEN product files](https://support.illumina.com/sequencing/sequencing_software/dragen-bio-it-platform/product_files.html)
- [Resource Manager Terraform configuration](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Concepts/terraformconfigresourcemanager.htm) · [Instance principals](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm) · [OCI Vault](https://docs.oracle.com/en-us/iaas/Content/KeyManagement/Concepts/keyoverview.htm)
- [Contributing](../../CONTRIBUTING.md) · [Security reporting](../../SECURITY.md) · [Repository license](../../LICENSE.txt)
