import { expect, it } from "vitest";
import type { TryResult } from "../api/public";
import { stepsFor } from "../lib/route";

const result = (change: Partial<TryResult>): TryResult => ({
  request: { model: "demo-fast" }, status: 200, took_ms: 300, gateway_ms: null, provider_ms: null, body: {},
  headers: { "x-gateway-provider": "sim-a", "x-gateway-failovers": "0", "x-ratelimit-remaining-requests": "59", "x-ratelimit-remaining-tokens": "19995" },
  ...change,
});

const states = (change: Partial<TryResult>) => stepsFor(result(change)).map((step) => step.state);
const failed = (status: number, code: string) => states({ status, headers: {}, body: { error: { code } } });

it("passes every step of an answered request and reads the limits from the headers", () => {
  const steps = stepsFor(result({}));
  expect(steps.map((step) => step.state)).toEqual(["passed", "passed", "passed", "passed", "passed"]);
  expect(steps[2]!.note).toBe("59 requests and 19,995 tokens left.");
  expect(steps[4]!.note).toBe("HTTP 200 in 300 ms.");
});

it("leaves out the limits it was not told", () => {
  expect(stepsFor(result({ headers: { "x-gateway-provider": "sim-a" } }))[2]!.note).toBe("There is room.");
});

it("marks the provider step when the first provider failed", () => {
  const steps = stepsFor(result({ headers: { "x-gateway-provider": "sim-b", "x-gateway-failovers": "1" } }));
  expect(steps[3]).toEqual({ name: "Provider", state: "rerouted", note: "The first one failed, sim-b answered." });
});

it.each([
  [401, "invalid_api_key", 0],
  [400, "invalid_request", 1],
  [429, "rate_limit_exceeded", 2],
  [503, "limiter_unavailable", 2],
  [502, "upstream_error", 3],
  [500, "", 3],
])("stops a %i %s at step %i", (status, code, index) => {
  const found = failed(status, code);
  expect(found.indexOf("stopped")).toBe(index);
  expect(found.slice(index + 1, 4).every((state) => state === "skipped")).toBe(true);
  expect(found[4]).toBe("stopped");
});
