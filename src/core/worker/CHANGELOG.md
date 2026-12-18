# Changelog

## [1.0.1](https://github.com/pagopa/payments-cloudo/compare/worker-v1.0.0...worker-v1.0.1) (2026-12-18)


### 🐛 Fixes

* add wget to worker Docker image ([#166](https://github.com/pagopa/payments-cloudo/issues/166)) ([275221b](https://github.com/pagopa/payments-cloudo/commit/275221b4cae3c180ea4b3f06a6d1b044cf054467))

## [1.0.0](https://github.com/pagopa/payments-cloudo/compare/worker-v0.27.0...worker-v1.0.0) (2026-12-18)


### ⚠ BREAKING CHANGES

* migrate orchestrator, worker and agent from Azure Functions to plain FastAPI containers on App Service ([#148](https://github.com/pagopa/payments-cloudo/issues/148))

### 🚀 Features

* run dev test scripts from a GitHub repo branch in Studio ([#145](https://github.com/pagopa/payments-cloudo/issues/145)) ([afbb69c](https://github.com/pagopa/payments-cloudo/commit/afbb69c637603136d8d9b55a03acbd1f653ccc8d))
* support multi-process uvicorn and speed up read routes under load ([#151](https://github.com/pagopa/payments-cloudo/issues/151)) ([848e8af](https://github.com/pagopa/payments-cloudo/commit/848e8af853a2cc888b4d4c09af5bcae9ff88299f))


### 🐛 Fixes

* [PAYMCLOUD-1420] Fix JSM action type check and silence third-party test warnings ([#155](https://github.com/pagopa/payments-cloudo/issues/155)) ([586e2af](https://github.com/pagopa/payments-cloudo/commit/586e2af30472953c6efc6bad4741507d54f8ad8d))


### 🧰 Refactoring

* migrate orchestrator, worker and agent from Azure Functions to plain FastAPI containers on App Service ([#148](https://github.com/pagopa/payments-cloudo/issues/148)) ([f7117e6](https://github.com/pagopa/payments-cloudo/commit/f7117e6bd11229742d5aba0c9cd326bfc8ee2c5f))

## [0.27.0](https://github.com/pagopa/payments-cloudo/compare/worker-v0.26.3...worker-v0.27.0) (2026-11-18)


### 🚀 Features

* [PAYMCLOUD-1517] run best-effort Azure login before every runbook and report auth status ([#132](https://github.com/pagopa/payments-cloudo/issues/132)) ([fce18c1](https://github.com/pagopa/payments-cloudo/commit/fce18c186dfd56d08b5740a5f643dd7cc18b3aac))

## [0.26.3](https://github.com/pagopa/payments-cloudo/compare/worker-v0.26.2...worker-v0.26.3) (2026-11-05)


### 🐛 Fixes

* [PAYMCLOUD-1479] prevent runbook execution hangs when stderr output is large ([#125](https://github.com/pagopa/payments-cloudo/issues/125)) ([bd40d00](https://github.com/pagopa/payments-cloudo/commit/bd40d00de16327f12205c75264b08b9caa587148))

## [0.26.2](https://github.com/pagopa/payments-cloudo/compare/worker-v0.26.1...worker-v0.26.2) (2026-10-23)


### 🧰 Refactoring

* [PAYMCLOUD-1412] Refactor cloudo apps in modules for clarity and maintainability ([#112](https://github.com/pagopa/payments-cloudo/issues/112)) ([c9dd115](https://github.com/pagopa/payments-cloudo/commit/c9dd1154b26bc98dc07b5fa5253e83866bbd3aa3))
