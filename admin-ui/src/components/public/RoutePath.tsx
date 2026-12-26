import type { CSSProperties } from "react";
import type { Step, StepState } from "../../lib/route";

const look: Record<StepState, { word: string; circle: string; line: string; icon: string | null }> = {
  idle: { word: "", circle: "border-2 border-field bg-panel text-ink-2", line: "bg-rule-strong", icon: null },
  passed: { word: "Passed", circle: "bg-accent text-on-accent", line: "bg-accent", icon: "M4 8.5 7 11.5 12.5 5" },
  rerouted: { word: "Failed over", circle: "bg-warn text-panel", line: "bg-warn", icon: "M3 4.5h4l3 7h3.5M11.5 9.5l2 2-2 2" },
  stopped: { word: "Stopped", circle: "bg-bad text-panel", line: "bg-rule-strong", icon: "M4.5 4.5l7 7M11.5 4.5l-7 7" },
  skipped: { word: "Skipped", circle: "border-2 border-dashed border-field bg-panel", line: "bg-rule-strong", icon: null },
};

function StepItem({ step, index, last }: { step: Step; index: number; last: boolean }) {
  const { word, circle, line, icon } = look[step.state];
  return (
    <li className={`${step.state === "idle" ? "" : "route-step"} relative flex gap-3 pb-5 last:pb-0 lg:block lg:pb-0 lg:pr-4`} style={{ "--step": index } as CSSProperties}>
      {!last && <span aria-hidden className={`absolute left-[13px] top-7 bottom-0 w-0.5 lg:left-7 lg:right-0 lg:top-[13px] lg:bottom-auto lg:h-0.5 lg:w-auto ${line}`} />}
      <span aria-hidden className={`relative flex size-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${circle}`}>
        {icon ? (
          <svg viewBox="0 0 16 16" className="size-4 fill-none stroke-current" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
            <path d={icon} />
          </svg>
        ) : (
          step.state === "idle" && index + 1
        )}
      </span>
      <div className="min-w-0 lg:mt-2">
        <p className="font-semibold">
          {step.name}
          {word && <span className="sr-only">: {word}</span>}
        </p>
        <p className="text-sm text-ink-2">{step.note}</p>
      </div>
    </li>
  );
}

/** The path of one request through the gateway, left to right, or top to bottom on a phone. */
export function RoutePath({ steps }: { steps: Step[] }) {
  return (
    <ol aria-label="The path of the request" className="grid lg:grid-cols-5">
      {steps.map((step, index) => (
        <StepItem key={step.name} step={step} index={index} last={index === steps.length - 1} />
      ))}
    </ol>
  );
}
