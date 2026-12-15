import { expect, it } from "vitest";
import { formatMs, formatNumber, relativeTime, shortId } from "../lib/format";

it("groups thousands", () => {
  expect(formatNumber(1234567)).toBe("1,234,567");
});

it("shows milliseconds below one second and seconds above", () => {
  expect(formatMs(null)).toBe("–");
  expect(formatMs(87.4)).toBe("87 ms");
  expect(formatMs(999)).toBe("999 ms");
  expect(formatMs(1500)).toBe("1.5 s");
  expect(formatMs(12345)).toBe("12.35 s");
});

it("says dash when there is no time", () => {
  expect(relativeTime(null, 0)).toBe("–");
  expect(relativeTime("2026-12-14T10:00:00Z", Date.parse("2026-12-14T10:05:30Z"))).toBe("5m ago");
});

it("truncates long ids with an ellipsis", () => {
  expect(shortId("short")).toBe("short");
  expect(shortId("req-1-aaaaaaaaaaaa")).toBe("req-1-aaaaaa…");
});
