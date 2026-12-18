# Orchestrator
module "cloudo_orchestrator" {
  source              = "git::https://github.com/pagopa/terraform-azurerm-v4//IDH/app_service_webapp?ref=efc2e6a289efeee79f8297de953be0f9ecbeae64" #v10.57.0 (adds user_identity_ids support)
  env                 = var.env
  idh_resource_tier   = var.cloudo_function_tier
  location            = var.location
  name                = "${var.prefix}-cloudo-orchestrator"
  product_name        = var.product_name
  resource_group_name = var.resource_group_name
  allow_from_apim     = true

  app_service_plan_name = "${var.prefix}-cloudo-orchestrator-service-plan"

  app_settings = merge(
    {
      "TABLE_SCHEMA_NAME"                       = azurerm_storage_table.runbook_schemas.name
      "TABLE_LOGGER_NAME"                       = azurerm_storage_table.runbook_logger.name
      "SLACK_TOKEN_DEFAULT"                     = var.slack_integration.token
      "SLACK_CHANNEL_DEFAULT"                   = var.slack_integration.channel
      "JSM_API_KEY_DEFAULT"                     = var.jsm_api_key
      "GITHUB_REPO"                             = var.github_repo_info.repo_name
      "GITHUB_BRANCH"                           = var.github_repo_info.repo_branch
      "GITHUB_TOKEN"                            = var.orchestrator_image.registry_password
      "GITHUB_PATH_PREFIX"                      = var.github_repo_info.runbook_path
      "WEBSITES_ENABLE_APP_SERVICE_STORAGE"     = false
      "WEBSITES_PORT"                           = "80"
      "API_PREFIX"                              = var.fastapi_api_prefix
      "FASTAPI_NOTIFICATION_CONCURRENCY"        = tostring(var.orchestrator_fastapi_notification_concurrency)
      "FASTAPI_NOTIFICATION_BATCH_SIZE"         = tostring(var.orchestrator_fastapi_notification_batch_size)
      "FASTAPI_NOTIFICATION_VISIBILITY_TIMEOUT" = tostring(var.orchestrator_fastapi_notification_visibility_timeout)
      "APPROVAL_TTL_MIN"                        = var.approval_runbook.ttl_min
      "APPROVAL_SECRET"                         = random_password.approval_secret.result
      "CLOUDO_SECRET_KEY"                       = random_password.internal_auth_token.result
      "SESSION_SECRET"                          = random_password.session_secret.result
      "NEXTJS_URL"                              = "${var.prefix}-cloudo-ui.azurewebsites.net"
      "FEATURE_DEV"                             = var.env == "dev" ? "true" : "false"
      "CLOUDO_ENVIRONMENT"                      = var.env
      "CLOUDO_ENVIRONMENT_SHORT"                = substr(var.env, 0, 1)
      "AI_AGENT_ENABLED"                        = var.cloudo_agent_enabled ? "true" : "false"
      # app_service_webapp has no storage_account_name/_access_key wiring
      # like app_service_function did, so this must be set explicitly.
      "AzureWebJobsStorage"            = local.storage_connection_string
      "APPINSIGHTS_INSTRUMENTATIONKEY" = data.azurerm_application_insights.this.instrumentation_key
    },
    var.cloudo_agent_enabled ? {
      "AI_ANALYSIS_QUEUE_NAME" = azurerm_storage_queue.ai_analysis[0].name
    } : {},
    local.orchestrator_smart_routing_app_settings
  )


  docker_image             = var.orchestrator_image.image_name
  docker_image_tag         = var.orchestrator_image.image_tag
  docker_registry_url      = var.orchestrator_image.registry_url
  docker_registry_password = var.orchestrator_image.registry_password
  docker_registry_username = var.orchestrator_image.registry_username
  tags                     = var.tags

  # which subnet is allowed to reach this app service
  allowed_subnet_ids           = [var.vpn_subnet_id]
  allowed_service_tags         = ["ActionGroup"]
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
