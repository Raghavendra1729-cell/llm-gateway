import type { PublicSummary } from "../../api/public";
import { CountList } from "./CountList";
import { Panel, Unavailable } from "./Panel";

export function ModelsPanel({ summary }: { summary: PublicSummary | undefined }) {
  const models = (summary?.window.tokens_by_model ?? [])
    .map((m) => ({ key: m.model, label: m.model, count: m.prompt_tokens + m.completion_tokens }))
    .sort((a, b) => b.count - a.count);
  return (
    <Panel title="Tokens by model" note="Every request is counted, so spending is known per key and model.">
      {models.length === 0 ? <Unavailable>No tokens used yet.</Unavailable> : <CountList items={models} tone="accent" />}
    </Panel>
  );
}
