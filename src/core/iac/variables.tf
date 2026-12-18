variable "prefix" {
  type        = string
  description = "(Required) The prefix of resources. Changing this forces a new resource to be created."
}

variable "env" {
  type        = string
  description = "Environment"
}

variable "location" {
  type        = string
  description = "(Required) Specifies the supported Azure location where the resource exists. Changing this forces a new resource to be created."
}

variable "resource_group_name" {
  type        = string
  description = "(Required) The name of the Resource Group in which the resources should be exist."
}

variable "product_name" {
  type        = string
  default     = null
  description = "(Optional) The name of the product for IDH deployment."
}

variable "application_insights_name" {
  description = "The ID of the Application Insights to be linked to the Function App."
  type        = string
}

variable "application_insights_rg" {
  description = "The RG of the Application Insights to be linked to the Function App."
  type        = string
}

variable "schemas" {
  description = "Runbook schemas to seed into the RunbookSchemas table, as a YAML document (JSON is also accepted, being valid YAML)."
  type        = string
  validation {
    condition = alltrue([
      for k, v in yamldecode(var.schemas) : (
        length(setsubtract(keys(v), ["partition_key", "entity"])) == 0 &&

        alltrue([
          for item in v.entity : (
            length(setsubtract(keys(item), [
              "id", "name", "description", "runbook", "run_args", "worker", "oncall", "enabled", "tags", "require_approval", "aks_login_required", "aks_cluster_name", "aks_resource_group", "aks_namespace", "group", "team"
            ])) == 0 &&
            item.id != "" && item.name != "" && item.runbook != "" && item.worker != "" &&
            can(tobool(lookup(item, "oncall", true))) &&
            can(tobool(lookup(item, "require_approval", false))) &&
            can(tobool(lookup(item, "aks_login_required", false)))
          )
        ])
      )
    ])
    error_message = "The schema contains invalid keys or empty required fields (id, name, runbook, worker)."
  }
}

variable "schedules" {
  description = "Schedules to seed into the CloudoSchedules table, as a YAML document (JSON is also accepted, being valid YAML)."
  type        = string
  default     = "{}"
  validation {
    condition = alltrue([
      for k, v in yamldecode(var.schedules) : (
        length(setsubtract(keys(v), ["partition_key", "entity"])) == 0 &&
        alltrue([
          for item in v.entity : (
            length(setsubtract(keys(item), [
              "name", "cron", "runbook", "run_args", "queue", "worker_pool", "enabled", "oncall", "team", "severity"
            ])) == 0 &&
            item.name != "" && item.cron != "" && item.runbook != "" &&
            can(tobool(lookup(item, "enabled", true))) &&
            can(tobool(lookup(item, "oncall", true)))
          )
        ])
      )
    ])
    error_message = "The schedules definition contains invalid keys or empty required fields (name, cron, runbook)."
  }
}

variable "subscription_id" {
  type        = string
  description = "(Optional) The Azure subscription ID for resource permission scope."
  default     = ""
}

// Variables for custom role assignments
variable "custom_role_assignments" {
  description = "List of generic role assignments. Each element: { role = <role name or role_definition_id>, scope = <full scope>, principal_id = (optional) }"
  type = list(object({
    role         = string
    scope        = string
    principal_id = optional(string)
  }))
  default = []
}

variable "custom_roles_per_aks" {
  description = "Map of AKS key => list of role names (backward compatibility)"
  type        = map(list(string))
  default     = {}
}

variable "custom_roles_subscription" {
  description = "List of role names at subscription level (backward compatibility)"
  type        = list(string)
  default     = []
}

variable "github_repo_info" {
  type = object({
    repo_name    = string
    repo_branch  = optional(string, "main")
    repo_token   = optional(string, "")
    runbook_path = string
  })
  description = "A map containing GitHub repository information such as repo, branch, token."
  default = {
    repo_name    = "pagopa/payments-cloudo"
    repo_branch  = "main"
    repo_token   = ""
    runbook_path = "src/runbooks"
  }
}

variable "vnet_name" {
  description = "The name of the VNet in which the Subnet exists."
  type        = string
  default     = null
}

variable "vnet_rg" {
  description = "The name of the Resource Group in which the VNet exists."
  type        = string
  default     = null
}

variable "private_endpoint_dns_zone_name" {
  type = string
}

# variable "private_endpoint_subnet_id" {
#   type    = string
#   default = null
# }

variable "vpn_subnet_id" {
  type = string
}

variable "aks_integration" {
  type = map(object({
    cluster_id = string
  }))
  description = "Map of AKS cluster configurations including cluster_id"
  default     = {}
}

variable "orchestrator_image" {
  description = ""
  type = object({
    image_name        = string
    image_tag         = string
    registry_url      = string
    registry_username = optional(string)
    registry_password = optional(string)
  })
}

variable "ui_image" {
  description = ""
  type = object({
    image_name        = string
    image_tag         = string
    registry_url      = string
    registry_username = optional(string)
    registry_password = optional(string)
  })
}

variable "cloudo_agent_enabled" {
  type        = bool
  description = "Enable Cloudo AI Agent"
  default     = false
}

variable "agent_image" {
  description = "Docker image configuration for the Cloudo AI Agent (async runbook/alert triage via LLM). Only required when cloudo_agent_enabled = true."
  type = object({
    image_name        = optional(string, "")
    image_tag         = optional(string, "")
    registry_url      = optional(string, "")
    registry_username = optional(string)
    registry_password = optional(string)
  })
  default = {}
}

variable "cloudo_ui_tier" {
  type    = string
  default = "basic"
}

variable "cloudo_google_sso_integration_client_id" {
  type        = string
  description = "Cloudo SSO google client id."
}

variable "cloudo_function_tier" {
  type    = string
  default = "basic_private"
}

variable "enable_ui" {
  type        = bool
  description = "Enable UI App Service"
  default     = true
}

variable "workers_config" {
  description = ""
  type = object({
    workers = optional(map(
      string
    ), {})
    image_name        = string
    image_tag         = string
    registry_url      = string
    registry_username = optional(string)
    registry_password = optional(string)
  })
}

variable "fastapi_api_prefix" {
  type        = string
  description = "API prefix exposed by FastAPI applications."
  default     = "/api"
}

variable "orchestrator_fastapi_notification_concurrency" {
  type        = number
  description = "Concurrent workers for orchestrator notification queue polling."
  default     = 4
}

variable "orchestrator_fastapi_notification_batch_size" {
  type        = number
  description = "Max batch size per orchestrator notification queue poll."
  default     = 4
}

variable "orchestrator_fastapi_notification_visibility_timeout" {
  type        = number
  description = "Visibility timeout in seconds for orchestrator notification queue messages."
  default     = 300
}

variable "worker_fastapi_queue_concurrency" {
  type        = number
  description = "Concurrent workers for runbook queue polling in each worker app."
  default     = 4
}

variable "worker_fastapi_queue_batch_size" {
  type        = number
  description = "Max batch size per runbook queue poll in each worker app."
  default     = 4
}

variable "worker_fastapi_queue_visibility_timeout" {
  type        = number
  description = "Visibility timeout in seconds for worker queue messages."
  default     = 3600
}

variable "agent_fastapi_queue_batch_size" {
  type        = number
  description = "Max batch size per AI agent analysis queue poll."
  default     = 4
}

variable "agent_fastapi_queue_poll_seconds" {
  type        = number
  description = "Polling interval in seconds for the AI agent analysis queue."
  default     = 5
}

variable "agent_fastapi_queue_visibility_timeout" {
  type        = number
  description = "Visibility timeout in seconds for AI agent analysis queue messages."
  default     = 300
}

variable "autoscale_max_capacity" {
  default     = 1
  type        = number
  description = "(Optional) Autoscale settings max capacity."
}

# variable "service_plan_sku" {
#   type        = string
#   default     = "B1"
#   description = "(Required) The SKU for the plan. (Default: B1)"
# }

variable "key_vaults_integration" {
  type = map(object({
    name           = optional(string)
    resource_group = optional(string)
  }))
  default     = {}
  description = "List of key vaults to integrate on data reader RBAC Role."
}

variable "slack_integration" {
  description = "(Optional) Configuration for Slack integration including the authentication token and target channel. If not provided, Slack integration will be disabled."
  type = object({
    token   = string
    channel = optional(string)
  })
  default = {
    token   = ""
    channel = "#cloudo-test"
  }
}

variable "jsm_api_key" {
  description = "(Optional) The API key used for JSM integration to create and manage alerts. If not provided, JSM integration will be disabled."
  type        = string
  default     = ""
}

variable "team_jsm_api_keys" {
  description = "Team maps -> JSM API key (JSM_API_KEY_<TEAM>)"
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "team_slack_tokens" {
  description = "Team maps -> Slack token (SLACK_TOKEN_<TEAM>)"
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "team_slack_channels" {
  description = "Team maps -> Slack channel (SLACK_CHANNEL_<TEAM>)"
  type        = map(string)
  default     = {}
}

variable "routing_config" {
  description = "Routing configuration: defaults, teams and rules (when/then)"
  type = object({
    teams = optional(map(object({
      slack = optional(object({ channel = optional(string) }))
      jsm   = optional(object({ team = optional(string) }))
    })), {})
    rules = list(object({
      when = object({
        any                 = optional(string) # "*"
        finalOnly           = optional(bool)
        statusIn            = optional(list(string))
        resourceId          = optional(string)
        resourceGroup       = optional(string)
        resourceName        = optional(string)
        subscriptionId      = optional(string)
        namespace           = optional(string)
        alertRule           = optional(string)
        oncall              = optional(string)
        resourceGroupPrefix = optional(string)
        severityMin         = optional(string) # "Sev0..Sev4"
        severityMax         = optional(string) # "Sev0..Sev4"
      })
      then = list(object({
        type    = string # "slack" | "jsm"
        team    = optional(string)
        channel = optional(string)
        token   = optional(string)
        apiKey  = optional(string)
      }))
    }))
  })
  default = {
    teams = {}
    rules = []
  }
}


variable "approval_runbook" {
  description = "(Optional) Configuration for approval runbook settings including time-to-live in minutes and secret key for approval validation. If not provided, approval functionality will use default settings."
  type = object({
    ttl_min = optional(string)
  })
  default = {}
}

variable "tags" {
  description = "A mapping of tags to assign to the Function App."
  type        = map(string)
  default     = {}
}

# API Management Configuration
variable "api_management_name" {
  type        = string
  description = "The name of the API Management instance"
  default     = ""
}

variable "api_management_rg" {
  type        = string
  description = "The resource group name where API Management is deployed"
  default     = ""
}

variable "api_manager_hostname" {
  type        = string
  description = "The hostname of the API Manager (e.g., api.pagopa.it)"
  default     = ""
}

variable "api_management_allow_tracing" {
  type        = bool
  description = "Whether to allow tracing for the API Management instance"
  default     = false
}

variable "api_path" {
  type        = string
  description = "The APIM base path for the API (e.g., cloudo)"
  default     = "cloudo"
}

variable "api_product_ids" {
  type        = list(string)
  description = "List of product IDs to associate with the API"
  default     = []
}

variable "api_subscription_required" {
  type        = bool
  description = "Whether subscription is required for the API"
  default     = false
}

variable "api_backend_function_key" {
  type        = string
  description = "Function key injected by APIM when forwarding to backend"
  default     = ""
  sensitive   = true
}

variable "create_cloudo_product" {
  type        = bool
  description = "Whether to create a dedicated Cloudo APIM product"
  default     = true
}

variable "cloudo_product_display_name" {
  type        = string
  description = "Display name for the Cloudo APIM product"
  default     = "Cloudo Product"
}

variable "cloudo_apim_user_email" {
  type        = string
  description = "Optional email for APIM subscription user; if empty a safe example.com fallback is used"
  default     = ""
}
