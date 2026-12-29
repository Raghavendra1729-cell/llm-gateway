import type { Breaker, PublicEvent, PublicPage, PublicProvider, Run } from "../../api/public";
import { formatMs, formatNumber } from "../../lib/format";
import { eventWords } from "../../lib/providerEvents";
import { byProvider, timeAgo, type ProviderShare } from "../../lib/run";
import { Chip } from "../StatusChip";
import { Panel } from "./Panel";

const breakerWords: Record<Breaker, string> = { closed: "breaker closed", open: "Breaker open", half_open: "Breaker half open" };

function ProviderRow({ provider, share, max }: { provider: PublicProvider; share: ProviderShare; max: number }) {
  const { name, breaker } = provider;
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div className="flex items-center gap-x-3">
          <span className="font-semibold">{name}</span>
          {breaker === "closed" ? (
            <span className="text-xs text-ink-3">{breakerWords.closed}</span>
          ) : (
            <Chip tone="warn" dot={breaker === "open" ? "filled" : "half"} label={breakerWords[breaker]} />
          )}
        </div>
        <p className="text-sm text-ink-2">
          {formatNumber(share.answered)} answered, {formatNumber(share.failed)} failed, median {formatMs(share.median)}
        </p>
      </div>
      <div aria-hidden className="mt-2 h-1 rounded-full bg-off-soft">
        <div className="h-1 rounded-full bg-chart" style={{ width: `${(share.answered / max) * 100}%` }} />
      </div>
    </li>
  );
}

function LastEvents({ events, now }: { events: PublicEvent[]; now: string }) {
  if (events.length === 0) return null;
  return (
    <div className="border-t border-rule px-4 py-3">
      <h4 className="text-sm font-medium">Last changes</h4>
      <ul className="mt-1 space-y-1 text-sm">
        {events.map((event, index) => (
          <li key={`${event.created_at}-${index}`} className="flex flex-wrap justify-between gap-x-4">
            <span>
              {event.provider}: <span className="text-ink-2">{eventWords(event.event).toLowerCase()}</span>
            </span>
            <time dateTime={event.created_at} className="text-ink-3">{timeAgo(event.created_at, now)}</time>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ProviderPanel({ page, run }: { page: PublicPage; run: Run }) {
  const shares = byProvider(run, page.providers.map((provider) => provider.name));
  const max = Math.max(1, ...shares.map((share) => share.answered));
  return (
    <Panel title="Simulated providers" note="Five failures in 30 seconds open the circuit breaker, and the provider is skipped for a while. Then it is half open: one request tries it again.">
      <ul className="divide-y divide-rule">
        {page.providers.map((provider, index) => (
          <ProviderRow key={provider.name} provider={provider} share={shares[index]!} max={max} />
        ))}
      </ul>
      <LastEvents events={page.events} now={page.generated_at} />
    </Panel>
  );
}
