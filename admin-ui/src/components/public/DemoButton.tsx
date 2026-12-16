import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { runPublicDemo } from "../../api/public";
import { ApiError } from "../../api/client";
import { formatMs } from "../../lib/format";
import { Button } from "../Button";

export const DEMO_RUN_KEY = "gw-demo-run";

type Outcome = { kind: "done" | "limited" | "off" | "failed"; text: string };

function describe(error: unknown): Outcome {
  if (error instanceof ApiError && error.status === 429) {
    return { kind: "limited", text: error.message || "Too many example runs. Try again later." };
  }
  if (error instanceof ApiError && error.code === "demo_disabled") return { kind: "off", text: "Demo is off right now." };
  return { kind: "failed", text: "The example run could not start. Try again later." };
}

function storage(action: () => string | null | void): string | null {
  try {
    return action() ?? null;
  } catch {
    return null;
  }
}

export function DemoButton() {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  async function run() {
    setBusy(true);
    setOutcome(null);
    try {
      const previous = storage(() => localStorage.getItem(DEMO_RUN_KEY));
      const r = await runPublicDemo(previous ?? undefined);
      storage(() => localStorage.setItem(DEMO_RUN_KEY, r.run_id));
      const parts = [`${r.sent} sent`, `${r.ok} ok`];
      if (r.failed > 0) parts.push(`${r.failed} failed over to the backup or errored`);
      if (r.p50_ms !== null) parts.push(`p50 ${formatMs(r.p50_ms)}`);
      setOutcome({ kind: "done", text: parts.join(", ") });
      await client.invalidateQueries({ queryKey: ["public"] });
    } catch (error) {
      setOutcome(describe(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <Button onClick={() => void run()} disabled={busy}>
          {busy && (
            <svg aria-hidden viewBox="0 0 16 16" className="mr-2 size-3.5 animate-spin">
              <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2" />
              <path d="M14 8a6 6 0 0 0-6-6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          )}
          {busy ? "Sending" : "Run example traffic"}
        </Button>
        <p role="status" className={`text-sm ${outcome?.kind === "done" ? "text-ok" : "text-ink-2"}`}>
          {outcome?.text}
        </p>
      </div>
      <p className="mt-1 max-w-[75ch] text-xs text-ink-3">
        Sends ~45 example requests through the real gateway to a simulated provider. Costs no AI tokens. Example rows delete themselves after 30 minutes.
      </p>
    </div>
  );
}
