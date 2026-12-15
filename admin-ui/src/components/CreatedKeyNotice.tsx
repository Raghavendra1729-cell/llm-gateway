import { useState } from "react";
import type { CreatedKey } from "../api/types";
import { Button } from "./Button";

type CopyState = "idle" | "copied" | "failed";

export function CreatedKeyNotice({ created, onDismiss }: { created: CreatedKey; onDismiss: () => void }) {
  const [copyState, setCopyState] = useState<CopyState>("idle");

  async function copy() {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
  }

  return (
    <div role="alert" className="mb-6 border-l-4 border-accent bg-accent-soft p-4">
      <p className="font-semibold">Key created for {created.name}</p>
      <p className="mb-2 text-ink-2">This key will not be shown again. Copy it now.</p>
      <code className="mb-3 block break-all rounded-[4px] bg-panel px-2 py-1.5 font-mono">{created.key}</code>
      <div className="flex items-center gap-3">
        <Button onClick={copy}>{copyState === "copied" ? "Copied" : "Copy key"}</Button>
        <Button variant="quiet" onClick={onDismiss}>Dismiss</Button>
      </div>
      {copyState === "failed" && (
        <p className="mt-2 text-bad">Could not copy to the clipboard. Select the key above and copy it by hand.</p>
      )}
    </div>
  );
}
