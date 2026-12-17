# AI Agent app
module "cloudo_agent" {
  count = var.cloudo_agent_enabled ? 1 : 0

  source              = "git::https://github.com/pagopa/terraform-azurerm-v4//IDH/app_service_webapp?ref=efc2e6a289efeee79f8297de953be0f9ecbeae64" #v10.57.0 (adds user_identity_ids support)
  env                 = var.env
  idh_resource_tier   = var.cloudo_function_tier
  location            = var.location
  name                = "${var.prefix}-cloudo-agent"
  product_name        = var.product_name
  resource_group_name = var.resource_group_name

  app_service_plan_name = "${var.prefix}-cloudo-agent-service-plan"
  app_service_plan_id   = one(module.cloudo_ui[*].plan_id)
  plan_type             = var.enable_ui ? "external" : "internal"

  app_settings = {
    "AI_ANALYSIS_QUEUE_NAME"              = azurerm_storage_queue.ai_analysis[0].name
    "JSM_API_KEY_DEFAULT"                 = var.jsm_api_key
    "WEBSITES_ENABLE_APP_SERVICE_STORAGE" = false
    "WEBSITES_PORT"                       = "80"
    "SESSION_SECRET"                      = random_password.session_secret.result
    "API_PREFIX"                          = var.fastapi_api_prefix
    "FASTAPI_QUEUE_BATCH_SIZE"            = tostring(var.agent_fastapi_queue_batch_size)
    "FASTAPI_QUEUE_POLL_SECONDS"          = tostring(var.agent_fastapi_queue_poll_seconds)
    "FASTAPI_QUEUE_VISIBILITY_TIMEOUT"    = tostring(var.agent_fastapi_queue_visibility_timeout)
    "CLOUDO_ENVIRONMENT"                  = var.env
    "CLOUDO_ENVIRONMENT_SHORT"            = substr(var.env, 0, 1)
    "FEATURE_DEV"                         = var.env == "dev" ? "true" : "false"
    "AzureWebJobsStorage"                 = local.storage_connection_string
    "APPINSIGHTS_INSTRUMENTATIONKEY"      = data.azurerm_application_insights.this.instrumentation_key
  }

  docker_image             = var.agent_image.image_name
  docker_image_tag         = var.agent_image.image_tag
  docker_registry_url      = var.agent_image.registry_url
  docker_registry_password = var.agent_image.registry_password
  docker_registry_username = var.agent_image.registry_username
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

  user_identity_ids = [azurerm_user_assigned_identity.identity.id]

  always_on = true
}
