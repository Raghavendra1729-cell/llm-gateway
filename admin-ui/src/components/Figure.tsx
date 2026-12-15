type Props = { value: string; label: string; note?: string; tone?: "warn" };

export function Figure({ value, label, note, tone }: Props) {
  return (
    <div>
      <p className="flex items-baseline gap-2">
        <span className={`text-fig font-semibold ${tone === "warn" ? "text-warn" : ""}`}>{value}</span>
        <span className="text-sm text-ink-2">{label}</span>
      </p>
      {note && <p className="text-xs text-ink-3">{note}</p>}
    </div>
  );
}
