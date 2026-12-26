import type { Provider } from "../api/types";
import { useToggleProvider } from "../hooks/useProviders";
import { useNow } from "../hooks/useNow";
import { formatMs, formatNumber, fullTime, relativeTime } from "../lib/format";
import { eventTone, eventWords, type EventTone } from "../lib/providerEvents";
import { providerStatus } from "../lib/providerStatus";
import { Button } from "./Button";
import { ConfirmAction } from "./ConfirmAction";
import { FormError } from "./FormError";
import { StatusChip } from "./StatusChip";
import { Time } from "./Time";

const BREAKER_LABEL: Record<Provider["breaker"], string> = {
  closed: "Closed",
  open: "Open",
  half_open: "Half-open",
};

const DOT_CLASS: Record<EventTone, string> = { bad: "bg-bad", ok: "bg-ok", off: "bg-off" };

function Ago({ at, now }: { at: string | null; now: number }) {
  return <span title={at ? fullTime(at) : undefined}>{relativeTime(at, now)}</span>;
}

export function ProviderDetail({ provider }: { provider: Provider }) {
  const toggle = useToggleProvider();
  const now = useNow();
  const status = providerStatus(provider, now);
  const unconfigured = provider.state === "unconfigured";
  const setEnabled = (enabled: boolean) => toggle.mutate({ name: provider.name, enabled });
  return (
    <section id={provider.name} aria-labelledby={`${provider.name}-title`} className="scroll-mt-28 rounded-md border border-rule bg-panel p-4 md:scroll-mt-16">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id={`${provider.name}-title`} className="min-w-0 break-all text-md font-semibold">{provider.name}</h2>
        <StatusChip status={status} />
        <div className="ml-auto has-[[role=group]]:basis-full">
          {provider.enabled ? (
            <ConfirmAction
              label="Disable"
              accessibleLabel={`Disable ${provider.name}`}
              question={`Disable ${provider.name}? Requests go to the next provider until you enable it.`}
              confirmLabel="Disable provider"
              variant="secondary"
              disabled={toggle.isPending || unconfigured}
              onConfirm={() => setEnabled(false)}
            />
          ) : (
            <Button variant="secondary" disabled={toggle.isPending || unconfigured} aria-label={`Enable ${provider.name}`} onClick={() => setEnabled(true)}>
              Enable
            </Button>
          )}
        </div>
      </div>
      {status.detail && <p className="mt-2 text-sm text-ink-2">{status.detail}</p>}
      <dl className="mt-3 grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
        <dt className="text-ink-2">Breaker</dt>
        <dd>{BREAKER_LABEL[provider.breaker]}</dd>
        <dt className="text-ink-2">Failures in a row</dt>
        <dd>{formatNumber(provider.consecutive_failures)}</dd>
        <dt className="text-ink-2">In this state since</dt>
        <dd><Ago at={provider.since} now={now} /></dd>
        <dt className="text-ink-2">Last success</dt>
        <dd><Ago at={provider.last_seen} now={now} /></dd>
        <dt className="text-ink-2">Health check</dt>
        <dd>{provider.health_check ? `ping ${formatMs(provider.last_latency_ms)}` : "None, judged from traffic"}</dd>
      </dl>
      <h3 className="mt-4 mb-1 text-sm font-medium">Recent events</h3>
      {provider.events_unavailable ? (
        <p className="text-sm text-ink-3">Events could not be read from the database.</p>
      ) : provider.events.length === 0 ? (
        <p className="text-sm text-ink-3">No events yet</p>
      ) : (
        <ul className="space-y-1 text-sm">
          {provider.events.map((entry) => (
            <li key={`${entry.created_at}|${entry.event}`} className="flex items-center gap-3">
              <span className="text-ink-3"><Time value={entry.created_at} /></span>
              <span aria-hidden className={`size-1.5 shrink-0 rounded-full ${DOT_CLASS[eventTone(entry.event)]}`} />
              <span>{eventWords(entry.event)}</span>
            </li>
          ))}
        </ul>
      )}
      <FormError error={toggle.error} />
    </section>
  );
}
