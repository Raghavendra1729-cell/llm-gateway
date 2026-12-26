type Tone = "accent" | "warn" | "bad";

const fillColor: Record<Tone, string> = { accent: "bg-accent", warn: "bg-warn", bad: "bg-bad" };

const toneFor = (ratio: number): Tone => (ratio >= 1 ? "bad" : ratio >= 0.8 ? "warn" : "accent");

export function BudgetBar({ used, budget }: { used: number | null; budget: number }) {
  const ratio = used === null ? 0 : budget > 0 ? used / budget : 1;
  const tone = toneFor(ratio);
  return (
    <div
      role="meter"
      aria-label="Tokens used today"
      aria-valuemin={0}
      aria-valuemax={budget}
      aria-valuenow={used ?? undefined}
      data-tone={used === null ? undefined : tone}
      className="mt-1 h-1 w-[120px] max-md:w-full overflow-hidden rounded-sm bg-rule"
    >
      {used !== null && (
        <div data-fill className={`h-full ${fillColor[tone]}`} style={{ width: `${Math.min(ratio, 1) * 100}%` }} />
      )}
    </div>
  );
}
