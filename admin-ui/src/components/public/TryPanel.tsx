import { useMutation } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { tryOne, type TryCase, type TryResult } from "../../api/public";
import { useWait } from "../../hooks/useWait";
import { formatAdded, formatMs, sentence } from "../../lib/format";
import { idleSteps, stepsFor } from "../../lib/route";
import { Button } from "../Button";
import { WaitMessage } from "../WaitMessage";
import { Code } from "./Code";
import { RoutePath } from "./RoutePath";
import { Section } from "./Section";
import { SplitBar } from "./SplitBar";

const EXAMPLE_KEY = "$KEY is the example key, it stays on the server";

const CASES: { name: TryCase; label: string; model: string; key: string; keyNote: string }[] = [
  { name: "answer", label: "Get an answer", model: "demo-fast", key: "$KEY", keyNote: EXAMPLE_KEY },
  { name: "failover", label: "Break a provider", model: "demo-failover", key: "$KEY", keyNote: EXAMPLE_KEY },
  { name: "unknown_model", label: "Ask for a wrong model", model: "gpt-4o", key: "$KEY", keyNote: EXAMPLE_KEY },
  { name: "wrong_key", label: "Use a wrong key", model: "demo-fast", key: "gw_wrong", keyNote: "gw_wrong is not a real key" },
];

const KEY_LIMITED = "The example key is at its limit.";

const curl = ({ model, key }: { model: string; key: string }) =>
  `curl ${window.location.origin}/v1/chat/completions \\
  -H "Authorization: Bearer ${key}" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${model}", "max_tokens": 11,
       "messages": [{"role": "user", "content": "Say hello."}]}'`;

function explain(name: TryCase, { status, headers }: TryResult): string {
  const provider = headers["x-gateway-provider"];
  if (status === 429) return KEY_LIMITED;
  if (status === 400 || status === 401) return "Refused before any provider was asked, so it cost no tokens.";
  if (status !== 200) return "No provider could answer this time. The error code says why.";
  if (headers["x-gateway-failovers"] !== "0") return `The first provider failed, so the gateway asked ${provider}. The caller just gets the answer.`;
  if (name === "failover") return `sim-a was skipped because its circuit breaker is open: it failed 5 times in 30 seconds. ${provider} answered directly.`;
  return `${provider} answered. The headers show who served it and what is left of the key's limits.`;
}

function responseText({ status, headers, body }: TryResult): string {
  const lines = Object.entries(headers).map(([name, value]) => `${name}: ${value}`);
  return [`HTTP ${status}`, ...lines, "", JSON.stringify(body, null, 2)].join("\n");
}

function RequestTiming({ result }: { result: TryResult }) {
  const { gateway_ms: gateway, provider_ms: provider } = result;
  if (gateway == null || provider == null || gateway + provider === 0) return null;
  return (
    <div className="space-y-2">
      <p className="text-md">
        <strong className="font-semibold text-accent">{formatAdded(gateway)}</strong> added by the gateway, {formatMs(provider)} waiting for the
        simulated provider. The total also covers the key check and the connection.
      </p>
      <SplitBar share={gateway / (gateway + provider)} />
    </div>
  );
}

export function TryPanel({ onSent }: { onSent: () => void }) {
  const { wait, left, start, clear } = useWait();
  const { mutate, data, error, isPending, variables } = useMutation({
    mutationFn: tryOne,
    onMutate: clear,
    onSuccess: (result) => {
      const seconds = Number(result.headers["retry-after"]);
      if (result.status === 429 && seconds > 0) start(seconds);
      onSent();
    },
    onError: (failure) => {
      if (failure instanceof ApiError && failure.retryAfter !== null) start(failure.retryAfter);
    },
  });
  const chosen = CASES.find((c) => c.name === variables) ?? CASES[0]!;

  function message() {
    if (isPending) return "Waiting for the answer.";
    if (!error && !data) return "Pick one. The last three show what happens when something goes wrong.";
    const text = data
      ? explain(chosen.name, data)
      : error instanceof ApiError
        ? sentence(error.message)
        : "The gateway could not be reached. Check your connection and send it again.";
    return wait ? <WaitMessage reason={text} wait={wait} left={left} /> : text;
  }

  return (
    <Section title="Send one request" note="It takes the same path as a request from any of my apps. You see each step and the exact answer.">
      <div className="space-y-6 rounded-md border border-rule bg-panel p-4 md:p-6">
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {CASES.map((c) => (
              <Button
                key={c.name}
                variant={c === chosen ? "primary" : "secondary"}
                aria-pressed={variables === c.name}
                disabled={isPending || left > 0}
                onClick={() => mutate(c.name)}
              >
                {c.label}
              </Button>
            ))}
          </div>
          <p role="status" className="text-md">{message()}</p>
        </div>
        <RoutePath key={data?.headers["x-request-id"] ?? "idle"} steps={data ? stepsFor(data) : idleSteps} />
        <div className={`grid items-start gap-6 ${data ? "lg:grid-cols-2" : ""}`}>
          <div className="min-w-0 space-y-6">
            {data && <RequestTiming result={data} />}
            <Code label={`Request (${chosen.keyNote})`}>{curl(chosen)}</Code>
          </div>
          {data && <Code label={`Response in ${formatMs(data.took_ms)}`}>{responseText(data)}</Code>}
        </div>
      </div>
    </Section>
  );
}
