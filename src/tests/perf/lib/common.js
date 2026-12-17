import http from "k6/http";
import { check, fail } from "k6";
import { Trend } from "k6/metrics";

export const BASE_URL = (__ENV.BASE_URL || "http://localhost:7071/api").replace(
  /\/$/,
  "",
);
export const CLOUDO_KEY = __ENV.CLOUDO_KEY || "local";
// Trigger with this schema id. Default matches no schema (unmatched-alert path).
export const TRIGGER_ID = __ENV.TRIGGER_ID || "perf-unmatched";

// Per-endpoint latency, so reports show which route degrades first.
// k6 requires metrics to be created in the init context, so declare them all here.
const ROUTES = [
  "healthz",
  "features",
  "workers",
  "runbooks",
  "schemas",
  "teams",
  "logs_query",
  "audit",
  "trigger",
];
const trends = Object.fromEntries(
  ROUTES.map((r) => [r, new Trend(`route_${r}`, true)]),
);
function trend(name) {
  return trends[name];
}
// Log the first unexpected response per route/status (per VU) with a body
// snippet, so a failing route is identifiable without re-running.
const seenErrors = new Set();
function reportUnexpected(name, res) {
  const key = `${name}:${res.status}`;
  if (seenErrors.has(key)) return;
  seenErrors.add(key);
  console.warn(
    `[unexpected] ${name} -> ${res.status} ${String(res.body || "").slice(
      0,
      160,
    )}`,
  );
}

// Guard: these tests write to tables/queues and can start real runbooks.
export function assertSafeTarget() {
  const local =
    /^https?:\/\/(localhost|127\.0\.0\.1|host\.docker\.internal)/.test(
      BASE_URL,
    );
  if (!local && __ENV.ALLOW_REMOTE !== "true") {
    fail(
      `BASE_URL=${BASE_URL} is not local. Set ALLOW_REMOTE=true to run against it.`,
    );
  }
}

export function headers(extra = {}) {
  return {
    "x-cloudo-key": CLOUDO_KEY,
    "x-cloudo-user": "perf-test",
    "Content-Type": "application/json",
    Accept: "application/json",
    ...extra,
  };
}

export function call(name, method, path, body, expected = [200]) {
  const res = http.request(
    method,
    `${BASE_URL}${path}`,
    body ? JSON.stringify(body) : null,
    { headers: headers(), tags: { route: name }, timeout: "30s" },
  );
  trend(name).add(res.timings.duration);
  if (!expected.includes(res.status)) reportUnexpected(name, res);
  check(res, {
    [`${name} ${expected.join("/")}`]: (r) => expected.includes(r.status),
  });
  return res;
}

// Logs are partitioned by YYYYMMDD in Europe/Rome. Computed by hand (CET/CEST)
// because k6 has no reliable Intl timezone support. Override with PARTITION_KEY.
function lastSundayUtc(year, month) {
  const d = new Date(Date.UTC(year, month + 1, 0, 1)); // last day, 01:00 UTC
  d.setUTCDate(d.getUTCDate() - d.getUTCDay());
  return d.getTime();
}
function romePartitionKey() {
  if (__ENV.PARTITION_KEY) return __ENV.PARTITION_KEY;
  const now = new Date();
  const y = now.getUTCFullYear();
  const dst = now >= lastSundayUtc(y, 2) && now < lastSundayUtc(y, 9);
  const rome = new Date(now.getTime() + (dst ? 2 : 1) * 3600 * 1000);
  const p = (n) => String(n).padStart(2, "0");
  return `${rome.getUTCFullYear()}${p(rome.getUTCMonth() + 1)}${p(
    rome.getUTCDate(),
  )}`;
}

export const reads = {
  healthz: () => call("healthz", "GET", "/healthz"),
  features: () => call("features", "GET", "/features"),
  workers: () => call("workers", "GET", "/workers"),
  runbooks: () => call("runbooks", "GET", "/runbooks/list"),
  schemas: () => call("schemas", "GET", "/schemas"),
  teams: () => call("teams", "GET", "/teams"),
  // CACHE_BUST=true makes every request unique, so the server cache can't hide the scan cost.
  logs: () =>
    call(
      "logs_query",
      "GET",
      `/logs/query?partitionKey=${romePartitionKey()}&latestOnly=true${
        __ENV.CACHE_BUST === "true" ? `&_=${Math.random()}` : ""
      }`,
    ),
  audit: () => call("audit", "GET", "/audit"),
};

// Azure Monitor shaped alert: gives the alert a resource name, otherwise the
// Receiver drops the routed status ("Missing required fields: ['name']").
function azureMonitorAlert() {
  return {
    schemaId: "azureMonitorCommonAlertSchema",
    data: {
      essentials: {
        alertId: `/subscriptions/perf/providers/alerts/${TRIGGER_ID}`,
        alertRule: TRIGGER_ID,
        severity: "Sev3",
        monitorCondition: "Fired",
        alertTargetIDs: [
          "/subscriptions/00000000-0000-0000-0000-000000000000/resourcegroups/perf-rg/providers/microsoft.compute/virtualmachines/perf-vm",
        ],
      },
      alertContext: {},
    },
  };
}

export function trigger() {
  return call(
    "trigger",
    "POST",
    `/Trigger?id=${encodeURIComponent(TRIGGER_ID)}`,
    azureMonitorAlert(),
    [200, 202, 404],
  );
}

export function summaryText(data, title) {
  const m = data.metrics;
  const v = (k, s) =>
    m[k] && m[k].values[s] !== undefined ? m[k].values[s] : NaN;
  const lines = [
    `\n=== ${title} ===`,
    `requests : ${v("http_reqs", "count")} (${v("http_reqs", "rate").toFixed(
      1,
    )}/s)`,
    `failed   : ${(v("http_req_failed", "rate") * 100).toFixed(2)}%`,
    `latency  : avg ${v("http_req_duration", "avg").toFixed(0)}ms | p95 ${v(
      "http_req_duration",
      "p(95)",
    ).toFixed(0)}ms | p99 ${v("http_req_duration", "p(99)").toFixed(
      0,
    )}ms | max ${v("http_req_duration", "max").toFixed(0)}ms`,
    "per route (p95):",
  ];
  Object.keys(m)
    .filter((k) => k.startsWith("route_"))
    .sort()
    .forEach((k) =>
      lines.push(
        `  ${k.slice(6).padEnd(12)} ${m[k].values["p(95)"].toFixed(0)}ms`,
      ),
    );
  return lines.join("\n") + "\n";
}
