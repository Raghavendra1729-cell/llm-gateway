import type { Provider } from "../api/types";
import { formatNumber, relativeTime } from "./format";

export type Tone = "ok" | "warn" | "bad" | "off";
export type Dot = "filled" | "ring" | "dashed" | "half" | "faint";
export type ProviderStatus = { label: string; tone: Tone; dot: Dot; detail: string };

type BaseStatus = Omit<ProviderStatus, "detail">;
type Input = Pick<Provider, "state" | "breaker" | "consecutive_failures" | "health_check" | "last_seen">;

export const RECENT_MS = 10 * 60_000;

const recent = (p: Input, now: number) => p.last_seen !== null && now - new Date(p.last_seen).getTime() <= RECENT_MS;

function baseStatus(p: Input, now: number): BaseStatus {
  if (p.state === "unconfigured") return { label: "Not configured", tone: "off", dot: "dashed" };
  if (p.state === "disabled") return { label: "Disabled", tone: "off", dot: "ring" };
  if (p.state === "down") return { label: "Down", tone: "bad", dot: "filled" };
  if (p.breaker === "open") return { label: "Breaker open", tone: "warn", dot: "filled" };
  if (p.breaker === "half_open") return { label: "Probing", tone: "warn", dot: "half" };
  if (p.health_check) {
    if (p.state === "up") return { label: "Up", tone: "ok", dot: "filled" };
    return { label: "Waiting for first check", tone: "off", dot: "faint" };
  }
  if (p.state === "unknown") return { label: "No traffic yet", tone: "off", dot: "faint" };
  return recent(p, now) ? { label: "Up", tone: "ok", dot: "filled" } : { label: "No recent traffic", tone: "off", dot: "ring" };
}

export function providerStatus(p: Input, now: number): ProviderStatus {
  const base = baseStatus(p, now);
  const parts: string[] = [];
  if (p.breaker === "open" && base.label !== "Breaker open") {
    parts.push("breaker open");
  } else if (p.breaker === "half_open" && base.label !== "Probing") {
    parts.push("breaker half-open");
  }
  if (p.consecutive_failures > 0) {
    parts.push(
      p.consecutive_failures === 1
        ? "1 failure in a row"
        : `${formatNumber(p.consecutive_failures)} failures in a row`,
    );
  }
  if (!p.health_check && p.state !== "unconfigured") {
    parts.push(p.last_seen ? `no health check, last answer ${relativeTime(p.last_seen, now)}` : "no health check, shown up after its first answer");
  }
  return { ...base, detail: parts.join(", ") };
}
