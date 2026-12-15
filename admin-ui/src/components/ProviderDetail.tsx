import type { Provider } from "../api/types";
import { useToggleProvider } from "../hooks/useProviders";
import { useNow } from "../hooks/useNow";
import { clock, dateTime, formatMs, formatNumber, relativeTime } from "../lib/format";
import { eventTone, eventWords, type EventTone } from "../lib/providerEvents";
import { providerStatus } from "../lib/providerStatus";
import { Button } from "./Button";
import { StatusChip } from "./StatusChip";

const BREAKER_LABEL: Record<Provider["breaker"], string> = {
  closed: "Closed",
  open: "Open",
  half_open: "Half-open",
};

const DOT_CLASS: Record<EventTone, string> = { bad: "bg-bad", ok: "bg-ok", off: "bg-off" };

const eventTime = (iso: string) =>
  new Date(iso).toDateString() === new Date().toDateString() ? clock(iso) : dateTime(iso);

export function ProviderDetail({ provider }: { provider: Provider }) {
  const toggle = useToggleProvider();
  const now = useNow();
  const status = providerStatus(provider);
  return (
    <section id={provider.name} className="scroll-mt-16 rounded-md border border-rule bg-panel p-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="min-w-0 break-all text-md font-semibold">{provider.name}</h2>
        <StatusChip status={status} />
        <Button
          variant="secondary"
          className="ml-auto"
          disabled={toggle.isPending || provider.state === "unconfigured"}
          onClick={() => toggle.mutate({ name: provider.name, enabled: !provider.enabled })}
        >
          {provider.enabled ? "Disable" : "Enable"}
        </Button>
      </div>
      {status.detail && <p className="mt-2 text-sm text-ink-2">{status.detail}</p>}
      <dl className="mt-3 grid grid-cols-2 gap-y-1 text-sm">
        <dt className="text-ink-2">Breaker</dt>
        <dd>{BREAKER_LABEL[provider.breaker]}</dd>
        <dt className="text-ink-2">Failures in a row</dt>
        <dd>{formatNumber(provider.consecutive_failures)}</dd>
        <dt className="text-ink-2">In this state since</dt>
        <dd title={provider.since ? dateTime(provider.since) : undefined}>{relativeTime(provider.since, now)}</dd>
        <dt className="text-ink-2">Last seen</dt>
        <dd>{relativeTime(provider.last_seen, now)}</dd>
        <dt className="text-ink-2">Last latency</dt>
        <dd>{formatMs(provider.last_latency_ms)}</dd>
      </dl>
      <h3 className="mt-4 mb-1 text-sm font-medium">Recent events</h3>
      {provider.events.length === 0 ? (
        <p className="text-sm text-ink-3">No events yet</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {provider.events.map((entry) => (
            <li key={`${entry.created_at}|${entry.event}`} className="flex items-center gap-3">
              <span className="text-ink-3">{eventTime(entry.created_at)}</span>
              <span aria-hidden className={`size-1.5 shrink-0 rounded-full ${DOT_CLASS[eventTone(entry.event)]}`} />
              <span>{eventWords(entry.event)}</span>
            </li>
          ))}
        </ul>
      )}
      {toggle.error && <p role="alert" className="mt-2 text-sm text-bad">{toggle.error.message}</p>}
    </section>
  );
}
