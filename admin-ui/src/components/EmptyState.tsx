import type { ReactNode } from "react";
import { copyLabel, useCopy } from "../hooks/useCopy";
import { Button } from "./Button";

type Props = { children: ReactNode; code?: string };

export function EmptyState({ children, code }: Props) {
  const { state, copy } = useCopy();
  return (
    <div className="rounded-md border border-dashed border-rule-strong px-4 py-8 text-ink-2">
      <p>{children}</p>
      {code && (
        <div className="mt-3 flex items-center gap-2 rounded-sm border border-rule bg-panel p-2">
          <pre tabIndex={0} aria-label="Example request" className="min-w-0 flex-1 overflow-x-auto font-mono text-sm text-ink">{code}</pre>
          <Button variant="quiet" onClick={() => copy(code)}>{copyLabel[state]}</Button>
        </div>
      )}
    </div>
  );
}
