locals {
  schemas_entities = flatten([
    for partition, k in yamldecode(var.schemas) :
    [
      for item in k.entity :
      {
        entity        = item
        partition_key = k.partition_key
      }
    ]
    ]
  )

  schedules_entities = flatten([
    for schedule_group, k in yamldecode(var.schedules) :
    [
      for item in k.entity :
      {
        schedule_key  = "${schedule_group}:${item.name}"
        entity        = item
        partition_key = k.partition_key
      }
    ]
    ]
  )
}

resource "random_uuid" "schema_ids" {
  for_each = {
    for i in local.schemas_entities : i.entity.id => i
  }
}

resource "azurerm_storage_table_entity" "schemas" {
  for_each = {
    for i in local.schemas_entities : i.entity.id => i
  }

  storage_table_id = var.schemas_table_id

  partition_key = each.value.partition_key
  row_key       = random_uuid.schema_ids[each.key].result

  entity = merge(
    each.value.entity,
    {
      enabled            = tostring(try(tobool(lookup(each.value.entity, "enabled", true)), true))
      oncall             = tostring(try(tobool(lookup(each.value.entity, "oncall", true)), true))
      require_approval   = tostring(try(tobool(lookup(each.value.entity, "require_approval", false)), false))
      aks_login_required = tostring(try(tobool(lookup(each.value.entity, "aks_login_required", false)), false))
      aks_cluster_name   = lookup(each.value.entity, "aks_cluster_name", "")
      aks_resource_group = lookup(each.value.entity, "aks_resource_group", "")
      aks_namespace      = lookup(each.value.entity, "aks_namespace", "")
      group              = lookup(each.value.entity, "group", null) == null ? "-" : each.value.entity.group
      tags               = lookup(each.value.entity, "tags", null) == null ? "terraform" : contains(split(",", each.value.entity.tags), "terraform") ? each.value.entity.tags : "${each.value.entity.tags},terraform"
      team               = lookup(each.value.entity, "team", "default")
    },
    {
      "enabled@odata.type"            = "Edm.Boolean"
      "oncall@odata.type"             = "Edm.Boolean"
      "require_approval@odata.type"   = "Edm.Boolean"
      "aks_login_required@odata.type" = "Edm.Boolean"
    }
  )
}

resource "random_uuid" "schedule_ids" {
  for_each = {
    for i in local.schedules_entities :
    i.schedule_key => i
  }
}

resource "azurerm_storage_table_entity" "schedules" {
  for_each = {
    for i in local.schedules_entities :
    i.schedule_key => i
  }

  storage_table_id = var.schedules_table_id
  partition_key    = each.value.partition_key
  row_key          = random_uuid.schedule_ids[each.key].result

  # See the comment on azurerm_storage_table_entity.schemas above: boolean
  # fields need an explicit "<prop>@odata.type" = "Edm.Boolean" sibling key
  # or they get stored (and keep drifting back) as plain strings.
  entity = merge(
    each.value.entity,
    {
      id         = random_uuid.schedule_ids[each.key].result
      enabled    = tostring(try(tobool(lookup(each.value.entity, "enabled", true)), true))
      oncall     = tostring(try(tobool(lookup(each.value.entity, "oncall", true)), true))
      run_args   = lookup(each.value.entity, "run_args", "")
      last_run   = ""
      managed_by = "terraform"
      locked     = tostring(true)
      team       = lookup(each.value.entity, "team", "default")
      severity   = lookup(each.value.entity, "severity", "")
    },
    {
      "enabled@odata.type" = "Edm.Boolean"
      "oncall@odata.type"  = "Edm.Boolean"
      "locked@odata.type"  = "Edm.Boolean"
    }
  )

  lifecycle {
    ignore_changes = [entity["last_run"]]
  }
}
