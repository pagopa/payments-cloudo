# Azure Subscription
data "azurerm_subscription" "current" {}

resource "random_password" "internal_auth_token" {
  length  = 32
  special = false
}

resource "random_password" "session_secret" {
  length  = 32
  special = false
}

resource "random_password" "approval_secret" {
  length  = 32
  special = false
}

module "storage_account" {
  source = "git::https://github.com/pagopa/terraform-azurerm-v4.git//storage_account?ref=77e0c671b8f4c11c6568e4b0cc87e30332b62090" #v8.5.1

  name                          = replace("${var.prefix}cloudosa", "-", "")
  location                      = var.location
  resource_group_name           = var.resource_group_name
  account_tier                  = "Standard"
  account_replication_type      = "LRS"
  is_hns_enabled                = false
  public_network_access_enabled = true

  tags = var.tags
}

resource "azurerm_storage_container" "runbook_logs" {
  name                  = "runbook-logs"
  storage_account_id    = module.storage_account.id
  container_access_type = "private"
}

resource "azurerm_storage_queue" "this" {
  for_each           = var.workers_config.workers
  name               = "${var.prefix}-${each.key}-queue"
  storage_account_id = module.storage_account.id
}

resource "azurerm_storage_queue" "notification" {
  name               = "cloudo-notification"
  storage_account_id = module.storage_account.id
}

resource "azurerm_storage_queue" "ai_analysis" {
  count              = var.cloudo_agent_enabled ? 1 : 0
  name               = "cloudo-ai-analysis"
  storage_account_id = module.storage_account.id
}

resource "azurerm_storage_table" "runbook_logger" {
  name                 = "RunbookLogs"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "runbook_schemas" {
  name                 = "RunbookSchemas"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "workers_registry" {
  name                 = "WorkersRegistry"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "audit_logs" {
  name                 = "CloudoAuditLogs"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_schedules" {
  name                 = "CloudoSchedules"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_settings" {
  name                 = "CloudoSettings"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_users" {
  name                 = "CloudoUsers"
  storage_account_name = module.storage_account.name
}

# Shared run state of the worker (owner, heartbeat, stop requests) across uvicorn processes.
resource "azurerm_storage_table" "worker_runs" {
  name                 = "WorkerRuns"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_teams" {
  name                 = "CloudoTeams"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_ai_analysis" {
  count = var.cloudo_agent_enabled ? 1 : 0

  name                 = "CloudoAiAnalysis"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table" "cloudo_runbook_history" {
  count = var.cloudo_agent_enabled ? 1 : 0

  name                 = "CloudoAIRunbookStory"
  storage_account_name = module.storage_account.name
}

resource "azurerm_storage_table_entity" "admin_user" {
  storage_table_id = azurerm_storage_table.cloudo_users.id
  partition_key    = "Operator"
  row_key          = "admin"
  entity           = { password = random_password.admin_password.result, role = "ADMIN", email = "admin@cloudo.local", team = "default" }
}

module "cloudo_seed" {
  source = "./modules/cloudo_seed"

  schemas_table_id   = azurerm_storage_table.runbook_schemas.id
  schedules_table_id = azurerm_storage_table.cloudo_schedules.id
  schemas            = var.schemas
  schedules          = var.schedules
}
