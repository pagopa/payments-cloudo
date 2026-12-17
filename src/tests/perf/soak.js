// Moderate constant load for a long time: memory leaks, thread/poller
// stalls, table growth effects. Compare first vs last minutes in the report.
import { assertSafeTarget, reads, trigger, summaryText } from "./lib/common.js";

const RATE = Number(__ENV.RATE || 10);

export const options = {
  scenarios: {
    soak: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: __ENV.DURATION || "30m",
      preAllocatedVUs: 30,
      maxVUs: 200,
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<1000"],
  },
};

export function setup() {
  assertSafeTarget();
}

export default function () {
  const r = Math.random();
  if (r < 0.1) trigger();
  else if (r < 0.6) reads.logs();
  else if (r < 0.8) reads.workers();
  else reads.schemas();
}

export function handleSummary(data) {
  return { stdout: summaryText(data, `SOAK ${RATE}/s`) };
}
