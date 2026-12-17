// Realistic mix at constant arrival rate (open model: latency growth can't
// throttle the load). ~85% dashboard reads, ~15% Trigger.
// Set CACHE_BUST=true to bypass the server-side response cache on logs_query.
import { sleep } from "k6";
import { assertSafeTarget, reads, trigger, summaryText } from "./lib/common.js";

const RATE = Number(__ENV.RATE || 20); // iterations per second
const DURATION = __ENV.DURATION || "3m";

export const options = {
  summaryTrendStats: ["avg", "min", "med", "max", "p(90)", "p(95)", "p(99)"],
  scenarios: {
    mixed: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: 50,
      maxVUs: 300,
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<1000", "p(99)<2500"],
    "http_req_duration{route:trigger}": ["p(95)<1500"],
    "http_req_duration{route:logs_query}": ["p(95)<1500"],
    dropped_iterations: ["count==0"],
  },
};

export function setup() {
  assertSafeTarget();
}

export default function () {
  const r = Math.random();
  if (r < 0.15) trigger();
  else if (r < 0.25) reads.logs();
  else if (r < 0.45) reads.workers();
  else if (r < 0.6) reads.schemas();
  else if (r < 0.72) reads.runbooks();
  else if (r < 0.82) reads.teams();
  else if (r < 0.9) reads.audit();
  else reads.healthz();
  sleep(0.1);
}

export function handleSummary(data) {
  return { stdout: summaryText(data, `LOAD ${RATE}/s x ${DURATION}`) };
}
