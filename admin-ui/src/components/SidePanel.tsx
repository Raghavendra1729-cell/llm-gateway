import { Button } from "./Button";
import { useEffect, useId, useRef, type ReactNode } from "react";

type Props = { title: string; onClose: () => void; children: ReactNode };

export function SidePanel({ title, onClose, children }: Props) {
  const panel = useRef<HTMLElement>(null);
  const titleId = useId();

  useEffect(() => {
    const opener = document.activeElement;
    panel.current?.focus();
    return () => {
      if (opener instanceof HTMLElement) opener.focus();
    };
  }, []);

  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  return (
    <aside
      ref={panel}
      tabIndex={-1}
      role="dialog"
      aria-modal="false"
      aria-labelledby={titleId}
      className="fixed inset-y-0 right-0 z-30 w-[420px] max-w-full overflow-y-auto border-l border-rule bg-panel p-5 shadow-[0_8px_24px_rgb(19_26_33/0.12)]"
    >
      <div className="mb-4 flex items-center justify-between gap-3">
        <h2 id={titleId} className="break-all text-base font-semibold">{title}</h2>
        <Button variant="quiet" onClick={onClose}>Close</Button>
      </div>
      {children}
    </aside>
  );
}
