import { useState, type ReactNode } from "react";
import type { TimePoint } from "../../api/public";
import { formatCompact, formatMs, formatNumber } from "../../lib/format";
import { DataTable, type Column } from "../DataTable";

const HEIGHT = "h-40";
const LOCALE = "en-GB";
// About 2 pixels between the answered and the failed part of a bar.
const STACK_GAP = 1.25;
// Stands on every bar with a failure, so a failure is not shown by colour alone.
export const FAILED_MARK = "×";

export function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const lead = value / power;
  return (lead <= 1 ? 1 : lead <= 2 ? 2 : lead <= 5 ? 5 : 10) * power;
}

const clock = (iso: string) =>
  new Date(iso).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit", second: "2-digit" });

const tableColumns: Column<TimePoint>[] = [
  { header: "From", cell: (p) => clock(p.t) },
  { header: "Requests", align: "right", cell: (p) => formatNumber(p.requests) },
  { header: "Failed", align: "right", cell: (p) => formatNumber(p.errors) },
  { header: "Median", align: "right", cell: (p) => formatMs(p.p50_ms) },
  { header: "95% under", align: "right", cell: (p) => formatMs(p.p95_ms) },
];

type FrameProps = {
  points: TimePoint[];
  max: number;
  format: (value: number) => string;
  label: string;
  plot: ReactNode;
  tip: (point: TimePoint) => ReactNode;
  marks?: ReactNode;
};

function Frame({ points, max, format, label, plot, tip, marks }: FrameProps) {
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
        {marks}
        {hover !== null && (
          <>
            <span aria-hidden className="pointer-events-none absolute inset-y-0 w-px bg-ink-3" style={{ left: `${fraction * 100}%` }} />
            <div
              className="pointer-events-none absolute top-1 z-10 whitespace-nowrap rounded-sm border border-rule-strong bg-panel px-2 py-1 text-xs shadow-sm"
              style={{ left: `${fraction * 100}%`, transform: fraction < 0.25 ? "translateX(4px)" : fraction > 0.75 ? "translateX(calc(-100% - 4px))" : "translateX(-50%)" }}
            >
              <p className="font-medium">{clock(points[hover]!.t)}</p>
              {tip(points[hover]!)}
            </div>
          </>
        )}
      </div>
      <span />
      <div aria-hidden className="mt-1 flex justify-between text-xs text-ink-3">
        <span>{clock(points[0]!.t)}</span>
        {n > 2 && <span>{clock(points[middle]!.t)}</span>}
        <span>{clock(points[n - 1]!.t)}</span>
      </div>
    </div>
  );
}

type ChartProps = { points: TimePoint[] };

export function TrafficChart({ points }: ChartProps) {
  const max = niceMax(Math.max(0, ...points.map((p) => p.requests)));
  const total = points.reduce((sum, p) => sum + p.requests, 0);
  const errors = points.reduce((sum, p) => sum + p.errors, 0);
  return (
    <Frame
      points={points}
      max={max}
      format={formatCompact}
      label={`Requests every 5 seconds: ${formatNumber(total)} in total, ${formatNumber(errors)} failed`}
      plot={points.map((p, i) => {
        const failed = (p.errors / max) * 100;
        const all = (p.requests / max) * 100;
        const gap = p.errors > 0 ? STACK_GAP : 0;
        return (
          <g key={p.t}>
            <rect x={i + 0.12} y={100 - all} width={0.76} height={Math.max(0, all - failed - gap)} className="fill-chart" />
            <rect x={i + 0.12} y={100 - failed} width={0.76} height={failed} className="fill-bad" />
          </g>
        );
      })}
      marks={points.map(
        (p, i) =>
          p.errors > 0 && (
            <span
              key={p.t}
              aria-hidden
              data-failed
              className="pointer-events-none absolute -translate-x-1/2 text-sm leading-none font-bold text-bad"
              style={{ left: `${((i + 0.5) / points.length) * 100}%`, bottom: `${(p.requests / max) * 100}%` }}
            >
              {FAILED_MARK}
            </span>
          ),
      )}
      tip={(p) => (
        <p className="text-ink-2">
          {formatNumber(p.requests)} requests, {formatNumber(p.errors)} failed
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

export function LatencyChart({ points }: ChartProps) {
  const top = Math.max(0, ...points.map((p) => p.p95_ms ?? p.p50_ms ?? 0));
  const max = niceMax(top);
  const line = "fill-none [vector-effect:non-scaling-stroke]";
  return (
    <Frame
      points={points}
      max={max}
      format={formatMs}
      label="Latency every 5 seconds: the median and the time 95% of the requests stayed under"
      plot={
        <>
          <path d={segments(points, (p) => p.p95_ms, max)} className={`${line} stroke-chart-context`} strokeWidth={2} strokeDasharray="5 4" strokeLinecap="round" strokeLinejoin="round" />
          <path d={segments(points, (p) => p.p50_ms, max)} className={`${line} stroke-chart`} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
        </>
      }
      tip={(p) => (
        <p className="text-ink-2">
          median {formatMs(p.p50_ms)}, 95% under {formatMs(p.p95_ms)}
        </p>
      )}
    />
  );
}

/** The same numbers for a keyboard or a screen reader. Slots without requests are left out. */
export function ChartTable({ points }: ChartProps) {
  const used = points.filter((p) => p.requests > 0);
  if (used.length === 0) return null;
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer py-1 text-ink-2 hover:text-ink">Show both charts as a table</summary>
      <div className="mt-2">
        <DataTable columns={tableColumns} rows={used} rowKey={(p) => p.t} />
      </div>
    </details>
  );
}

export function Legend({ items }: { items: { label: string; className: string; mark?: string }[] }) {
  return (
    <ul className="flex gap-3 text-xs text-ink-2">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5">
          <span aria-hidden className={`inline-block size-2 rounded-[2px] ${item.className}`} />
          {item.mark && <span aria-hidden className="font-bold text-bad">{item.mark}</span>}
          {item.label}
        </li>
      ))}
    </ul>
  );
}
