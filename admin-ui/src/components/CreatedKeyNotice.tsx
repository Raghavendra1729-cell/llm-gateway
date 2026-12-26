import { useEffect, useId, useRef } from "react";
import type { CreatedKey } from "../api/types";
import { useCopy } from "../hooks/useCopy";
import { Button } from "./Button";
import { ConfirmAction } from "./ConfirmAction";

/** The only time the full key is on screen, so closing it before a copy needs a second click. */
export function CreatedKeyNotice({ created, onDismiss }: { created: CreatedKey; onDismiss: () => void }) {
  const { state, copy } = useCopy();
  const copyButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  useEffect(() => copyButton.current?.focus(), []);

  return (
    <section aria-labelledby={titleId} className="mb-6 rounded-md border-2 border-accent bg-accent-soft p-4">
      <h2 id={titleId} className="text-md font-semibold">Key created for {created.name}</h2>
      <p className="mb-3 text-ink-2">Copy it now. You will not see this key again; if it is lost, disable it and create a new one.</p>
      <code className="mb-3 block select-all break-all rounded-sm bg-panel px-3 py-2 font-mono text-md">{created.key}</code>
      <div className="flex flex-wrap items-center gap-3">
        <Button ref={copyButton} onClick={() => copy(created.key)}>{state === "copied" ? "Copied" : "Copy key"}</Button>
        {state === "copied" ? (
          <Button variant="secondary" onClick={onDismiss}>Done</Button>
        ) : (
          <ConfirmAction label="Close" question="Close without copying? The key is gone after this." confirmLabel="Close anyway" onConfirm={onDismiss} />
        )}
      </div>
      <p role="status" className="mt-2 text-bad empty:mt-0">
        {state === "failed" && "Could not copy to the clipboard. Select the key above and copy it by hand."}
      </p>
    </section>
  );
}
