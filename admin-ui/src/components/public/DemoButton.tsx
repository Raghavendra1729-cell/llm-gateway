import { useMutation } from "@tanstack/react-query";
import { startPublicDemo, type DemoProgress } from "../../api/public";
import { ApiError } from "../../api/client";
import { Button } from "../Button";

export const DEMO_RUN_KEY = "gw-demo-run";

function describe(error: unknown): string {
  if (error instanceof ApiError && error.status === 429) return error.message;
  if (error instanceof ApiError && error.code === "demo_disabled") return "The demo is switched off right now.";
  return "The example run could not start. Try again later.";
}

// Private windows can refuse storage. Then the run before this one just expires by itself.
function storage(action: () => string | null | void): string | null {
  try {
    return action() ?? null;
  } catch {
    return null;
  }
}

const progressLine = (p: DemoProgress) =>
  `${p.sent} of ${p.total} sent: ${p.ok} answered, ${p.failovers} failed over, ${p.refused} refused` +
  (p.failed > 0 ? `, ${p.failed} failed` : "");

type Props = { onStart: (runId: string) => void; progress: DemoProgress | undefined; running: boolean };

export function DemoButton({ onStart, progress, running }: Props) {
  const { mutate, isPending, error } = useMutation({
    mutationFn: () => startPublicDemo(storage(() => localStorage.getItem(DEMO_RUN_KEY)) ?? undefined),
    onSuccess: ({ run_id }) => {
      storage(() => localStorage.setItem(DEMO_RUN_KEY, run_id));
      onStart(run_id);
    },
  });
  const busy = isPending || running;

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <Button onClick={() => mutate()} disabled={busy}>
        {busy ? "Sending example traffic" : "Run example traffic"}
      </Button>
      <p role="status" className="text-sm text-ink-2">
        {error ? describe(error) : progress ? progressLine(progress) : null}
      </p>
    </div>
  );
}
