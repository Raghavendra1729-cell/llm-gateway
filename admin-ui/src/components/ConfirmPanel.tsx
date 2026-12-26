import { useEffect, useRef, type KeyboardEvent } from "react";
import { Button } from "./Button";

type Props = {
  question: string;
  confirmLabel: string;
  disabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
};

/** The question before something that cannot be taken back in one click. Escape cancels. */
export function ConfirmPanel({ question, confirmLabel, disabled, onConfirm, onCancel }: Props) {
  const confirm = useRef<HTMLButtonElement>(null);
  useEffect(() => confirm.current?.focus(), []);

  function cancelOnEscape(event: KeyboardEvent) {
    if (event.key === "Escape") onCancel();
  }

  return (
    <div role="group" aria-label={question} className="flex flex-wrap items-center gap-2" onKeyDown={cancelOnEscape}>
      <p className="text-sm text-ink-2">{question}</p>
      <div className="flex gap-2">
        <Button ref={confirm} variant="danger" disabled={disabled} onClick={onConfirm}>{confirmLabel}</Button>
        <Button variant="quiet" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
