import { expect, it } from "vitest";
import type { Provider } from "../api/types";
import { eventTone, eventWords } from "../lib/providerEvents";
import { providerStatus } from "../lib/providerStatus";

type Case = [Provider["state"], Provider["breaker"], string, string, string];

const NOW = Date.parse("2026-12-15T10:00:00Z");
const checked = { health_check: true, last_seen: null };

it.each<Case>([
  ["unconfigured", "open", "Not configured", "off", "dashed"],
  ["disabled", "open", "Disabled", "off", "ring"],
  ["down", "closed", "Down", "bad", "filled"],
  ["up", "open", "Breaker open", "warn", "filled"],
  ["unknown", "open", "Breaker open", "warn", "filled"],
  ["up", "half_open", "Probing", "warn", "half"],
  ["up", "closed", "Up", "ok", "filled"],
  ["unknown", "closed", "Waiting for first check", "off", "faint"],
])("%s with the breaker %s reads %s", (state, breaker, label, tone, dot) => {
  expect(providerStatus({ state, breaker, consecutive_failures: 0, ...checked }, NOW)).toMatchObject({ label, tone, dot });
});

it.each([
  ["unknown", null, "No traffic yet", "off", "no health check, shown up after its first answer"],
  ["up", "2026-12-15T09:59:58Z", "Up", "ok", "no health check, last answer 2s ago"],
  ["up", "2026-12-15T09:30:00Z", "No recent traffic", "off", "no health check, last answer 30m ago"],
] as const)("a provider without health check in state %s, last answer %s, reads %s", (state, last_seen, label, tone, detail) => {
  expect(providerStatus({ state, breaker: "closed", consecutive_failures: 0, health_check: false, last_seen }, NOW)).toEqual({
    label, tone, dot: expect.any(String), detail,
  });
});

it("keeps Down first and names the breaker in the detail", () => {
  expect(providerStatus({ state: "down", breaker: "open", consecutive_failures: 1234, ...checked }, NOW)).toMatchObject({
    label: "Down",
    detail: "breaker open, 1,234 failures in a row",
  });
  expect(providerStatus({ state: "down", breaker: "half_open", consecutive_failures: 0, ...checked }, NOW).detail).toBe("breaker half-open");
});

it("does not repeat the breaker when the label already says it", () => {
  expect(providerStatus({ state: "up", breaker: "half_open", consecutive_failures: 2, ...checked }, NOW).detail).toBe("2 failures in a row");
  expect(providerStatus({ state: "up", breaker: "open", consecutive_failures: 0, ...checked }, NOW).detail).toBe("");
});

it("says 1 failure, not 1 failures", () => {
  expect(providerStatus({ state: "up", breaker: "closed", consecutive_failures: 1, ...checked }, NOW).detail).toBe("1 failure in a row");
});

it.each([
  ["down", "Marked down", "bad"],
  ["up", "Back up", "ok"],
  ["breaker_open", "Breaker opened", "bad"],
  ["breaker_half_open", "Breaker probing", "ok"],
  ["breaker_closed", "Breaker closed", "ok"],
  ["disabled", "Disabled by admin", "off"],
  ["enabled", "Enabled by admin", "off"],
  ["something_new", "Something new", "off"],
])("event %s reads %s", (event, words, tone) => {
  expect(eventWords(event)).toBe(words);
  expect(eventTone(event)).toBe(tone);
});
