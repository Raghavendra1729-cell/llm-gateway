import { useEffect, useRef, useState } from "react";
import { Button } from "./Button";
import { ConfirmPanel } from "./ConfirmPanel";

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
  const trigger = useRef<HTMLButtonElement>(null);
  const opened = useRef(false);

  useEffect(() => {
    if (asking) {
      opened.current = true;
    } else if (opened.current) {
      trigger.current?.focus();
    }
  }, [asking]);

  if (!asking) {
    return (
      <Button ref={trigger} variant={variant} disabled={disabled} aria-label={accessibleLabel} onClick={() => setAsking(true)}>
        {label}
      </Button>
    );
  }
  return (
    <ConfirmPanel
      question={question}
      confirmLabel={confirmLabel}
      disabled={disabled}
      onCancel={() => setAsking(false)}
      onConfirm={() => {
        setAsking(false);
        onConfirm();
      }}
    />
  );
}
