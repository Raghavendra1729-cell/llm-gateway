import { expect, it } from "vitest";
import { providerMs, timeShare } from "../lib/timing";

it("splits the time of several requests into gateway and provider", () => {
  const rows = [{ total_ms: 400, gateway_ms: 4 }, { total_ms: 600, gateway_ms: 1 }];
  expect(timeShare(rows)).toEqual({ count: 2, totalMs: 1000, gatewayMs: 5, providerMs: 995, share: 0.005 });
});

it("has nothing to say without any measured time", () => {
  expect(timeShare([])).toBeNull();
  expect(timeShare([{ total_ms: 0, gateway_ms: 0 }])).toBeNull();
});

it("never shows a negative wait", () => {
  expect(providerMs({ total_ms: 1, gateway_ms: 2 })).toBe(0);
});
