import { useState, type ReactNode } from "react";
import { Button } from "./Button";

type Props = { children: ReactNode; code?: string };

export function EmptyState({ children, code }: Props) {
  const [copy, setCopy] = useState<"idle" | "copied" | "failed">("idle");

  async function copyCode() {
    try {
      await navigator.clipboard.writeText(code ?? "");
      setCopy("copied");
    } catch {
      setCopy("failed");
    }
  }

  return (
    <div className="py-8 text-ink-2">
      <p>{children}</p>
      {code && (
        <div className="mt-3 flex items-center gap-2 rounded-sm border border-rule bg-bg p-2">
          <pre className="min-w-0 flex-1 overflow-x-auto font-mono text-sm text-ink">{code}</pre>
          <Button variant="quiet" onClick={() => void copyCode()}>
            {copy === "copied" ? "Copied" : copy === "failed" ? "Copy failed" : "Copy"}
          </Button>
        </div>
      )}
    </div>
  );
}
