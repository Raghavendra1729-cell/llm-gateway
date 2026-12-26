import type { PublicEvent, PublicProvider, PublicProviders } from "../../api/public";
import { useNow } from "../../hooks/useNow";
import { formatCount, formatMs, relativeTime } from "../../lib/format";
import { eventWords } from "../../lib/providerEvents";
import { providerStatus } from "../../lib/providerStatus";
import { StatusChip } from "../StatusChip";
import { Panel, Unavailable } from "./Panel";

const SHOWN_EVENTS = 5;
const breakerWords = { closed: "breaker closed", open: "breaker open", half_open: "breaker probing" } as const;

function ProviderRow({ provider, max, now }: { provider: PublicProvider; max: number; now: number }) {
  const status = providerStatus({ ...provider, consecutive_failures: 0 }, now);
  const configured = provider.state !== "unconfigured" && provider.state !== "disabled";
  return (
    <li className="px-4 py-3">
      <div className="grid gap-x-4 gap-y-1 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <span className="truncate font-semibold" title={provider.name}>{provider.name}</span>
          {provider.name.startsWith("sim-") && (
            <span className="rounded-sm bg-off-soft px-1.5 py-0.5 text-xs text-ink-2" title="A simulated provider used by the example traffic">simulated</span>
          )}
          <StatusChip status={status} />
          {status.label !== "Breaker open" && <span className="text-xs text-ink-3">{breakerWords[provider.breaker]}</span>}
        </div>
        <p className="text-sm text-ink-2 md:text-right">
          {configured ? (
            <>
              {formatCount(provider.requests_24h, "request")}, {formatCount(provider.errors_24h, "error")}, median {formatMs(provider.p50_ms_24h)}
              {provider.last_latency_ms !== null && <>, ping {formatMs(provider.last_latency_ms)}</>}
            </>
          ) : (
            "Not receiving traffic"
          )}
        </p>
      </div>
      <div aria-hidden className="mt-2 h-1 rounded-full bg-off-soft">
        <div className="h-1 rounded-full bg-chart" style={{ width: `${max > 0 ? (provider.requests_24h / max) * 100 : 0}%` }} />
      </div>
    </li>
  );
}

function LastEvents({ events, now }: { events: PublicEvent[]; now: number }) {
  if (events.length === 0) return null;
  return (
    <div className="border-t border-rule px-4 py-3">
      <h4 className="text-sm font-medium">Last changes</h4>
      <ul className="mt-1 space-y-1 text-sm">
        {events.slice(0, SHOWN_EVENTS).map((event, index) => (
          <li key={`${event.created_at}-${event.provider}-${index}`} className="flex flex-wrap justify-between gap-x-4">
            <span>
              {event.provider}: <span className="text-ink-2">{eventWords(event.event).toLowerCase()}</span>
            </span>
            <time dateTime={event.created_at} className="text-ink-3">{relativeTime(event.created_at, now)}</time>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ProviderPanel({ data }: { data: PublicProviders | undefined }) {
  const now = useNow();
  const max = Math.max(0, ...(data?.providers.map((p) => p.requests_24h) ?? []));
  return (
    <Panel title="Providers" note="Five failures in 30 seconds open the circuit breaker, and the provider is skipped for a while.">
      {data === undefined ? (
        <Unavailable />
      ) : data.providers.length === 0 ? (
        <Unavailable>No providers configured.</Unavailable>
      ) : (
        <ul className="divide-y divide-rule">
          {data.providers.map((provider) => (
            <ProviderRow key={provider.name} provider={provider} max={max} now={now} />
          ))}
        </ul>
      )}
      {data && <LastEvents events={data.events} now={now} />}
    </Panel>
  );
}
