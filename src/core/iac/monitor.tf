locals {
  # APIM can be managed outside this stack, so the hostname alone selects it.
  use_apim_trigger = var.api_manager_hostname != ""

  # The key travels in the query string, same as the direct call, because an
  # Action Group webhook cannot set custom headers. APIM forwards the query as is.
  trigger_webhook_uri = local.use_apim_trigger ? join("", [
    "https://${var.api_manager_hostname}/${var.api_path}/v1/Trigger",
    "?x-cloudo-key=${random_password.internal_auth_token.result}",
    try("&subscription-key=${azurerm_api_management_subscription.cloudo[0].primary_key}", ""),
  ]) : "https://${module.cloudo_orchestrator.default_site_hostname}/api/Trigger?x-cloudo-key=${random_password.internal_auth_token.result}"
}

resource "azurerm_monitor_action_group" "cloudo_trigger" {
  name                = "${var.prefix}-cloudo-trigger"
  resource_group_name = var.resource_group_name
  short_name          = "cloudo-trig"

  webhook_receiver {
    name                    = "cloudo-trigger"
    service_uri             = local.trigger_webhook_uri
    use_common_alert_schema = true
  }

  enabled = true

  tags = var.tags
}
