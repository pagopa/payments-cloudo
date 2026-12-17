# API Management API for Cloudo
# This creates a REST API endpoint exposed through Azure API Manager

module "apim_api_cloudo_api_v1" {
  source = "git::https://github.com/pagopa/terraform-azurerm-v4.git//api_management_api?ref=77e0c671b8f4c11c6568e4b0cc87e30332b62090" #v8.5.1"
  count  = var.api_management_name != "" && var.api_management_rg != "" ? 1 : 0

  # Basic API Configuration
  name                = format("%s-cloudo-api", var.prefix)
  api_management_name = var.api_management_name
  resource_group_name = var.api_management_rg
  api_version         = "v1"

  # Product Association
  product_ids = concat(var.api_product_ids, var.create_cloudo_product ? ["${var.prefix}-cloudo-product"] : [])

  # API Display and Description
  display_name = "Cloudo API"
  description  = "REST API for Cloudo Orchestrator - Payments cloud runbook engine"

  # API Path on APIM
  path      = var.api_path
  protocols = ["https"]

  # Backend base URL
  service_url = "https://${module.cloudo_orchestrator.default_site_hostname}/api"

  # API Definition Format
  content_format = "openapi"
  content_value = templatefile("${path.module}/api/cloudo/v1/_openapi.json.tpl", {
    host     = var.api_manager_hostname
    api_path = var.api_path
  })

  # API Policies
  xml_content = templatefile("${path.module}/api/cloudo/v1/_base_policy.xml", {
    backend_base_url = "https://${module.cloudo_orchestrator.default_site_hostname}/api"
  })

  # Subscription Configuration
  subscription_required = var.api_subscription_required

  # Version Set
  version_set_id = azurerm_api_management_api_version_set.api_cloudo.0.id

  depends_on = [azurerm_api_management_product.cloudo]
}

# API Version Set
resource "azurerm_api_management_api_version_set" "api_cloudo" {
  count = var.api_management_name != "" && var.api_management_rg != "" ? 1 : 0

  name                = "${var.prefix}-cloudo-api-version-set"
  resource_group_name = var.api_management_rg
  api_management_name = var.api_management_name
  display_name        = "Cloudo API"
  versioning_scheme   = "Segment"
}

# APIM Product for Cloudo
resource "azurerm_api_management_product" "cloudo" {
  count = var.api_management_name != "" && var.api_management_rg != "" && var.create_cloudo_product ? 1 : 0

  resource_group_name   = var.api_management_rg
  api_management_name   = var.api_management_name
  product_id            = "${var.prefix}-cloudo-product"
  display_name          = var.cloudo_product_display_name
  subscription_required = var.api_subscription_required
  approval_required     = false
  published             = true
  description           = "API Product for Cloudo Orchestrator - Payments cloud runbook engine"
}

# APIM User for Cloudo (needed for subscription)
resource "azurerm_api_management_user" "cloudo" {
  count = var.api_management_name != "" && var.api_management_rg != "" && var.api_subscription_required && var.create_cloudo_product ? 1 : 0

  resource_group_name = var.api_management_rg
  api_management_name = var.api_management_name
  user_id             = "${var.prefix}-cloudo-api-user"
  first_name          = "Cloudo"
  last_name           = "API"
  email               = var.cloudo_apim_user_email != "" ? var.cloudo_apim_user_email : "cloudo-api-${replace(var.prefix, "_", "-")}@example.com"
  state               = "active"
}

# APIM Subscription for Cloudo (if subscription_required = true)
resource "azurerm_api_management_subscription" "cloudo" {
  count = var.api_management_name != "" && var.api_management_rg != "" && var.api_subscription_required && var.create_cloudo_product ? 1 : 0

  resource_group_name = var.api_management_rg
  api_management_name = var.api_management_name
  user_id             = azurerm_api_management_user.cloudo.0.id
  product_id          = azurerm_api_management_product.cloudo.0.id
  display_name        = "Cloudo API Subscription"
  state               = "active"
  allow_tracing       = var.api_management_allow_tracing
}
