# Changelog

## [1.0.0](https://github.com/pagopa/payments-cloudo/compare/ui-v0.22.0...ui-v1.0.0) (2026-12-18)


### ⚠ BREAKING CHANGES

* migrate orchestrator, worker and agent from Azure Functions to plain FastAPI containers on App Service ([#148](https://github.com/pagopa/payments-cloudo/issues/148))

### 🚀 Features

* [PAYMCLOUD-1625] Implement maintenance mode that routes runbooks instead of executing them ([#159](https://github.com/pagopa/payments-cloudo/issues/159)) ([ffeafdb](https://github.com/pagopa/payments-cloudo/commit/ffeafdb77d65a8c5c11d4da7572bf6432c7b3de2))
* [PAYMCLOUD-1628] add admin Backoffice console and widen UI page layouts ([#161](https://github.com/pagopa/payments-cloudo/issues/161)) ([b124412](https://github.com/pagopa/payments-cloudo/commit/b124412bca9833e47ebff79f05c4dc94026a556a))
* add filters and sortable columns to the schedules page ([#163](https://github.com/pagopa/payments-cloudo/issues/163)) ([912309f](https://github.com/pagopa/payments-cloudo/commit/912309fe268237f47af05e3b9c14c3b1d3dff8ce))
* redesign analytics page and fetch all log entries ([#160](https://github.com/pagopa/payments-cloudo/issues/160)) ([5ddfc4c](https://github.com/pagopa/payments-cloudo/commit/5ddfc4c67a784c353cfe2d15974e1639a0c9f732))
* run dev test scripts from a GitHub repo branch in Studio ([#145](https://github.com/pagopa/payments-cloudo/issues/145)) ([afbb69c](https://github.com/pagopa/payments-cloudo/commit/afbb69c637603136d8d9b55a03acbd1f653ccc8d))


### 🐛 Fixes

* correct inverted schedule toggle button tooltip ([#152](https://github.com/pagopa/payments-cloudo/issues/152)) ([94246a3](https://github.com/pagopa/payments-cloudo/commit/94246a35ab9fe860aa0a4ed238d7f6b90fce6933))
* harden orchestrator auth, endpoints and input handling ([#158](https://github.com/pagopa/payments-cloudo/issues/158)) ([30d5055](https://github.com/pagopa/payments-cloudo/commit/30d50551bdd1cb063ccef763d3a05e7441733d1f))


### 🧰 Refactoring

* migrate orchestrator, worker and agent from Azure Functions to plain FastAPI containers on App Service ([#148](https://github.com/pagopa/payments-cloudo/issues/148)) ([f7117e6](https://github.com/pagopa/payments-cloudo/commit/f7117e6bd11229742d5aba0c9cd326bfc8ee2c5f))

## [0.22.0](https://github.com/pagopa/payments-cloudo/compare/ui-v0.21.2...ui-v0.22.0) (2026-11-18)


### 🚀 Features

* [PAYMCLOUD-1517] run best-effort Azure login before every runbook and report auth status ([#132](https://github.com/pagopa/payments-cloudo/issues/132)) ([fce18c1](https://github.com/pagopa/payments-cloudo/commit/fce18c186dfd56d08b5740a5f643dd7cc18b3aac))
* [PAYMCLOUD-1522] add schedule severity and read-only view for Terraform-managed schedules ([#138](https://github.com/pagopa/payments-cloudo/issues/138)) ([f56640c](https://github.com/pagopa/payments-cloudo/commit/f56640ca1067bcc068978f0a5edb0f85365d4cb1))
* [PAYMCLOUD-1534] add "Run Now" for schedules and modal confirmation for schema runs ([#142](https://github.com/pagopa/payments-cloudo/issues/142)) ([4ca510e](https://github.com/pagopa/payments-cloudo/commit/4ca510eb870498c7d0f8c7f1fef92d57be196786))


### 🐛 Fixes

* correct schedule toggle button icon, color and tooltip state ([#133](https://github.com/pagopa/payments-cloudo/issues/133)) ([16b22f5](https://github.com/pagopa/payments-cloudo/commit/16b22f539a352587da759653f248a001541ee46e))
* render object values in execution info panel as expandable JSON ([#137](https://github.com/pagopa/payments-cloudo/issues/137)) ([29102e5](https://github.com/pagopa/payments-cloudo/commit/29102e5ad94fc9fd77086b8a1a291043bdd4a480))

## [0.21.2](https://github.com/pagopa/payments-cloudo/compare/ui-v0.21.1...ui-v0.21.2) (2026-11-05)


### 🐛 Fixes

* [PAYMCLOUD-1417] Implement confirmation modal for empty routing rules ([#122](https://github.com/pagopa/payments-cloudo/issues/122)) ([b264c65](https://github.com/pagopa/payments-cloudo/commit/b264c65d2708a76ca4b97953924ae8eecef2d255))

## [0.21.1](https://github.com/pagopa/payments-cloudo/compare/ui-v0.21.0...ui-v0.21.1) (2026-10-23)


### 🧰 Refactoring

* [PAYMCLOUD-1412] Refactor cloudo apps in modules for clarity and maintainability ([#112](https://github.com/pagopa/payments-cloudo/issues/112)) ([c9dd115](https://github.com/pagopa/payments-cloudo/commit/c9dd1154b26bc98dc07b5fa5253e83866bbd3aa3))
