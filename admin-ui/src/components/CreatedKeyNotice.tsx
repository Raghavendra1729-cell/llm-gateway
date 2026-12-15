import { useEffect, useRef, useState } from "react";
import type { CreatedKey } from "../api/types";
import { Button } from "./Button";

type CopyState = "idle" | "copied" | "failed";

export function CreatedKeyNotice({ created, onDismiss }: { created: CreatedKey; onDismiss: () => void }) {
  const [copyState, setCopyState] = useState<CopyState>("idle");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // Chrome's scrollIntoView returns a promise, and React would call a returned value as cleanup.
    void box.current?.scrollIntoView?.({ block: "nearest" });
  }, []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
  }

  return (
    <div ref={box} role="alert" className="mb-6 rounded-md border border-accent bg-accent-soft p-4">
      <p className="font-semibold">Key created for {created.name}</p>
      <p className="mb-3 text-ink-2">Copy it now. You will not see this key again; if it is lost, disable it and create a new one.</p>
      <code className="mb-3 block break-all rounded-sm bg-panel px-2 py-1.5 font-mono">{created.key}</code>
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
