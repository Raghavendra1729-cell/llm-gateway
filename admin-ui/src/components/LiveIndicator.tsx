import { useLiveStatus } from "../hooks/useLiveStatus";
import { useNow } from "../hooks/useNow";
import { formatTime } from "../lib/format";
import { StatusDot } from "./StatusChip";

export function LiveIndicator({ everySeconds }: { everySeconds?: number } = {}) {
  const { lastUpdated, failing } = useLiveStatus();
  const now = useNow();
  let label = "Connecting";
  if (failing && lastUpdated !== null) label = `Reconnecting, last update ${formatTime(lastUpdated, now)}`;
  else if (failing) label = "Reconnecting";
  else if (lastUpdated !== null) label = `Live, updated ${Math.max(0, Math.round((now - lastUpdated) / 1000))} s ago${everySeconds ? `, refreshes every ${everySeconds} s` : ""}`;
  const dot = failing ? "half" : lastUpdated === null ? "ring" : "filled";
  return (
    <span title={label} className="flex min-w-0 items-center gap-2 text-sm text-ink-2">
      <StatusDot dot={dot} tone={failing ? "warn" : lastUpdated === null ? "off" : "ok"} />
      <span className="truncate">{label}</span>
    </span>
  );
}
