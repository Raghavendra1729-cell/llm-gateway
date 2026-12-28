import { expect, it } from "vitest";
import { refusalReason, totalRefused } from "../lib/refusals";
import { requestStatus } from "../lib/requestStatus";

it.each([
  ["ok", "Ok", "plain"],
  ["upstream_error", "Upstream error", "bad"],
  ["upstream_timeout", "Timed out", "bad"],
  ["upstream_rejected", "Rejected by provider", "bad"],
  ["no_provider_available", "No provider available", "bad"],
  ["stream_error", "Stream broke", "bad"],
  ["client_cancelled", "Cancelled", "muted"],
  ["something_new", "Something new", "bad"],
])("request status %s reads %s", (value, label, tone) => {
  expect(requestStatus(value)).toMatchObject({ label, tone });
});

it.each([
  ["rate_limited", "Rate limited"],
  ["user_rate_limited", "User rate limited"],
  ["budget_exceeded", "Over daily budget"],
  ["limiter_unavailable", "Limiter unavailable"],
  ["usage_backlog_full", "Usage backlog full"],
  ["something_new", "Something new"],
])("refusal %s reads %s", (value, label) => {
  expect(refusalReason(value).label).toBe(label);
});

it("adds up refusals and treats a missing field as none", () => {
  expect(totalRefused({ rate_limited: 3, budget_exceeded: 2 })).toBe(5);
  expect(totalRefused(undefined)).toBe(0);
});
