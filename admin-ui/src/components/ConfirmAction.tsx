import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { Button } from "./Button";

type Props = {
  label: string;
  accessibleLabel?: string;
  question: string;
  confirmLabel: string;
  disabled?: boolean;
  variant?: "quiet" | "secondary";
  onConfirm: () => void;
};

export function ConfirmAction({ label, accessibleLabel, question, confirmLabel, disabled, variant = "quiet", onConfirm }: Props) {
  const [asking, setAsking] = useState(false);
  const confirm = useRef<HTMLButtonElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const opened = useRef(false);

  useEffect(() => {
    if (asking) {
      opened.current = true;
      confirm.current?.focus();
    } else if (opened.current) {
      trigger.current?.focus();
    }
  }, [asking]);

  function cancelOnEscape(event: KeyboardEvent) {
    if (event.key === "Escape") setAsking(false);
  }

  if (!asking) {
    return (
      <Button ref={trigger} variant={variant} disabled={disabled} aria-label={accessibleLabel} onClick={() => setAsking(true)}>
        {label}
      </Button>
    );
  }
  return (
    <span role="group" aria-label={question} className="inline-flex flex-wrap items-center justify-end gap-2" onKeyDown={cancelOnEscape}>
      <span className="text-sm text-ink-2">{question}</span>
      <Button
        ref={confirm}
        variant="danger"
        disabled={disabled}
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {confirmLabel}
      </Button>
      <Button variant="quiet" onClick={() => setAsking(false)}>
        Cancel
      </Button>
    </span>
  );
}
