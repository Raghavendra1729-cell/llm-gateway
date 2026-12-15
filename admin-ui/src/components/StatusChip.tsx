import type { Dot, ProviderStatus, Tone } from "../lib/providerStatus";

const toneClasses: Record<Tone, { text: string; soft: string; bg: string; border: string }> = {
  ok: { text: "text-ok", soft: "bg-ok-soft", bg: "bg-ok", border: "border-ok" },
  warn: { text: "text-warn", soft: "bg-warn-soft", bg: "bg-warn", border: "border-warn" },
  bad: { text: "text-bad", soft: "bg-bad-soft", bg: "bg-bad", border: "border-bad" },
  off: { text: "text-off", soft: "bg-off-soft", bg: "bg-off", border: "border-off" },
};

function dotClass(dot: Dot, tone: Tone): string {
  const c = toneClasses[tone];
  switch (dot) {
    case "filled":
      return c.bg;
    case "ring":
      return `border-2 ${c.border}`;
    case "dashed":
      return `border-2 border-dashed ${c.border}`;
    case "half":
      return `${c.text} border border-current bg-[linear-gradient(90deg,currentColor_50%,transparent_50%)]`;
    case "faint":
      return `${c.bg} opacity-50`;
  }
}

export function StatusDot({ dot, tone }: { dot: Dot; tone: Tone }) {
  return <span aria-hidden className={`inline-block size-2 shrink-0 rounded-full ${dotClass(dot, tone)}`} />;
}

export function Chip({ tone, dot, label }: { tone: Tone; dot: Dot; label: string }) {
  const c = toneClasses[tone];
  return (
    <span className={`inline-flex h-[22px] whitespace-nowrap items-center gap-1.5 rounded-[4px] px-2 text-xs font-medium transition-colors duration-300 motion-reduce:transition-none ${c.soft} ${c.text}`}>
      <StatusDot dot={dot} tone={tone} />
      {label}
    </span>
  );
}

export function StatusChip({ status }: { status: ProviderStatus }) {
  return <Chip tone={status.tone} dot={status.dot} label={status.label} />;
}
