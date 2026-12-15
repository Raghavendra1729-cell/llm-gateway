import type { Provider } from "../api/types";
import { formatNumber } from "./format";

export type Tone = "ok" | "warn" | "bad" | "off";
export type Dot = "filled" | "ring" | "dashed" | "half" | "faint";
export type ProviderStatus = { label: string; tone: Tone; dot: Dot; detail: string };

type BaseStatus = Omit<ProviderStatus, "detail">;

function baseStatus(p: Pick<Provider, "state" | "breaker">): BaseStatus {
  if (p.state === "unconfigured") return { label: "Not configured", tone: "off", dot: "dashed" };
  if (p.state === "disabled") return { label: "Disabled", tone: "off", dot: "ring" };
  if (p.state === "down") return { label: "Down", tone: "bad", dot: "filled" };
  if (p.breaker === "open") return { label: "Breaker open", tone: "warn", dot: "filled" };
  if (p.breaker === "half_open") return { label: "Probing", tone: "warn", dot: "half" };
  if (p.state === "up") return { label: "Up", tone: "ok", dot: "filled" };
  return { label: "Waiting for first check", tone: "off", dot: "faint" };
}

export function providerStatus(p: Pick<Provider, "state" | "breaker" | "consecutive_failures">): ProviderStatus {
  const base = baseStatus(p);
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
  return { ...base, detail: parts.join(", ") };
}
