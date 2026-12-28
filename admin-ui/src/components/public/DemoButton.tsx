import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../../api/client";
import { startExampleRun, type Run } from "../../api/public";
import { PUBLIC_PAGE } from "../../hooks/usePublicPage";
import { useWait } from "../../hooks/useWait";
import { sentence } from "../../lib/format";
import { Button } from "../Button";
import { WaitMessage } from "../WaitMessage";

function describe(error: Error): string {
  if (!(error instanceof ApiError)) return "The gateway could not be reached. Check your connection and try again.";
  if (error.status === 429) return sentence(error.message);
  return "The example run could not start. Try again in a minute.";
}

export function DemoButton({ run }: { run: Run | null }) {
  const client = useQueryClient();
  const { wait, left, start, clear } = useWait();
  const { mutate, isPending, error } = useMutation({
    mutationFn: startExampleRun,
    onMutate: clear,
    // Waits for the page, which then says that the run is going.
    onSuccess: () => client.invalidateQueries({ queryKey: PUBLIC_PAGE }),
    onError: (failure) => {
      if (failure instanceof ApiError && failure.retryAfter !== null) start(failure.retryAfter);
    },
  });
  const live = run?.live === true;
  const busy = isPending || live;
  const problem = error && !live && (wait ? <WaitMessage reason={describe(error)} wait={wait} left={left} /> : describe(error));

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
      <Button onClick={() => mutate()} disabled={busy || left > 0}>
        {busy ? "Sending example traffic" : "Run example traffic"}
      </Button>
      {live && (
        <p className="text-sm text-ink-2">
          {run.requests.length + run.refused_at.length} of {run.total} done
        </p>
      )}
      <p role="status" className="text-sm text-ink-2">
        {problem || (live && <span className="sr-only">The run is going. It takes about 25 seconds.</span>)}
      </p>
    </div>
  );
}
