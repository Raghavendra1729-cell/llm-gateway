import { useId, type ReactNode } from "react";

type Props = { title: string; note: ReactNode; actions?: ReactNode; children: ReactNode };

/** A part of the public page: a heading on the page itself, with the panels under it. */
export function Section({ title, note, actions, children }: Props) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-3">
        <div className="max-w-[70ch]">
          <h2 id={id} className="text-xl font-bold">{title}</h2>
          <p className="mt-1 text-md text-ink-2">{note}</p>
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}
