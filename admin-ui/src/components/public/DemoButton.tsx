import { useState } from "react";
import { startPublicDemo, type DemoProgress } from "../../api/public";
import { ApiError } from "../../api/client";
import { Button } from "../Button";

export const DEMO_RUN_KEY = "gw-demo-run";

type Problem = { kind: "limited" | "off" | "failed"; text: string };

function describe(error: unknown): Problem {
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

export const progressLine = (p: DemoProgress) =>
  `${p.sent}/${p.total} sent · ${p.ok} ok · ${p.failovers} failed over · ${p.refused} refused` +
  (p.failed > 0 ? ` · ${p.failed} failed` : "");

type Props = { onStart: (runId: string) => void; progress: DemoProgress | undefined; running: boolean };

export function DemoButton({ onStart, progress, running }: Props) {
  const [starting, setStarting] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const busy = starting || running;

  async function run() {
    setStarting(true);
    setProblem(null);
    try {
      const previous = storage(() => localStorage.getItem(DEMO_RUN_KEY));
      const started = await startPublicDemo(previous ?? undefined);
      storage(() => localStorage.setItem(DEMO_RUN_KEY, started.run_id));
      onStart(started.run_id);
    } catch (error) {
      setProblem(describe(error));
    } finally {
      setStarting(false);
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
          {busy ? "Running" : "Run example traffic"}
        </Button>
        <p role="status" className={`text-sm ${problem || !progress ? "text-ink-2" : "text-ok"}`}>
          {problem ? problem.text : progress ? progressLine(progress) : null}
        </p>
      </div>
      <p className="mt-1 max-w-[75ch] text-xs text-ink-3">
        Sends ~45 example requests through the real gateway to a simulated provider. Costs no AI tokens. Example rows delete themselves after 30 minutes.
      </p>
    </div>
  );
}
