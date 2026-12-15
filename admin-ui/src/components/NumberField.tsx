type Props = { label: string; value: string; onChange: (value: string) => void; optional?: boolean; invalid?: boolean; describedBy?: string };

export function NumberField({ label, value, onChange, optional, invalid, describedBy }: Props) {
  return (
    <label className="block">
      <span className="mb-1 block text-ink-2">{optional ? `${label} (optional)` : label}</span>
      <input
        inputMode="numeric"
        aria-invalid={invalid || undefined}
        aria-describedby={invalid ? describedBy : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="input w-28"
      />
    </label>
  );
}
