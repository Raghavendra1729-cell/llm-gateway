import { readable } from "./format";

export type EventTone = "bad" | "ok" | "off";

const EVENTS = new Map<string, { words: string; tone: EventTone }>([
  ["down", { words: "Marked down", tone: "bad" }],
  ["up", { words: "Back up", tone: "ok" }],
  ["breaker_open", { words: "Breaker opened", tone: "bad" }],
  ["breaker_half_open", { words: "Breaker probing", tone: "ok" }],
  ["breaker_closed", { words: "Breaker closed", tone: "ok" }],
  ["disabled", { words: "Disabled by admin", tone: "off" }],
  ["enabled", { words: "Enabled by admin", tone: "off" }],
]);

export function eventWords(event: string): string {
  const known = EVENTS.get(event);
  if (known) return known.words;
  return readable(event.toLowerCase());
}

export function eventTone(event: string): EventTone {
  return EVENTS.get(event)?.tone ?? "off";
}
