// One step of the load test: a constant request rate against either the mock directly or
// the gateway in front of it. run.sh calls this once per rate and target.
import http from "k6/http";
import { Counter } from "k6/metrics";

const target = __ENV.TARGET || "gateway";
if (target !== "direct" && target !== "gateway") throw new Error(`TARGET must be direct or gateway, not ${target}`);
if (target === "gateway" && !__ENV.GATEWAY_KEY) throw new Error("GATEWAY_KEY is not set");
const rate = Number(__ENV.RATE || 50);
const preAllocated = Math.max(20, rate);
const duration = __ENV.DURATION || "30s";
const url =
  target === "direct"
    ? `${__ENV.MOCK_URL || "http://localhost:9100"}/v1/chat/completions`
    : `${__ENV.GATEWAY_URL || "http://localhost:8100"}/v1/chat/completions`;

export const options = {
  scenarios: {
    steady: {
      executor: "constant-arrival-rate",
      rate,
      timeUnit: "1s",
      duration,
      gracefulStop: __ENV.GRACEFUL_STOP || "30s",
      preAllocatedVUs: preAllocated,
      // A request stuck for 10 s at 50 rps needs about 500 VUs, so failure.sh raises this.
      maxVUs: Math.max(preAllocated, Number(__ENV.MAX_VUS || rate * 4)),
    },
  },
  summaryTrendStats: ["p(50)", "p(90)", "p(99)", "max"],
};

const body = JSON.stringify({
  model: target === "direct" ? "mock-1" : "mock",
  messages: [{ role: "user", content: "Rewrite this question for search: how does cancel work" }],
  max_tokens: 16,
});

const headers = { "Content-Type": "application/json" };
if (target === "gateway") headers.Authorization = `Bearer ${__ENV.GATEWAY_KEY}`;

const statusCounters = { 200: new Counter("status_200"), 429: new Counter("status_429"), 503: new Counter("status_503") };
const otherStatus = new Counter("status_other");

export default function () {
  const res = http.post(url, body, { headers });
  (statusCounters[res.status] || otherStatus).add(1);
}

export function handleSummary(data) {
  const metric = (name) => (data.metrics[name] ? data.metrics[name].values : {});
  const d = metric("http_req_duration");
  const out = {
    target,
    rate,
    duration,
    requests: metric("http_reqs").count || 0,
    failed_rate: metric("http_req_failed").rate || 0,
    dropped: metric("dropped_iterations").count || 0,
    p50_ms: d["p(50)"],
    p90_ms: d["p(90)"],
    p99_ms: d["p(99)"],
    max_ms: d.max,
    status: Object.fromEntries(
      ["200", "429", "503", "other"].map((code) => [code, metric(`status_${code}`).count || 0]),
    ),
  };
  return { stdout: JSON.stringify(out) + "\n" };
}
