import type { Run } from "../../api/public";
import { formatNumber } from "../../lib/format";
import { tokensByModel } from "../../lib/run";
import { Panel } from "./Panel";

export function ModelsPanel({ run }: { run: Run }) {
  const models = tokensByModel(run);
  const max = models[0]?.tokens ?? 1;
  return (
    <Panel title="Tokens by model" note="Every request is counted, so spending is known per key and model.">
      {models.length === 0 ? (
        <p className="px-4 py-8 text-center text-sm text-ink-3">No tokens used yet.</p>
      ) : (
        <ul className="divide-y divide-rule">
          {models.map(({ model, tokens }) => (
            <li key={model} className="px-4 py-3">
              <div className="flex items-baseline justify-between gap-3">
                <span className="font-medium">{model}</span>
                <span className="font-semibold">{formatNumber(tokens)}</span>
              </div>
              <div aria-hidden className="mt-2 h-1 rounded-full bg-off-soft">
                <div className="h-1 rounded-full bg-chart" style={{ width: `${(tokens / max) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
