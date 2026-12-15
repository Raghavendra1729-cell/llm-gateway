import { useLiveStatus } from "../hooks/useLiveStatus";
import { useNow } from "../hooks/useNow";
import { clock } from "../lib/format";
import { StatusDot } from "./StatusChip";

export function LiveIndicator() {
  const { lastUpdated, failing } = useLiveStatus();
  const now = useNow();
  let label = "Connecting";
  if (failing && lastUpdated !== null) label = `Reconnecting, last update ${clock(new Date(lastUpdated).toISOString())}`;
  else if (failing) label = "Reconnecting";
  else if (lastUpdated !== null) label = `Live, updated ${Math.max(0, Math.round((now - lastUpdated) / 1000))} s ago`;
  const dot = failing ? "half" : lastUpdated === null ? "ring" : "filled";
  return (
    <span title={label} className="flex shrink-0 items-center gap-2 text-sm text-ink-2">
      <StatusDot dot={dot} tone={failing ? "warn" : lastUpdated === null ? "off" : "ok"} />
      <span className="sr-only sm:not-sr-only">{label}</span>
    </span>
  );
}
