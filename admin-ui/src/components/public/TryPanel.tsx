import { useMutation } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { tryOne, type TryCase, type TryResult } from "../../api/public";
import { formatMs } from "../../lib/format";
import { Button } from "../Button";
import { Panel } from "./Panel";

const CASES: { name: TryCase; label: string; model: string; key: string }[] = [
  { name: "answer", label: "Get an answer", model: "demo-fast", key: "$KEY" },
  { name: "failover", label: "Break a provider", model: "demo-failover", key: "$KEY" },
  { name: "unknown_model", label: "Ask for a wrong model", model: "gpt-4o", key: "$KEY" },
  { name: "wrong_key", label: "Use a wrong key", model: "demo-fast", key: "gw_wrong" },
];

const curl = ({ model, key }: { model: string; key: string }) =>
  `curl ${window.location.origin}/v1/chat/completions \\
  -H "Authorization: Bearer ${key}" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${model}", "max_tokens": 11,
       "messages": [{"role": "user", "content": "Say hello."}]}'`;

function explain(name: TryCase, { status, headers }: TryResult): string {
  const provider = headers["x-gateway-provider"];
  if (status === 429) return "The example key is at its limit. The Retry-After header says when to come back.";
  if (status === 400 || status === 401) return "Refused before any provider was asked, so it cost no tokens.";
  if (status !== 200) return "No provider could answer this time. The error code says why.";
  if (headers["x-gateway-failovers"] !== "0") return `The first provider failed, so the gateway asked ${provider}. The caller just gets the answer.`;
  if (name === "failover") return `sim-a was skipped because its circuit breaker is open: it failed 5 times in 30 seconds. ${provider} answered directly.`;
  return `${provider} answered. The headers show who served it and what is left of the key's limits.`;
}

function Code({ label, children }: { label: string; children: string }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-1 text-xs font-medium text-ink-2">{label}</h3>
      <pre className="whitespace-pre-wrap rounded-sm bg-bg p-3 font-mono text-xs [overflow-wrap:anywhere]">{children}</pre>
    </div>
  );
}

function responseText({ status, headers, body }: TryResult): string {
  const lines = Object.entries(headers).map(([name, value]) => `${name}: ${value}`);
  return [`HTTP ${status}`, ...lines, "", JSON.stringify(body, null, 2)].join("\n");
}

export function TryPanel({ onSent }: { onSent: () => void }) {
  const { mutate, data, error, isPending, variables } = useMutation({ mutationFn: tryOne, onSuccess: onSent });
  const chosen = CASES.find((c) => c.name === variables) ?? CASES[0]!;
  return (
    <Panel title="Send one request" note="It goes through the real gateway to the simulated providers. You see what a caller gets.">
      <div className="space-y-4 p-4">
        <div className="flex flex-wrap gap-2">
          {CASES.map((c) => (
            <Button key={c.name} variant="secondary" aria-pressed={variables === c.name} disabled={isPending} onClick={() => mutate(c.name)}>
              {c.label}
            </Button>
          ))}
        </div>
        <p role="status" className="text-sm">
          {isPending
            ? "Waiting for the answer."
            : error
              ? error instanceof ApiError
                ? `${error.message}.`
                : "The gateway could not be reached."
              : data
                ? explain(chosen.name, data)
                : "Pick one. The last three show what happens when something goes wrong."}
        </p>
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <Code label="Request">{curl(chosen)}</Code>
          {data && <Code label={`Response in ${formatMs(data.took_ms)}`}>{responseText(data)}</Code>}
        </div>
      </div>
    </Panel>
  );
}
