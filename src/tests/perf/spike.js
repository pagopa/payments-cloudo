// Alert storm: quiet baseline, sudden burst of Trigger calls, then recovery.
// Checks the system drains the burst and latency returns to baseline.
import { assertSafeTarget, reads, trigger, summaryText } from "./lib/common.js";

const BURST = Number(__ENV.BURST_RATE || 100);

export const options = {
  scenarios: {
    storm: {
      executor: "ramping-arrival-rate",
      startRate: 2,
      timeUnit: "1s",
      preAllocatedVUs: 100,
      maxVUs: 800,
      stages: [
        { target: 2, duration: "30s" },
        { target: BURST, duration: "10s" },
        { target: BURST, duration: "1m" },
        { target: 2, duration: "10s" },
        { target: 2, duration: "1m" },
      ],
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.05"],
    http_req_duration: ["p(95)<3000"],
  },
};

export function setup() {
  assertSafeTarget();
}

export default function () {
  if (Math.random() < 0.9) trigger();
  else reads.logs();
}

export function handleSummary(data) {
  return { stdout: summaryText(data, `SPIKE burst ${BURST}/s`) };
}
