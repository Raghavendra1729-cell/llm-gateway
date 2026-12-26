import { useLiveStatus } from "../hooks/useLiveStatus";
import { useNow } from "../hooks/useNow";
import { formatTime } from "../lib/format";
import { StatusDot } from "./StatusChip";

/** `shortOnPhone` is for the admin header, where the whole sentence has no room. */
export function LiveIndicator({ shortOnPhone = false }: { shortOnPhone?: boolean }) {
  const { lastUpdated, failing } = useLiveStatus();
  const now = useNow();
  let label = "Connecting";
  if (failing && lastUpdated !== null) label = `Reconnecting, last update ${formatTime(lastUpdated, now)}`;
  else if (failing) label = "Reconnecting";
  else if (lastUpdated !== null) label = `Live, updated ${Math.max(0, Math.round((now - lastUpdated) / 1000))} s ago`;
  const short = failing ? "Retrying" : lastUpdated === null ? "Connecting" : "Live";
  const dot = failing ? "half" : lastUpdated === null ? "ring" : "filled";
  return (
    <span title={label} className="flex min-w-0 items-center gap-2 text-sm text-ink-2">
      <StatusDot dot={dot} tone={failing ? "warn" : lastUpdated === null ? "off" : "ok"} />
      {shortOnPhone && <span aria-hidden className="md:hidden">{short}</span>}
      <span className={`truncate ${shortOnPhone ? "max-md:sr-only" : ""}`}>{label}</span>
    </span>
  );
}
