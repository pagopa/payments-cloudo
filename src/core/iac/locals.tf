locals {
  # app_service_webapp has no AzureWebJobsStorage wiring, so it's built
  # explicitly here (app_service_function did this automatically).
  storage_connection_string = "DefaultEndpointsProtocol=https;AccountName=${module.storage_account.name};AccountKey=${module.storage_account.primary_access_key};EndpointSuffix=core.windows.net"

  orchestrator_smart_routing_app_settings = merge(
    { for team, key in var.team_jsm_api_keys :
      "JSM_API_KEY_${upper(replace(team, "-", "_"))}" => key
    },
    { for team, tok in var.team_slack_tokens :
      "SLACK_TOKEN_${upper(replace(team, "-", "_"))}" => tok
    },
    { for team, ch in var.team_slack_channels :
      "SLACK_CHANNEL_${upper(replace(team, "-", "_"))}" => ch
    },
    {
      ROUTING_RULES = local.routing_rules_json_from_object
    },
  )
}
