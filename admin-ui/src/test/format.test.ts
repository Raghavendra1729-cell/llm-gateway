import { expect, it } from "vitest";
import { formatAdded, formatCount, formatMinute, formatMs, formatNumber, formatShare, formatTime, formatWait, fullTime, relativeTime, sentence, shortId } from "../lib/format";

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

it("shows the time alone for today and adds the day otherwise", () => {
  const now = new Date(2026, 11, 15, 12, 0, 0).getTime();
  expect(formatTime(new Date(2026, 11, 15, 9, 5, 7).toISOString(), now)).toBe("09:05:07");
  expect(formatTime(new Date(2026, 11, 14, 23, 59, 1).toISOString(), now)).toBe("14 Dec 23:59:01");
  expect(formatTime(new Date(2025, 0, 2, 3, 4, 5).toISOString(), now)).toBe("2 Jan 2025 03:04:05");
});

it("names the time zone in the full time", () => {
  expect(fullTime("2026-12-15T09:05:07Z")).toMatch(/2026.*\d\d:\d\d:\d\d \S+/);
});

it("says under one for a rounded down 0, and does not round a small share to 0", () => {
  expect(formatAdded(0)).toBe("< 1 ms");
  expect(formatAdded(3)).toBe("3 ms");
  expect(formatShare(0)).toBe("under 1%");
  expect(formatShare(0.0049)).toBe("under 1%");
  expect(formatShare(0.0123)).toBe("1.2%");
});

it.each([[42, "42 s"], [60, "1 min"], [95, "1 min 35 s"], [3600, "1 h"], [19_330, "5 h 22 min"]])("formats a wait of %i s", (seconds, text) => {
  expect(formatWait(seconds)).toBe(text);
});

it("turns an API message into a sentence", () => {
  expect(sentence("try again soon")).toBe("Try again soon.");
  expect(sentence("Done.")).toBe("Done.");
});

it("counts one thing without an s", () => {
  expect(formatCount(1, "request")).toBe("1 request");
  expect(formatCount(0, "request")).toBe("0 requests");
  expect(formatCount(1200, "request")).toBe("1,200 requests");
});

it("leaves the seconds out of a minute", () => {
  expect(formatMinute("2020-01-02T10:05:00Z")).toMatch(/^2 Jan 2020 \d{2}:\d{2}$/);
});
