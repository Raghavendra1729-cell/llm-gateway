import { formatNumber } from "../../lib/format";

type Item = { key: string; label: string; help?: string; count: number };

/** Rows with a count and a bar, the longest bar for the largest count. */
export function CountList({ items, tone }: { items: Item[]; tone: "accent" | "warn" }) {
  const max = Math.max(1, ...items.map((item) => item.count));
  return (
    <ul className="divide-y divide-rule">
      {items.map((item) => (
        <li key={item.key} className="px-4 py-3">
          <div className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 truncate font-medium">{item.label}</span>
            <span className="font-semibold">{formatNumber(item.count)}</span>
          </div>
          {item.help && <p className="text-xs text-ink-3">{item.help}</p>}
          <div aria-hidden className="mt-2 h-1 rounded-full bg-off-soft">
            <div className={`h-1 rounded-full ${tone === "warn" ? "bg-warn" : "bg-accent"}`} style={{ width: `${(item.count / max) * 100}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}
