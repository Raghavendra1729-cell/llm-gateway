import { expect, it } from "vitest";
import { LIVE_METRICS_URL, headerLinks } from "../lib/links";

it("shows the metrics link only when its address is set", () => {
  const labels = headerLinks.map((link) => link.label);
  expect(labels.includes("Live metrics")).toBe(LIVE_METRICS_URL !== "");
  expect(headerLinks.every((link) => link.href.startsWith("https://"))).toBe(true);
});
