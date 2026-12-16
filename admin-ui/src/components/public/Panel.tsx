import type { ReactNode } from "react";

type Props = { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string };

export function Panel({ title, note, actions, children, className = "" }: Props) {
  return (
    <section aria-label={title} className={`min-w-0 rounded-md border border-rule bg-panel ${className}`}>
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-rule px-4 py-3">
        <div className="min-w-0">
          <h2 className="text-md font-semibold">{title}</h2>
          {note && <p className="text-xs text-ink-3">{note}</p>}
        </div>
        {actions}
      </header>
      {children}
    </section>
  );
}

export function Unavailable({ children = "Waiting for data." }: { children?: ReactNode }) {
  return <p className="px-4 py-8 text-center text-sm text-ink-3">{children}</p>;
}
