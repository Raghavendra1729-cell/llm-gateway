import { expect, it } from "vitest";
import type { Provider } from "../api/types";
import { eventTone, eventWords } from "../lib/providerEvents";
import { providerStatus } from "../lib/providerStatus";

type Case = [Provider["state"], Provider["breaker"], string, string, string];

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
  expect(providerStatus({ state, breaker, consecutive_failures: 0 })).toMatchObject({ label, tone, dot });
});

it("keeps Down first and names the breaker in the detail", () => {
  expect(providerStatus({ state: "down", breaker: "open", consecutive_failures: 1234 })).toMatchObject({
    label: "Down",
    detail: "breaker open, 1,234 failures in a row",
  });
  expect(providerStatus({ state: "down", breaker: "half_open", consecutive_failures: 0 }).detail).toBe("breaker half-open");
});

it("does not repeat the breaker when the label already says it", () => {
  expect(providerStatus({ state: "up", breaker: "half_open", consecutive_failures: 2 }).detail).toBe("2 failures in a row");
  expect(providerStatus({ state: "up", breaker: "open", consecutive_failures: 0 }).detail).toBe("");
});

it("says 1 failure, not 1 failures", () => {
  expect(providerStatus({ state: "up", breaker: "closed", consecutive_failures: 1 }).detail).toBe("1 failure in a row");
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
