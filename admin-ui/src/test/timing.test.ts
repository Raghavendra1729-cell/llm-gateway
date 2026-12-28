import { expect, it } from "vitest";
import { percentile, providerMs, timeSplit } from "../lib/timing";

it("splits the time of several requests into gateway and provider", () => {
  const rows = [{ total_ms: 600, gateway_ms: 1 }, { total_ms: 400, gateway_ms: 4 }, { total_ms: 1000, gateway_ms: 5 }];
  expect(timeSplit(rows)).toEqual({ gatewayMedian: 4, providerMedian: 599, share: 0.005 });
});

it("takes the lower middle value of an even number of requests", () => {
  expect(timeSplit([{ total_ms: 100, gateway_ms: 2 }, { total_ms: 200, gateway_ms: 6 }])).toMatchObject({ gatewayMedian: 2, providerMedian: 98 });
});

it("has nothing to say without any measured time", () => {
  expect(timeSplit([])).toBeNull();
  expect(timeSplit([{ total_ms: 0, gateway_ms: 0 }])).toBeNull();
});

it("never shows a negative wait", () => {
  expect(providerMs({ total_ms: 1, gateway_ms: 2 })).toBe(0);
});

it("takes a percentile from the values themselves", () => {
  const values = Array.from({ length: 20 }, (_, index) => 20 - index);
  expect(percentile(values, 0.95)).toBe(19);
  expect(percentile([7], 0.95)).toBe(7);
  expect(percentile([], 0.95)).toBeNull();
});
