import { expect, it } from "vitest";
import { axisSeconds, byProvider, slots, timeAgo, tokensByModel, totals } from "../lib/run";
import { exampleRequest, exampleRun } from "./helpers";

const START = Date.parse("2026-12-29T10:00:00Z");
const at = (seconds: number) => new Date(START + seconds * 1000).toISOString();

const run = exampleRun({
  started_at: at(0),
  refused_at: [1.2, 1.9],
  requests: [
    exampleRequest({ n: 3, created_at: at(25.9), provider: "sim-b", status: "upstream_error", failovers: 1, total_ms: 1500, model: "sim-xl", prompt_tokens: 60, completion_tokens: 0 }),
    exampleRequest({ n: 2, created_at: at(2.4), provider: "sim-b", failovers: 1, total_ms: 900 }),
    exampleRequest({ n: 1, created_at: at(2.1), provider: "sim-a", total_ms: 300 }),
    exampleRequest({ n: 0, created_at: at(1.0), provider: "sim-a", total_ms: 200 }),
  ],
});

it("adds up a run, and every request is answered, failed or refused", () => {
  expect(totals(run)).toEqual({ requests: 6, answered: 3, failed: 1, refused: 2, failovers: 2, read: 96, written: 102 });
});

it("puts every request into the two seconds in which it ended", () => {
  const all = slots(run);
  expect(all).toHaveLength(15);
  expect(all[0]).toEqual({ from: 0, answered: 1, failed: 0, refused: 2, median: 200 });
  expect(all[1]).toEqual({ from: 2, answered: 2, failed: 0, refused: 0, median: 300 });
  expect(all[2]).toEqual({ from: 4, answered: 0, failed: 0, refused: 0, median: null });
  expect(all[12]).toEqual({ from: 24, answered: 0, failed: 1, refused: 0, median: 1500 });
});

it("keeps the axis at 30 seconds and makes it longer only for a slower run", () => {
  const ending = (seconds: number) => exampleRun({ started_at: at(0), requests: [exampleRequest({ created_at: at(seconds) })] });
  expect(axisSeconds(exampleRun({ requests: [] }))).toBe(30);
  expect(axisSeconds(ending(26))).toBe(30);
  expect(axisSeconds(ending(30))).toBe(30);
  expect(slots(ending(30)).at(-1)).toMatchObject({ from: 28, answered: 1 });
  expect(axisSeconds(ending(30.2))).toBe(36);
  expect(slots(ending(30.2))).toHaveLength(18);
});

it("does not lose a request when the two clocks differ a little", () => {
  const early = exampleRun({ started_at: at(0), requests: [exampleRequest({ created_at: at(-0.04) })] });
  expect(slots(early)[0]!.answered).toBe(1);
});

it("counts a failover as a failure of the other provider", () => {
  expect(byProvider(run, ["sim-a", "sim-b"])).toEqual([
    { name: "sim-a", answered: 2, failed: 2, median: 200 },
    { name: "sim-b", answered: 1, failed: 1, median: 900 },
  ]);
});

it("lists the models by the tokens they used", () => {
  expect(tokensByModel(run)).toEqual([{ model: "sim-small", tokens: 138 }, { model: "sim-xl", tokens: 60 }]);
});

it.each([
  [20, "just now"], [60, "1 minute ago"], [3_599, "59 minutes ago"], [3_600, "1 hour ago"], [11_000, "3 hours ago"], [86_400, "1 day ago"], [900_000, "10 days ago"],
])("says how long ago %i seconds are", (seconds, text) => {
  expect(timeAgo(at(0), at(seconds))).toBe(text);
});
