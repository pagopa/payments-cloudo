# UI App Service
module "cloudo_ui" {
  count               = var.enable_ui ? 1 : 0
  source              = "git::https://github.com/pagopa/terraform-azurerm-v4//IDH/app_service_webapp?ref=e68668b431093029d2e520122e1813a1d7d2f736" #v10.56.1
  env                 = var.env
  idh_resource_tier   = var.cloudo_ui_tier
  location            = var.location
  name                = "${var.prefix}-cloudo-ui"
  product_name        = var.product_name
  resource_group_name = var.resource_group_name

  app_service_plan_name = "${var.prefix}-cloudo-ui-service-plan"

  app_settings = {
    "ORCHESTRATOR_URL"                    = "https://${module.cloudo_orchestrator.default_site_hostname}"
    "API_URL"                             = "https://${module.cloudo_orchestrator.default_site_hostname}/api"
    "STREAM_WS_URL"                       = "wss://${module.cloudo_orchestrator.default_site_hostname}/api/ws"
    "CLOUDO_KEY"                          = random_password.internal_auth_token.result
    "GOOGLE_CLIENT_ID"                    = var.cloudo_google_sso_integration_client_id
    "WEBSITES_ENABLE_APP_SERVICE_STORAGE" = false
    "FEATURE_DEV"                         = var.env == "dev" ? "true" : "false"
  }

  docker_image             = var.ui_image.image_name
  docker_image_tag         = var.ui_image.image_tag
  docker_registry_url      = var.ui_image.registry_url
  docker_registry_password = var.ui_image.registry_password
  docker_registry_username = var.ui_image.registry_username
  tags                     = var.tags

  # which subnet is allowed to reach this app service
  allowed_subnet_ids           = [var.vpn_subnet_id]
  private_endpoint_dns_zone_id = data.azurerm_private_dns_zone.this.id

  embedded_subnet = {
    enabled      = true
    vnet_name    = var.vnet_name
    vnet_rg_name = var.vnet_rg
  }

  autoscale_settings = {
    max_capacity                  = 1
    scale_up_requests_threshold   = 250
    scale_down_requests_threshold = 150
  }

  always_on = true
}
