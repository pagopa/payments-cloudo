// 1 VU, one pass over every read endpoint: is the stack alive and sane?
import { sleep } from "k6";
import { assertSafeTarget, reads, trigger, summaryText } from "./lib/common.js";

export const options = {
  vus: 1,
  iterations: 5,
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<800"],
  },
};

export function setup() {
  assertSafeTarget();
}

export default function () {
  Object.values(reads).forEach((fn) => fn());
  trigger();
  sleep(0.5);
}

export function handleSummary(data) {
  return { stdout: summaryText(data, "SMOKE") };
}
