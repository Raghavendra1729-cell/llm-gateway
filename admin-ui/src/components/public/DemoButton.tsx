import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { runPublicDemo } from "../../api/public";
import { ApiError } from "../../api/client";
import { formatMs } from "../../lib/format";
import { Button } from "../Button";

type Outcome = { kind: "done" | "limited" | "off" | "failed"; text: string };

function describe(error: unknown): Outcome {
  if (error instanceof ApiError && error.status === 429) {
    return { kind: "limited", text: error.message || "Too many demo runs. Try again later." };
  }
  if (error instanceof ApiError && error.code === "demo_disabled") return { kind: "off", text: "Demo is off right now." };
  return { kind: "failed", text: "The demo could not run. Try again later." };
}

export function DemoButton() {
  const client = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  async function run() {
    setBusy(true);
    setOutcome(null);
    try {
      const r = await runPublicDemo();
      const parts = [`${r.sent} sent`, `${r.ok} ok`];
      if (r.failed > 0) parts.push(`${r.failed} failed`);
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
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <p role="status" className={`text-sm ${outcome?.kind === "done" ? "text-ok" : "text-ink-2"}`}>
        {outcome?.text}
      </p>
      <Button variant="secondary" onClick={() => void run()} disabled={busy}>
        {busy && (
          <svg aria-hidden viewBox="0 0 16 16" className="mr-2 size-3.5 animate-spin">
            <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2" />
            <path d="M14 8a6 6 0 0 0-6-6" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
          </svg>
        )}
        {busy ? "Sending" : "Send 10 test requests"}
      </Button>
    </div>
  );
}
