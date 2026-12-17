resource "azurerm_monitor_action_group" "cloudo_trigger" {
  name                = "${var.prefix}-cloudo-trigger"
  resource_group_name = var.resource_group_name
  short_name          = "cloudo-trig"

  webhook_receiver {
    name = "cloudo-trigger"
    # No `code=` param: the real auth gate is x-cloudo-key (see security.py).
    service_uri             = "https://${module.cloudo_orchestrator.default_site_hostname}/api/Trigger?x-cloudo-key=${random_password.internal_auth_token.result}"
    use_common_alert_schema = true
  }

  enabled = true

  tags = var.tags
}
