data "oci_core_images" "platform" {
  count                    = var.image_ocid == "" ? 1 : 0
  compartment_id           = var.compartment_ocid
  operating_system         = "Oracle Linux"
  operating_system_version = "8"
  shape                    = var.shape
  state                    = "AVAILABLE"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

locals {
  platform_images = var.image_ocid == "" ? [
    for image in data.oci_core_images.platform[0].images : image
    if coalesce(image.compartment_id, "platform") == "platform" &&
    can(regex("^Oracle-Linux-8[.]10-[0-9]{4}[.][0-9]{2}[.][0-9]{2}-[0-9]+$", image.display_name))
  ] : []

  portal_image_id = var.image_ocid == "" ? terraform_data.platform_image[0].output.id : var.image_ocid
}

resource "terraform_data" "platform_image" {
  count = var.image_ocid == "" ? 1 : 0
  input = {
    id           = try(local.platform_images[0].id, null)
    display_name = try(local.platform_images[0].display_name, null)
  }
  triggers_replace = [var.region, var.shape]

  lifecycle {
    # Keep the selected image in stack state when OCI publishes a newer build.
    ignore_changes = [input]

    postcondition {
      condition     = self.input.id != null
      error_message = "No compatible Oracle Linux 8.10 platform image was found. Select an Oracle Linux 8 x86_64 image explicitly."
    }
  }
}
