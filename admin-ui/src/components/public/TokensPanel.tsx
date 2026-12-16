import type { PublicSummary, PublicTimeseries } from "../../api/public";
import { formatCompact, formatNumber } from "../../lib/format";
import { Legend, TokensChart } from "./Charts";
import { Panel, Unavailable } from "./Panel";

const legend = [
  { label: "Prompt (read)", className: "bg-accent" },
  { label: "Completion (written)", className: "bg-ok" },
];

function Block({ title, help, children }: { title: string; help: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0 px-4 py-3">
      <h3 className="font-medium">{title}</h3>
      <p className="mb-3 text-xs text-ink-3">{help}</p>
      {children}
    </div>
  );
}

export function TokensPanel({ summary, series }: { summary: PublicSummary | undefined; series: PublicTimeseries | undefined }) {
  const w = summary?.window;
  const total = w ? w.prompt_tokens + w.completion_tokens : 0;
  const models = [...(w?.tokens_by_model ?? [])]
    .sort((a, b) => b.prompt_tokens + b.completion_tokens - (a.prompt_tokens + a.completion_tokens))
    .slice(0, 6);
  const top = models[0] ? models[0].prompt_tokens + models[0].completion_tokens : 0;
  return (
    <Panel title="Tokens" note="Tokens are units of text. The AI reads some (the prompt) and writes some (the completion).">
      {w === undefined ? (
        <Unavailable />
      ) : (
        <div className="divide-y divide-rule">
          <div className="grid divide-y divide-rule md:grid-cols-2 md:divide-x md:divide-y-0">
            <Block title="Last 24 hours" help="Everything the AI read and wrote for these requests.">
              <p className="text-fig font-semibold">{formatNumber(total)}</p>
              <div aria-hidden className="mt-2 flex h-2 overflow-hidden rounded-full bg-off-soft">
                <div className="bg-accent" style={{ width: `${total > 0 ? (w.prompt_tokens / total) * 100 : 0}%` }} />
                <div className="bg-ok" style={{ width: `${total > 0 ? (w.completion_tokens / total) * 100 : 0}%` }} />
              </div>
              <p className="mt-2 text-sm text-ink-2">
                {formatNumber(w.prompt_tokens)} read (prompt), {formatNumber(w.completion_tokens)} written (completion)
              </p>
            </Block>
            <Block title="By model" help="Which AI model used the most tokens.">
              {models.length === 0 ? (
                <p className="text-sm text-ink-3">No token usage yet.</p>
              ) : (
                <ul className="space-y-2">
                  {models.map((m) => {
                    const sum = m.prompt_tokens + m.completion_tokens;
                    return (
                      <li key={m.model}>
                        <div className="flex items-baseline justify-between gap-3 text-sm">
                          <span className="truncate font-mono text-xs" title={m.model}>{m.model}</span>
                          <span className="text-ink-2">{formatCompact(sum)}</span>
                        </div>
                        <div aria-hidden className="flex h-1.5 overflow-hidden rounded-full bg-off-soft">
                          <div className="bg-accent" style={{ width: `${top > 0 ? (m.prompt_tokens / top) * 100 : 0}%` }} />
                          <div className="bg-ok" style={{ width: `${top > 0 ? (m.completion_tokens / top) * 100 : 0}%` }} />
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </Block>
          </div>
          <Block title="Over time" help="Tokens used in each time slot, split into read and written.">
            <div className="mb-2"><Legend items={legend} /></div>
            {series ? <TokensChart points={series.points} bucket={series.bucket} /> : <Unavailable />}
          </Block>
        </div>
      )}
    </Panel>
  );
}
