import { expect, it } from "vitest";
import { buildLanes } from "../lib/lanes";

const now = Date.parse("2026-12-14T10:30:20Z");
const names = ["sasta", "hf"];

it("builds 60 one-minute slots per provider with the newest minute last", () => {
  const { lanes } = buildLanes(
    [
      { minute: "2026-12-14T10:30:00Z", provider: "sasta", requests: 2 },
      { minute: "2026-12-14T09:31:00Z", provider: "sasta", requests: 4 },
    ],
    [],
    names,
    now,
  );
  expect(lanes.map((lane) => lane.name)).toEqual(names);
  expect(lanes[0]!.counts).toHaveLength(60);
  expect(lanes[0]!.counts[59]).toBe(2);
  expect(lanes[0]!.counts[0]).toBe(4);
  expect(lanes[0]!.total).toBe(6);
  expect(lanes[0]!.lastAt).toBe(Date.parse("2026-12-14T10:30:00Z"));
  expect(lanes[1]).toMatchObject({ total: 0, lastAt: null });
});

it("uses one shared max across all lanes", () => {
  const { max } = buildLanes(
    [
      { minute: "2026-12-14T10:30:00Z", provider: "sasta", requests: 2 },
      { minute: "2026-12-14T10:29:00Z", provider: "hf", requests: 9 },
    ],
    [],
    names,
    now,
  );
  expect(max).toBe(9);
});

it("shows No provider only when requests had none", () => {
  expect(buildLanes([], [], names, now).lanes.map((lane) => lane.name)).toEqual(names);
  const { lanes } = buildLanes([{ minute: "2026-12-14T10:30:00Z", provider: null, requests: 3 }], [], names, now);
  expect(lanes.at(-1)).toMatchObject({ name: "No provider", kind: "none", total: 3 });
});

it("adds a Refused lane only when refusals exist", () => {
  expect(buildLanes([], [{ minute: "2026-12-14T10:30:00Z", status: "rate_limited", count: 0 }], names, now).lanes).toHaveLength(2);
  const { lanes } = buildLanes(
    [],
    [
      { minute: "2026-12-14T10:30:00Z", status: "rate_limited", count: 2 },
      { minute: "2026-12-14T10:30:00Z", status: "budget_exceeded", count: 1 },
    ],
    names,
    now,
  );
  expect(lanes.at(-1)).toMatchObject({ name: "Refused", kind: "refused", total: 3 });
  expect(lanes.at(-1)!.counts[59]).toBe(3);
});

it("drops counts older than 60 minutes and counts far ahead of the clock", () => {
  const { lanes, max } = buildLanes(
    [
      { minute: "2026-12-14T09:30:00Z", provider: "sasta", requests: 7 },
      { minute: "2026-12-14T10:36:00Z", provider: "sasta", requests: 5 },
    ],
    [],
    names,
    now,
  );
  expect(lanes[0]!.total).toBe(0);
  expect(max).toBe(0);
});

it("puts a minute slightly ahead of the clock in the last slot", () => {
  const { lanes } = buildLanes([{ minute: "2026-12-14T10:31:00Z", provider: "sasta", requests: 5 }], [], names, now);
  expect(lanes[0]!.counts[59]).toBe(5);
});

it("only changes once a minute", () => {
  const input = [{ minute: "2026-12-14T10:30:00Z", provider: "sasta", requests: 2 }];
  const early = Date.parse("2026-12-14T10:30:59Z");
  const late = Date.parse("2026-12-14T10:31:00Z");
  expect(buildLanes(input, [], names, early)).toEqual(buildLanes(input, [], names, Date.parse("2026-12-14T10:30:00Z")));
  expect(buildLanes(input, [], names, late).lanes[0]!.counts[58]).toBe(2);
});
