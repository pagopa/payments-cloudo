// Ramp the arrival rate until it breaks; the run aborts once p95 > 3s or
// errors > 10%, and the summary shows how far it got.
import { assertSafeTarget, reads, trigger, summaryText } from "./lib/common.js";

const START = Number(__ENV.START_RATE || 10);
const PEAK = Number(__ENV.PEAK_RATE || 200);

export const options = {
  scenarios: {
    ramp: {
      executor: "ramping-arrival-rate",
      startRate: START,
      timeUnit: "1s",
      preAllocatedVUs: 100,
      maxVUs: 1000,
      stages: [
        { target: START, duration: "30s" },
        { target: Math.round(PEAK / 4), duration: "1m" },
        { target: Math.round(PEAK / 2), duration: "1m" },
        { target: PEAK, duration: "2m" },
        { target: 0, duration: "30s" },
      ],
    },
  },
  thresholds: {
    http_req_duration: [
      { threshold: "p(95)<3000", abortOnFail: true, delayAbortEval: "20s" },
    ],
    http_req_failed: [
      { threshold: "rate<0.10", abortOnFail: true, delayAbortEval: "20s" },
    ],
  },
};

export function setup() {
  assertSafeTarget();
}

export default function () {
  const r = Math.random();
  if (r < 0.2) trigger();
  else if (r < 0.6) reads.logs();
  else if (r < 0.8) reads.workers();
  else reads.schemas();
}

export function handleSummary(data) {
  return { stdout: summaryText(data, `STRESS ${START}->${PEAK}/s`) };
}
