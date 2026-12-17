# Workers (App Service for Containers)
module "cloudo_worker" {
  source   = "git::https://github.com/pagopa/terraform-azurerm-v4//IDH/app_service_webapp?ref=efc2e6a289efeee79f8297de953be0f9ecbeae64" #v10.57.0 (adds user_identity_ids support)
  for_each = var.workers_config.workers

  env                 = var.env
  idh_resource_tier   = var.cloudo_function_tier
  name                = "${var.prefix}-cloudo-${each.key}"
  location            = var.location
  product_name        = var.product_name
  resource_group_name = var.resource_group_name

  app_service_plan_name = "${var.prefix}-cloudo-${each.value}-${each.key}-service-plan"

  app_settings = {
    "QUEUE_NAME"                          = azurerm_storage_queue.this[each.key].name
    "TABLE_SCHEMA_NAME"                   = azurerm_storage_table.runbook_schemas.name
    "TABLE_LOGGER_NAME"                   = azurerm_storage_table.runbook_logger.name
    "GITHUB_REPO"                         = var.github_repo_info.repo_name
    "GITHUB_BRANCH"                       = var.github_repo_info.repo_branch
    "GITHUB_TOKEN"                        = var.workers_config.registry_password
    "GITHUB_PATH_PREFIX"                  = var.github_repo_info.runbook_path
    "AZURE_TENANT_ID"                     = azurerm_user_assigned_identity.identity.tenant_id
    "AZURE_CLIENT_ID"                     = azurerm_user_assigned_identity.identity.client_id
    "AZURE_SUBSCRIPTION_ID"               = data.azurerm_subscription.current.subscription_id
    "WEBSITES_ENABLE_APP_SERVICE_STORAGE" = false
    "WEBSITES_PORT"                       = "80"
    "API_PREFIX"                          = var.fastapi_api_prefix
    "ORCHESTRATOR_URL"                    = "https://${module.cloudo_orchestrator.default_site_hostname}/api/workers/register"
    "RECEIVER_URL"                        = "https://${module.cloudo_orchestrator.default_site_hostname}/api/receiver"
    "SESSION_SECRET"                      = random_password.session_secret.result
    "CLOUDO_SECRET_KEY"                   = random_password.internal_auth_token.result
    "WORKER_CAPABILITY"                   = each.value
    "FASTAPI_QUEUE_CONCURRENCY"           = tostring(var.worker_fastapi_queue_concurrency)
    "FASTAPI_QUEUE_BATCH_SIZE"            = tostring(var.worker_fastapi_queue_batch_size)
    "FASTAPI_QUEUE_VISIBILITY_TIMEOUT"    = tostring(var.worker_fastapi_queue_visibility_timeout)
    "CLOUDO_ENVIRONMENT"                  = var.env
    "CLOUDO_ENVIRONMENT_SHORT"            = substr(var.env, 0, 1)
    "FEATURE_DEV"                         = var.env == "dev" ? "true" : "false"
    "AKS_INTEGRATION_ENABLED"             = length(keys(var.aks_integration)) > 0 ? "true" : "false"
    "AzureWebJobsStorage"                 = local.storage_connection_string
    "APPINSIGHTS_INSTRUMENTATIONKEY"      = data.azurerm_application_insights.this.instrumentation_key
  }

  docker_image             = var.workers_config.image_name
  docker_image_tag         = var.workers_config.image_tag
  docker_registry_url      = var.workers_config.registry_url
  docker_registry_password = var.workers_config.registry_password
  docker_registry_username = var.workers_config.registry_username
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
    max_capacity                  = var.autoscale_max_capacity
    scale_up_requests_threshold   = 250
    scale_down_requests_threshold = 150
  }

  user_identity_ids = [azurerm_user_assigned_identity.identity.id]

  always_on = true
}
