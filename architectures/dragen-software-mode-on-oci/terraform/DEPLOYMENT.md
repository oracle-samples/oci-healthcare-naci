# OCI deployment reference

**DRAGEN Software-Mode on OCI** provisions a private environment for testing
Illumina DRAGEN with a pinned 35× HG002 germline sample. The stack creates an
Oracle Linux VM, HTTPS network security group, and encrypted XFS Block Volume.
The defaults are E5 Flex with 32 OCPUs, 256 GB RAM, a 100 GB boot volume, and a 1,024 GB
work volume at 60 VPUs/GB. Cloud-init starts a bootstrap service that
installs the software and starts the portal. A researcher starts the
licensed workflow through the portal.
Applying the stack provisions resources and can incur OCI charges.

## Choose a network

Use the **Region** menu in the OCI Console header to select your deployment
region before opening Resource Manager. In **Configure variables**, confirm
that **Deployment region** matches the Console header. Then select the
workload compartment and **Availability domain**. The availability domain,
network and image pickers use the Console region.
[OCI Region menu](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/managingregions.htm) ·
[Resource Manager form schema](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Concepts/terraformconfigresourcemanager_topic-schema.htm)

| VCN setup | What you provide | What the stack provisions |
| --- | --- | --- |
| Existing | Select the network compartment once, then select the VCN. The subnet picker lists private subnets in that VCN and compartment. Enter the approved IPv4 source ranges that reach the portal through your network. | Portal HTTPS network security group and rule. Your network supplies routing and outbound access. |
| Create | Supply a VCN CIDR and a subnet CIDR within it. Enter the approved client egress CIDRs for OCI Bastion and use Object Storage for the input files. | VCN, regional private subnet, NAT gateway, Service Gateway, route table, security list, Bastion and portal HTTPS rule. The rule accepts TCP 443 from the Bastion private endpoint. |

Enter one approved client IPv4 CIDR per row, with a prefix from `/8` through
`/32`. With an existing VCN, use the source range that the VM will see. When
you connect through an existing Bastion, open its OCI details, copy **Private
endpoint IP address**, and append `/32`. For example, enter `10.90.1.10/32`
in **Approved IPv4 HTTPS source ranges** to allow portal traffic from that
Bastion. The Bastion's own **CIDR block allowlist** uses the public egress IP
or range of the client opening the tunnel. When the stack creates a Bastion,
enter that client egress range in **Approved Bastion client IPv4 ranges**.
[Allowing network access from Bastion](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/connectingtosessions.htm)

Use CIDRs that fit your tenancy address plan. The sample values are
`10.90.0.0/16` and `10.90.1.0/24`. A new VCN adds separate routing,
permissions and network resources to manage. The deployment identity needs
permission to create those resources and the Bastion. Choose an existing
routed VCN if the portal needs your office network or an existing File Storage
export. Use a fresh stack to try the other network mode because moving the
deployed portal to another subnet can replace its VM.
[NAT gateway](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/NATgateway.htm) ·
[OCI Bastion requirements](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/create-bastion.htm)

If your private subnet belongs to a different compartment from the VCN,
use Terraform CLI and supply its `subnet_ocid` directly. An optional `vcn_ocid`
lets Terraform verify that the subnet belongs to the intended VCN.
[Subnet lookup scope](https://docs.oracle.com/en-us/iaas/tools/oci-cli/latest/oci_cli_docs/cmdref/network/subnet/list.html)

## Prepare tenancy prerequisites

1. Leave **Oracle Linux 8 image** blank to resolve the newest compatible
   standard Oracle Linux 8.10 platform image at deployment. The stack stores the
   choice for later plans. Select a specific Oracle Linux 8.8+ x86_64 image
   if you need a pinned build. Allow outbound traffic for OCI APIs, private
   Object Storage, Oracle Linux and Python packages, Let's Encrypt, public
   DNS resolution and the Illumina licensing endpoint. The stack supplies
   these outbound routes in create mode.
2. Prepare private Object Storage locations for install artifacts, sequencing
   inputs, and results. For File Storage input, supply an existing NFS
   export that the VM can reach and whose permissions admit the worker.
   The stack mounts it read-only. Keep the results bucket separate.
3. Upload the deployment artifacts to your private bucket, then complete the
   manifest in Resource Manager. [Artifact checklist](#prepare-the-deployment-artifacts)
4. Place a DRAGEN-scoped Illumina key in a Vault secret. Pass the secret OCID
   to Terraform. The guest uses the instance principal for runtime retrieval.
5. Select a hostname under a publicly registered domain you control.
   Its authoritative public DNS zone must be hosted in OCI for automated
   DNS-01. The public zone serves the ACME TXT challenge. A private
   A record maps the hostname to the VM's private IP. Configure an existing
   private zone OCID to let Terraform create a new record, or add the record
   yourself using the `portal_private_ip` output. Choose a public-view
   ACME resolver reachable from the VM.

OCI security list and NSG rules are additive. Use a private subnet and review
its inherited rules before applying. Caddy independently checks the direct
client's source CIDR before forwarding requests. The portal has no user
accounts and everyone on an approved source network has access to the runs
and results on this VM.

For a separate private recovery path, select **Allow private administrator
SSH through Bastion** and upload a `.pub` file or paste one OpenSSH public
key in **Administrator SSH public key**. For an existing network, enter the
Bastion's private endpoint IPv4 address as a `/32` in **Existing Bastion
private endpoint IPv4 CIDR**. In create mode the stack uses the
private endpoint of its Bastion. The VM's SSH rule allows TCP 22 from that
one endpoint. The Bastion's subnet also needs a stateful TCP 22 **egress**
rule. For an existing network, use the VM's `portal_private_ip` with `/32`
as the destination, including when the Bastion shares the VM's subnet.
With a stack-created network, enabling administrator SSH adds this egress
rule for the dedicated private subnet CIDR. The HTTPS rules govern browser
access on TCP 443. For the Bastion's client allowlist, use the approved
egress address of the administrator's workstation network.
[OCI Bastion network access](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/connectingtosessions.htm)

### Prepare the deployment artifacts

The VM downloads these five files from the **Private deployment artifact bucket**
on first boot. It compares the SHA-256 of each download with the digest you supply
before installing the software.

| Manifest entry | File to upload | Purpose |
| --- | --- | --- |
| `portal` | `portal.tar.gz` from the quickstart release | Installs the browser interface and job runner. |
| `dragen_rpm` | Your licensed DRAGEN 4.6.2 EL8 software-mode RPM | Installs the DRAGEN analysis engine. |
| `reports_rpm` | Illumina Output Reports 4.5.4 RPM | Installs the tools for native DRAGEN HTML reports. |
| `caddy` | Standalone Linux amd64 Caddy executable | Serves the portal over HTTPS. |
| `lego` | Standalone Linux amd64 lego executable with the `oraclecloud` provider | Obtains and renews the Let's Encrypt certificate using OCI DNS. |

**Deployment artifact manifest JSON** opens with these five entries and example
object names. Keep the entry keys as shown. Set each `object` to the exact uploaded
object name, including any prefix. Set each `sha256` to the verified 64-character
hexadecimal digest of the exact file you uploaded.

- **Portal bundle**. Use the digest in `portal.tar.gz.sha256` from the same quickstart release as the bundle.
- **Illumina RPMs**. Hash each RPM you upload and compare it with Illumina's published checksum if available.
- **Caddy and lego**. Verify each download against the release archive checksum before extracting. Hash the extracted Linux amd64 executable you upload and use that digest in the manifest. [Caddy releases](https://github.com/caddyserver/caddy/releases) · [lego releases](https://github.com/go-acme/lego/releases)

Copy the first column from `sha256sum <file>` on Linux or `shasum -a 256 <file>`
on macOS. For Terraform CLI, set `artifact_manifest_json` using the same structure
in your variables file.
[CLI manifest example](terraform.tfvars.example)

## Instance principal permissions

Before applying the stack, have a tenancy administrator verify that the
instance-principal dynamic group's rule will match the VM at launch, and
that policies for that group cover the resources below. The stack uses IAM
configured in your tenancy. In **Bootstrap IAM**, choose the **Instance
principal matching rule** that matches the group.

| Bootstrap identity mode | Matching rule | Stack inputs |
| --- | --- | --- |
| Compartment | Match instances in a dedicated workload compartment. Use `instance.compartment.id = '<workload-compartment-ocid>'`. | Select the same workload compartment in the form. |
| Tag | Match the workload compartment and a defined tag. Use `All {instance.compartment.id = '<workload-compartment-ocid>', tag.<namespace>.<key>.value = '<value>'}`. | Enter that exact namespace, key and value. Terraform adds the defined tag in the VM create request. |

For a shared compartment, scope the dynamic group to the deployment tag.
Verify the tag namespace and key are active, the value is permitted by the
tag definition, and the Terraform deployer can use the namespace. If the
namespace is in the tenancy root, a scoped grant is
`Allow group <deployers> to use tag-namespaces in tenancy where target.tag-namespace.id = '<tag-namespace-ocid>'`.
The old VM's OCID won't identify a replacement. Check the saved matching rule
for prior instance IDs and additional tag conditions. Allow about an hour for
changes to group matching rules to take effect before relying on them.
[Matching rules and propagation](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/managingdynamicgroups.htm) ·
[Defined tag permissions](https://docs.oracle.com/en-us/iaas/Content/Security/Reference/tagging_security.htm)

| Scope | Permissions used |
| --- | --- |
| Workload compartment | Inspect instances, volumes, and volume attachments so bootstrap can prove the device matches the newly created work volume. |
| Approved artifact and input bucket names | Read objects. FSS-only deployments omit input-bucket permissions. |
| Dedicated private results bucket | Read bucket details and permit result writes and multipart upload operations plus object HEAD verification. Scope these to the result bucket and the worker's `runs/` prefix where supported. |
| DRAGEN key | Read secret bundles, restricted to the exact secret OCID. |
| Authoritative public DNS zone | Use DNS record permissions restricted to the public zone and configured ACME challenge hostname. When delegating the ACME TXT record via CNAME, scope permission to the effective validation name. |

Replace all placeholders before adapting the statements. Use the exact group
name or `dynamic-group id <group-ocid>` in each statement. Locate the workload,
artifact and input buckets, results bucket, Vault secret, and public DNS zone
in their actual compartments. Omit the input-bucket grant for FSS-only input.

```text
Allow dynamic-group <group> to inspect instances in compartment <workload>
Allow dynamic-group <group> to inspect volumes in compartment <workload>
Allow dynamic-group <group> to inspect volume-attachments in compartment <workload>
Allow dynamic-group <group> to read objects in compartment <assets> where target.bucket.name = '<artifact-bucket>'
Allow dynamic-group <group> to read objects in compartment <inputs> where target.bucket.name = '<input-bucket>'
Allow dynamic-group <group> to read buckets in compartment <results> where target.bucket.name = '<result-bucket>'
Allow dynamic-group <group> to manage objects in compartment <results> where all {target.bucket.name = '<result-bucket>', target.object.name = 'runs/*', any {request.permission = 'OBJECT_CREATE', request.permission = 'OBJECT_OVERWRITE', request.permission = 'OBJECT_INSPECT', request.permission = 'OBJECT_READ', request.permission = 'OBJECT_DELETE'}}
Allow dynamic-group <group> to read secret-bundles in compartment <vault> where target.secret.id = '<secret-ocid>'
Allow dynamic-group <group> to use dns-records in compartment <public-dns> where all {target.dns-zone.id = '<public-zone-ocid>', target.dns-domain.name = '_acme-challenge.<portal-hostname>', any {request.operation = 'GetDomainRecords', request.operation = 'PatchDomainRecords'}}
```

Object removal permission enables abort of a failed multipart upload. OCI
authorization can vary by placement, identity domain and encryption policy.
Review policy syntax and operation permissions against the tenancy.
[Instance principals](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm) ·
[Volume attachment inspection](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/corepolicyreference.htm) ·
[Object Storage permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/objectstoragepolicyreference.htm) ·
[DNS permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/dnspolicyreference.htm)

### Optional Run Command diagnostics

Bastion SSH provides the administrator shell. To also use Compute Instance
Run Command, enable its Oracle Cloud Agent plugin and grant the instance
execution access in a separate policy. Use a diagnostic group scoped to the
new VM's `instance.id` and update its rule if a rebuild replaces the VM.
The condition lets the instance retrieve and report its own commands.
The operator needs separate permissions to submit commands and view output.

```text
Allow dynamic-group <run-command-group> to use instance-agent-command-execution-family in compartment <workload> where request.instance.id = target.instance.id
```

[OCI Run Command IAM](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/instances.htm)

## Review the inputs and plan

Copy `terraform.tfvars.example` to `deployment.local.tfvars` and replace
the sample values. When using Terraform CLI, supply `region` and the full
tenancy-specific `availability_domain` name in that region. Put the three
checksum-pinned inputs at the bucket prefix or FSS paths you specify.

From this directory:

```bash
terraform init
terraform validate
terraform plan -var-file=deployment.local.tfvars
```

For OCI Resource Manager, import a ZIP whose root contains these Terraform
files, `schema.yaml`, and the `guest/` directory. Fill in the generated form
and create a Plan job. Review the resource list and shape availability before
running Apply. The portal and sample assets stay in the customer's private
artifact and input locations.

To update an existing Resource Manager stack, choose **Edit** and upload the
replacement ZIP. In **Configure variables**, check **Deployment region** and
replace any invalid CIDR rows already saved in the stack. Save the updated
configuration and start a fresh Plan job.
[Updating a stack](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/update-stack-any-type.htm)

## Rebuild a deployment from Resource Manager

### Confirm the old stack's ownership

1. Select the original region. In **Developer Services → Resource Manager → Stacks**, choose the workload compartment and open the failed stack. Review **Jobs → latest Apply → Job resources** or **View state**. Check the instance, boot and work volumes, attachment, and portal NSG and rules. Check whether the stack manages a private DNS A record.
2. Save the Apply log, VM console history, and deployment inputs in a private location. Copy any needed files on the work volume, or take a volume backup if needed. Destroy deletes stack-owned storage. Verify that the existing VCN, subnet, NAT and Service gateways, Bastion, Object Storage buckets, Vault secret, tag namespace, dynamic groups, policies and shared DNS zone are outside this stack's state.
3. On the old stack's details page, choose **Destroy** and confirm the job. Wait for **Succeeded**, then check the workload compartment to confirm the stack-owned resources were removed. The old stack record preserves job history. [Resource Manager destroy job](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-destroy.htm)

### Create and plan the new stack

1. In the appropriate identity domain, open the bootstrap group and review its matching rule. It must admit the replacement instance in the workload compartment. For a tag-based rule, verify the exact tag and the deployer's permission to apply it. Check the bootstrap group's grants in [Instance principal permissions](#instance-principal-permissions). If a Run Command group uses the failed VM's OCID, configure it for the replacement after Apply.
2. In **Resource Manager → Stacks**, choose **Create stack → My configuration**, then upload the reviewed `resource-manager-stack.zip`. Select the workload compartment and continue to **Configure variables**. For an existing-network redeploy, use the saved inputs and verify the following settings. [Import a stack ZIP](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-stack-local.htm)

   | Setting | What to enter |
   | --- | --- |
   | Placement | The original region, workload compartment and availability domain. |
   | Shape and storage | For an E5 baseline use `VM.Standard.E5.Flex`, 32 OCPUs, 256 GB RAM and 1,024 GB at 60 VPUs/GB. |
   | VCN setup | **Existing**. Select the original VCN and verified private subnet. |
   | Instance principal matching rule | Choose **Tag** if the existing group requires a tag. Enter the exact bootstrap tag namespace, key and value. Choose **Compartment** for a group already scoped to your dedicated workload compartment. |
   | Portal hostname and allowed HTTPS source | The approved hostname and the active Bastion's private endpoint `/32` for HTTPS through Bastion. |
   | Private administrator access | For the first deployment test, select **Allow private administrator SSH through Bastion**. Set **Existing Bastion private endpoint IPv4 CIDR** to the endpoint `/32` and provide your administrator SSH public key. |
   | Assets and DNS | Reuse the verified bucket names, artifact manifest, input prefix or FSS path, Vault secret OCID and public DNS zone compartment. If the A record is maintained separately, use the new private IP after Apply. |

3. Leave **Run apply** unchecked and create the stack. On the new stack, choose **Plan**. If using tag-based IAM, inspect the VM's `defined_tags` in the Plan log and confirm the tag exactly matches the rule. Check the shape, volume size, existing subnet, and the two ingress rules for a Bastion-only deployment. TCP 22 and TCP 443 should both be limited by the new NSG to the Bastion endpoint `/32`. The expected Plan creates only the workload resources and any selected private DNS record. Resolve unexpected changes before continuing. [Resource Manager plan job](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-plan.htm)
4. Choose **Apply**, select that reviewed Plan under **Apply job plan resolution**, and wait for **Succeeded**. Open the Apply outputs and copy the new `portal_private_ip` and `instance_ocid`. Create new Bastion sessions for that IP. Continue with [guest verification](#check-the-guest-after-an-approved-deployment). [Resource Manager apply job](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-apply.htm)

## Check the guest after an approved deployment

Apply provisions infrastructure. Cloud-init queues `dragen-portal-bootstrap.service`
in the VM. Verify the portal separately before sharing its URL. In the OCI
Compute instance's storage view, confirm the new work volume is **Attached**,
with a paravirtualized attachment and in-transit encryption enabled. For
guest diagnostics, use an established administrator SSH path or [Bastion SSH](#open-the-administrator-shell-through-bastion).

In the administrator shell, verify the device name and mount, then check
bootstrap, TLS and portal services.

```bash
sudo cloud-init status --wait --long
sudo ls -l /dev/oracleoci/oraclevdb
findmnt /work
sudo systemctl status dragen-portal-bootstrap.service --no-pager
sudo journalctl -b -u dragen-portal-bootstrap.service -u dragen-portal-certificate.service --no-pager
sudo test -f /var/lib/dragen-portal-bootstrap/ready && echo 'Bootstrap ready'
sudo systemctl is-active dragen-portal-api.service dragen-portal-worker.service dragen-portal-https.service
```

Bootstrap sends progress to the journal and instance console. It can wait
up to 75 minutes for OCI authorization and reports attachment and device
waits separately. Use the first reported failure to choose what to fix.
For an OCI authorization failure, verify the instance's defined tag,
dynamic-group match, and the grant for the failing API. If OCI shows the
volume attached but the device check fails, confirm the attachment targets
this VM and check the boot image's consistent device naming support.
After correcting the cause, retry the service on the existing VM.

```bash
sudo systemctl start --no-block dragen-portal-bootstrap.service
sudo journalctl -f -u dragen-portal-bootstrap.service -u dragen-portal-certificate.service
```

The ready marker records completed setup. A retry checks the recorded volume
identifier and filesystem UUID before reusing the work mount, and aborts if it
finds an unrecognized filesystem. Keep existing volumes attached to the
intended VM with the expected device path.

### Open the administrator shell through Bastion

If the local tunnel listens but SSH times out during banner exchange, check
the egress rules on the Bastion's subnet. For an existing network, allow
stateful TCP 22 to the VM's private IPv4 `/32` and keep the VM-side ingress
restricted to the Bastion private endpoint. [OCI Bastion egress rules](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengsettingupbastion.htm)

On the active Bastion's **Sessions** page, choose **Create session → SSH port forwarding session**. Target the new VM's `portal_private_ip` on port `22`. Enter your Bastion session public key. From the active session's **⋯** menu, choose **Copy SSH command**. Substitute the session key path, use local port `12222`, and bind it to `127.0.0.1` in the `-L` argument. Keep the tunnel open in one terminal. From another terminal, sign in using the private key for the launch-time **Administrator SSH public key**. [OCI port forwarding](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/connect-port-forwarding.htm)

```bash
ssh -i /path/to/administrator-private-key -p 12222 opc@127.0.0.1
```

Confirm the VM host-key fingerprint against trusted OCI console history
when connecting to the replacement VM.

### Verify through OCI Bastion

Create a separate SSH port-forwarding session targeting the VM's new
`portal_private_ip` on TCP 443. In create mode, find the Bastion in the
`portal_bastion_ocid` output. In existing mode, select the active Bastion
whose private endpoint `/32` is in **Approved IPv4 HTTPS source ranges**.
From the session's **⋯** menu, choose **Copy SSH command**, supply your
session key, and use local loopback port `127.0.0.1:18443` in `-L`. Keep
that tunnel open. In another terminal, set the portal hostname and check
its API over TLS.

```bash
portal_host='<portal-hostname>'
curl --fail --show-error --silent --noproxy '*' \
  --connect-to "$portal_host:443:127.0.0.1:18443" \
  "https://$portal_host/api/config"
```

Look for HTTP success and JSON containing the configured workflow and sample.
Use the configured hostname for TLS and HTTP, including when the connection
is forwarded. [Creating a port-forwarding session](https://docs.oracle.com/en-us/iaas/Content/Bastion/Tasks/create-session-port-forwarding.htm)

#### Open the portal in a browser through Bastion

Keep the TCP 443 tunnel open. On macOS with Google Chrome, use the same
`portal_host` value as above, set to the hostname from the stack's `portal_url`
output. Open a temporary Chrome profile that maps just that hostname to the
local tunnel. This preserves the HTTPS hostname and certificate validation.

```bash
portal_profile="$(mktemp -d /tmp/dragen-portal-chrome.XXXXXX)"
open -na "Google Chrome" --args \
  "--user-data-dir=$portal_profile" --no-first-run --no-proxy-server \
  "--host-resolver-rules=MAP $portal_host 127.0.0.1:18443" \
  "https://$portal_host/"
```

Chrome can display a startup warning about the host resolver flag. Keep the
temporary profile for portal access and confirm Chrome accepts the HTTPS
certificate before starting a run. [Chromium startup flag behavior](https://chromium.googlesource.com/chromium/src/+/HEAD/chrome/browser/ui/startup/bad_flags_prompt.cc)

If your workstation can reach the VM over an approved office or VPN route,
open the `portal_url` from your regular browser. The renewal timer checks
twice daily and restarts Caddy when the certificate changes or starts it if inactive.
Open the 35× HG002 workflow and review its options before submitting a
licensed analysis. Stopping the VM stops access to the portal. The run
history remains on the dedicated work volume while retained. After testing,
close the tunnels or let the sessions expire. Use the separate administrator
tunnel again if you need to diagnose the VM.
