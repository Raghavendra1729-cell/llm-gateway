import { useState, type ReactNode } from "react";
import type { TimePoint } from "../../api/public";
import { formatCompact, formatMs, formatNumber } from "../../lib/format";

const HEIGHT = "h-40";
const LOCALE = "en-GB";

export function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const lead = value / power;
  return (lead <= 1 ? 1 : lead <= 2 ? 2 : lead <= 5 ? 5 : 10) * power;
}

const axisTime = (iso: string, bucket: "hour" | "day") => {
  const date = new Date(iso);
  return bucket === "hour"
    ? date.toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleDateString(LOCALE, { day: "numeric", month: "short" });
};

const tipTime = (iso: string, bucket: "hour" | "day") =>
  bucket === "hour"
    ? new Date(iso).toLocaleString(LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : new Date(iso).toLocaleDateString(LOCALE, { weekday: "short", day: "numeric", month: "short" });

type FrameProps = {
  points: TimePoint[];
  bucket: "hour" | "day";
  max: number;
  format: (value: number) => string;
  label: string;
  plot: ReactNode;
  tip: (point: TimePoint) => ReactNode;
};

function Frame({ points, bucket, max, format, label, plot, tip }: FrameProps) {
  const [hover, setHover] = useState<number | null>(null);
  const n = points.length;
  if (n === 0) return <p className={`flex ${HEIGHT} items-center justify-center text-sm text-ink-3`}>No data in this range yet.</p>;
  const fraction = hover === null ? 0 : (hover + 0.5) / n;
  const place = (event: { clientX: number; currentTarget: HTMLElement }) => {
    const box = event.currentTarget.getBoundingClientRect();
    setHover(Math.min(n - 1, Math.max(0, Math.floor(((event.clientX - box.left) / box.width) * n))));
  };
  const middle = Math.floor((n - 1) / 2);
  return (
    <div className="grid grid-cols-[auto_1fr] gap-x-2">
      <div aria-hidden className={`flex ${HEIGHT} flex-col justify-between text-right text-xs leading-none text-ink-3`}>
        <span>{format(max)}</span>
        <span>{format(max / 2)}</span>
        <span>0</span>
      </div>
      <div
        className={`relative ${HEIGHT} touch-pan-y border-b border-rule-strong`}
        onPointerMove={place}
        onPointerDown={place}
        onPointerLeave={() => setHover(null)}
      >
        <span aria-hidden className="absolute inset-x-0 top-0 border-t border-dashed border-rule" />
        <span aria-hidden className="absolute inset-x-0 top-1/2 border-t border-dashed border-rule" />
        <svg role="img" aria-label={label} viewBox={`0 0 ${n} 100`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full overflow-visible">
          {plot}
        </svg>
        {hover !== null && (
          <>
            <span aria-hidden className="pointer-events-none absolute inset-y-0 w-px bg-ink-3" style={{ left: `${fraction * 100}%` }} />
            <div
              className="pointer-events-none absolute top-1 z-10 whitespace-nowrap rounded-sm border border-rule-strong bg-panel px-2 py-1 text-xs shadow-sm"
              style={{ left: `${fraction * 100}%`, transform: fraction < 0.25 ? "translateX(4px)" : fraction > 0.75 ? "translateX(calc(-100% - 4px))" : "translateX(-50%)" }}
            >
              <p className="font-medium">{tipTime(points[hover]!.t, bucket)}</p>
              {tip(points[hover]!)}
            </div>
          </>
        )}
      </div>
      <span />
      <div aria-hidden className="mt-1 flex justify-between text-xs text-ink-3">
        <span>{axisTime(points[0]!.t, bucket)}</span>
        {n > 2 && <span>{axisTime(points[middle]!.t, bucket)}</span>}
        <span>{axisTime(points[n - 1]!.t, bucket)}</span>
      </div>
    </div>
  );
}

type ChartProps = { points: TimePoint[]; bucket: "hour" | "day" };

export function TrafficChart({ points, bucket }: ChartProps) {
  const max = niceMax(Math.max(0, ...points.map((p) => p.requests)));
  const total = points.reduce((sum, p) => sum + p.requests, 0);
  const errors = points.reduce((sum, p) => sum + p.errors, 0);
  return (
    <Frame
      points={points}
      bucket={bucket}
      max={max}
      format={formatCompact}
      label={`Requests per ${bucket}: ${formatNumber(total)} in total, ${formatNumber(errors)} errors`}
      plot={points.map((p, i) => (
        <g key={p.t}>
          <rect x={i + 0.12} y={100 - (p.requests / max) * 100} width={0.76} height={(p.requests / max) * 100} className="fill-accent" />
          {p.errors > 0 && (
            <rect x={i + 0.12} y={100 - (p.errors / max) * 100} width={0.76} height={Math.max(1.5, (p.errors / max) * 100)} className="fill-bad" />
          )}
        </g>
      ))}
      tip={(p) => (
        <p className="text-ink-2">
          {formatNumber(p.requests)} requests, {formatNumber(p.errors)} errors, {formatNumber(p.refused)} refused
        </p>
      )}
    />
  );
}

function segments(points: TimePoint[], pick: (p: TimePoint) => number | null, max: number): string {
  const parts: string[] = [];
  let run: [number, number][] = [];
  const flush = () => {
    if (run.length === 1) parts.push(`M${run[0]![0] - 0.2} ${run[0]![1]} L${run[0]![0] + 0.2} ${run[0]![1]}`);
    else if (run.length > 1) parts.push("M" + run.map(([x, y]) => `${x} ${y}`).join(" L"));
    run = [];
  };
  points.forEach((p, i) => {
    const value = pick(p);
    if (value === null) flush();
    else run.push([i + 0.5, 100 - Math.min(1, value / max) * 100]);
  });
  flush();
  return parts.join(" ");
}

export function LatencyChart({ points, bucket }: ChartProps) {
  const top = Math.max(0, ...points.map((p) => p.p95_ms ?? p.p50_ms ?? 0));
  const max = niceMax(top);
  const line = "fill-none [vector-effect:non-scaling-stroke]";
  return (
    <Frame
      points={points}
      bucket={bucket}
      max={max}
      format={formatMs}
      label={`Latency per ${bucket}: p50 and p95 in milliseconds`}
      plot={
        <>
          <path d={segments(points, (p) => p.p95_ms, max)} className={`${line} stroke-warn`} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
          <path d={segments(points, (p) => p.p50_ms, max)} className={`${line} stroke-accent`} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
        </>
      }
      tip={(p) => (
        <p className="text-ink-2">
          p50 {formatMs(p.p50_ms)}, p95 {formatMs(p.p95_ms)}
        </p>
      )}
    />
  );
}

export function TokensChart({ points, bucket }: ChartProps) {
  const max = niceMax(Math.max(0, ...points.map((p) => p.prompt_tokens + p.completion_tokens)));
  return (
    <Frame
      points={points}
      bucket={bucket}
      max={max}
      format={formatCompact}
      label={`Tokens per ${bucket}, split into prompt and completion`}
      plot={points.map((p, i) => {
        const prompt = (p.prompt_tokens / max) * 100;
        const completion = (p.completion_tokens / max) * 100;
        return (
          <g key={p.t}>
            <rect x={i + 0.12} y={100 - prompt} width={0.76} height={prompt} className="fill-accent" />
            <rect x={i + 0.12} y={100 - prompt - completion} width={0.76} height={completion} className="fill-ok" />
          </g>
        );
      })}
      tip={(p) => (
        <p className="text-ink-2">
          {formatCompact(p.prompt_tokens)} read, {formatCompact(p.completion_tokens)} written
        </p>
      )}
    />
  );
}

export function Legend({ items }: { items: { label: string; className: string }[] }) {
  return (
    <ul className="flex gap-3 text-xs text-ink-2">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5">
          <span aria-hidden className={`inline-block size-2 rounded-[2px] ${item.className}`} />
          {item.label}
        </li>
      ))}
    </ul>
  );
}
