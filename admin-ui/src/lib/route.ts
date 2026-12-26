import type { TryResult } from "../api/public";
import { formatMs, formatNumber } from "./format";

export type StepState = "idle" | "passed" | "rerouted" | "stopped" | "skipped";
export type Step = { name: string; state: StepState; note: string };

type StepName = "Key" | "Route" | "Limits" | "Provider";

const QUESTIONS: Record<StepName | "Answer", string> = {
  Key: "Is this a real, active key?",
  Route: "Which provider has this model?",
  Limits: "Is there room for this request?",
  Provider: "Ask it. If it fails, ask the next one.",
  Answer: "The answer, or an error that says why.",
};
const ORDER: StepName[] = ["Key", "Route", "Limits", "Provider"];

// Error codes of the gateway (app/services/) and the step each one comes from.
const STOPPED_AT: Record<string, StepName> = {
  invalid_api_key: "Key",
  auth_unavailable: "Key",
  invalid_request: "Route",
  no_provider_available: "Route",
  rate_limit_exceeded: "Limits",
  user_rate_limit_exceeded: "Limits",
  budget_exceeded: "Limits",
  limiter_unavailable: "Limits",
  budget_unavailable: "Limits",
  usage_backlog_full: "Limits",
};

const STOP_NOTES: Record<StepName, string> = {
  Key: "Refused here.",
  Route: "No provider for it.",
  Limits: "No room right now.",
  Provider: "No provider answered.",
};

export function errorCode(body: unknown): string {
  const code = (body as { error?: { code?: unknown } } | null)?.error?.code;
  return typeof code === "string" ? code : "";
}

function limitsNote(headers: TryResult["headers"]): string {
  const requests = headers["x-ratelimit-remaining-requests"];
  const tokens = headers["x-ratelimit-remaining-tokens"];
  if (requests === undefined) return "There is room.";
  const left = `${formatNumber(Number(requests))} requests`;
  return tokens === undefined ? `${left} left.` : `${left} and ${formatNumber(Number(tokens))} tokens left.`;
}

export const idleSteps: Step[] = [...ORDER, "Answer" as const].map((name) => ({ name, state: "idle", note: QUESTIONS[name] }));

/** Where a request went, read from the status, headers and error code the caller got. */
export function stepsFor(result: TryResult): Step[] {
  const { status, headers, took_ms, request, body } = result;
  const ok = status === 200;
  const provider = headers["x-gateway-provider"] ?? "";
  const failovers = Number(headers["x-gateway-failovers"] ?? 0);
  const stop = ok ? null : (STOPPED_AT[errorCode(body)] ?? "Provider");
  const passed: Record<StepName, string> = {
    Key: "Accepted.",
    Route: `${request.model} is known.`,
    Limits: limitsNote(headers),
    Provider: failovers > 0 ? `The first one failed, ${provider} answered.` : `${provider} answered.`,
  };
  const stopIndex = stop === null ? ORDER.length : ORDER.indexOf(stop);
  const steps = ORDER.map((name, index): Step => {
    if (index > stopIndex) return { name, state: "skipped", note: "Not reached." };
    if (index === stopIndex) return { name, state: "stopped", note: STOP_NOTES[name] };
    return { name, state: name === "Provider" && failovers > 0 ? "rerouted" : "passed", note: passed[name] };
  });
  return [...steps, { name: "Answer", state: ok ? "passed" : "stopped", note: `HTTP ${status} in ${formatMs(took_ms)}.` }];
}
