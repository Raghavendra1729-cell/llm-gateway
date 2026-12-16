import type { PublicEvent, PublicProvider, PublicProviders } from "../../api/public";
import { useNow } from "../../hooks/useNow";
import { formatMs, formatNumber, readable, relativeTime } from "../../lib/format";
import { providerStatus } from "../../lib/providerStatus";
import { StatusChip } from "../StatusChip";
import { Panel, Unavailable } from "./Panel";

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
          <span className="text-xs text-ink-3">{breakerWords[provider.breaker]}</span>
        </div>
        <p className="text-sm text-ink-2 md:text-right">
          {configured ? (
            <>
              {formatNumber(provider.requests_24h)} requests, {formatNumber(provider.errors_24h)} errors, p50 {formatMs(provider.p50_ms_24h)}
              {provider.last_latency_ms !== null && <>, ping {formatMs(provider.last_latency_ms)}</>}
            </>
          ) : (
            "Not receiving traffic"
          )}
        </p>
      </div>
      <div aria-hidden className="mt-2 h-1 rounded-full bg-off-soft">
        <div className="h-1 rounded-full bg-accent" style={{ width: `${max > 0 ? (provider.requests_24h / max) * 100 : 0}%` }} />
      </div>
    </li>
  );
}

function EventRow({ event, now }: { event: PublicEvent; now: number }) {
  return (
    <li className="px-4 py-2 text-sm">
      <p>
        <span className="font-medium">{event.provider}</span> <span className="text-ink-2">{readable(event.event).toLowerCase()}</span>
      </p>
      <time dateTime={event.created_at} className="text-xs text-ink-3">{relativeTime(event.created_at, now)}</time>
    </li>
  );
}

export function ProviderPanel({ data }: { data: PublicProviders | undefined }) {
  const now = useNow();
  const max = Math.max(0, ...(data?.providers.map((p) => p.requests_24h) ?? []));
  return (
    <Panel title="Providers" note="The AI providers the gateway can use, and whether each is healthy. If one fails, traffic moves to another.">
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
    </Panel>
  );
}

export function EventsPanel({ data }: { data: PublicProviders | undefined }) {
  const now = useNow();
  return (
    <Panel title="Failover and health events" note="Newest first. Times a provider went down, recovered or took over traffic.">
      {data === undefined ? (
        <Unavailable />
      ) : data.events.length === 0 ? (
        <Unavailable>No events yet. Everything has stayed up.</Unavailable>
      ) : (
        <ul className="max-h-80 divide-y divide-rule overflow-y-auto">
          {data.events.map((event, index) => (
            <EventRow key={`${event.created_at}-${event.provider}-${index}`} event={event} now={now} />
          ))}
        </ul>
      )}
    </Panel>
  );
}
