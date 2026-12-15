import { requestStatus } from "../lib/requestStatus";
import { Chip } from "./StatusChip";

export function RequestStatusChip({ status }: { status: string }) {
  const entry = requestStatus(status);
  if (entry.tone === "plain") return <span className="text-ink">{entry.label}</span>;
  if (entry.tone === "muted") return <span className="text-ink-3">{entry.label}</span>;
  return <Chip tone={entry.tone} dot="filled" label={entry.label} />;
}
