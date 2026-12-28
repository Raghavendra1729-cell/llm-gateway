import { useState, type ReactNode } from "react";
import type { Run, RunRequest } from "../../api/public";
import { formatMs, formatNumber } from "../../lib/format";
import { requestStatus } from "../../lib/requestStatus";
import { SLOT_S, axisSeconds, endedAt, slots, totals, type Slot } from "../../lib/run";
import { DataTable, type Column } from "../DataTable";

const HEIGHT = "h-40";
const TICKS = [0, 1 / 3, 2 / 3, 1];
// A failure has its own mark, so it is not shown by colour alone.
const FAILED_MARK = "×";
const ANSWERED = "rounded-full bg-chart";
const FAILED_OVER = "rounded-full border-2 border-chart bg-panel";

const percent = (fraction: number) => `${fraction * 100}%`;

/** The next 1, 2 or 5 with zeros. */
function niceMax(value: number): number {
  const power = 10 ** Math.floor(Math.log10(value));
  const lead = value / power;
  return (lead <= 1 ? 1 : lead <= 2 ? 2 : lead <= 5 ? 5 : 10) * power;
}

// x and y are fractions of the plot, from its lower left corner.
type Pointer = { x: number; y: number; width: number; height: number };
type Tip = { x: number; y?: number; title: string; text: string };

type FrameProps = {
  label: string;
  seconds: number;
  max: number;
  format: (value: number) => string;
  closest: (pointer: Pointer) => Tip | undefined;
  children: ReactNode;
};

/** The axes of a chart over one run, and a box that says what the pointer is closest to. */
function Frame({ label, seconds, max, format, closest, children }: FrameProps) {
  const [pointer, setPointer] = useState<Pointer | null>(null);
  const follow = (event: { clientX: number; clientY: number; currentTarget: HTMLElement }) => {
    const { left, bottom, width, height } = event.currentTarget.getBoundingClientRect();
    setPointer({ x: (event.clientX - left) / width, y: (bottom - event.clientY) / height, width, height });
  };
  const tip = pointer ? closest(pointer) : undefined;
  return (
    <div className="grid grid-cols-[auto_1fr] gap-x-2">
      <div aria-hidden className={`flex ${HEIGHT} flex-col justify-between text-right text-xs leading-none text-ink-3`}>
        <span>{format(max)}</span>
        <span>{format(max / 2)}</span>
        <span>0</span>
      </div>
      <div
        role="img"
        aria-label={label}
        className={`relative ${HEIGHT} touch-pan-y border-b border-rule-strong`}
        onPointerMove={follow}
        onPointerDown={follow}
        onPointerLeave={() => setPointer(null)}
      >
        <span className="absolute inset-x-0 top-0 border-t border-rule" />
        <span className="absolute inset-x-0 top-1/2 border-t border-rule" />
        {tip && <span className="absolute inset-y-0 w-px bg-ink-3" style={{ left: percent(tip.x) }} />}
        {children}
        {tip && (
          <>
            {tip.y !== undefined && (
              <span
                className="absolute size-4.5 -translate-x-1/2 translate-y-1/2 rounded-full border-2 border-ink"
                style={{ left: percent(tip.x), bottom: percent(tip.y) }}
              />
            )}
            <div
              className="pointer-events-none absolute top-1 z-10 whitespace-nowrap rounded-sm border border-rule-strong bg-panel px-2 py-1 text-xs shadow-sm"
              style={{ left: percent(tip.x), transform: `translateX(-${percent(tip.x)})` }}
            >
              <p className="font-medium">{tip.title}</p>
              <p className="text-ink-2">{tip.text}</p>
            </div>
          </>
        )}
      </div>
      <span />
      <div aria-hidden className="mt-1 flex justify-between text-xs text-ink-3">
        {TICKS.map((tick) => (
          <span key={tick}>{Math.round(tick * seconds)} s</span>
        ))}
      </div>
    </div>
  );
}

const outcomes = ({ answered, refused, failed }: Pick<Slot, "answered" | "refused" | "failed">) =>
  [
    `${formatNumber(answered)} answered`,
    refused > 0 && `${formatNumber(refused)} refused`,
    failed > 0 && `${formatNumber(failed)} failed`,
  ].filter(Boolean).join(", ");

const span = ({ from }: Slot) => `${from} to ${from + SLOT_S} s`;

export function TrafficChart({ run }: { run: Run }) {
  const all = slots(run);
  const highest = Math.max(...all.map((slot) => slot.answered + slot.refused + slot.failed));
  // An even number, so the middle of the axis is a whole one too.
  const max = Math.max(4, Math.ceil(highest / 2) * 2);
  const part = (count: number, className: string, mark?: ReactNode) =>
    count > 0 && (
      <span className={`relative first:rounded-t-xs ${className}`} style={{ height: percent(count / max) }}>
        {mark}
      </span>
    );
  return (
    <Frame
      label={`Requests in every ${SLOT_S} seconds of the run: ${outcomes(totals(run))} in all`}
      seconds={axisSeconds(run)}
      max={max}
      format={formatNumber}
      closest={({ x }) => {
        const index = Math.min(all.length - 1, Math.max(0, Math.floor(x * all.length)));
        return { x: (index + 0.5) / all.length, title: span(all[index]!), text: outcomes(all[index]!) };
      }}
    >
      <div className="absolute inset-0 flex gap-1 px-0.5">
        {all.map((slot) => (
          <div key={slot.from} className="flex flex-1 flex-col justify-end gap-0.5">
            {part(slot.failed, "bg-bad", <span className="absolute inset-x-0 bottom-full text-center text-sm leading-none font-bold text-bad">{FAILED_MARK}</span>)}
            {part(slot.refused, "bg-chart-context")}
            {part(slot.answered, "bg-chart")}
          </div>
        ))}
      </div>
    </Frame>
  );
}

function fate({ status, provider, failovers }: RunRequest): string {
  if (status !== "ok") return requestStatus(status).label;
  return failovers > 0 ? `${provider} answered after a failover` : `${provider} answered`;
}

export function LatencyChart({ run }: { run: Run }) {
  const seconds = axisSeconds(run);
  const max = niceMax(Math.max(1000, ...run.requests.map((r) => r.total_ms)));
  const dots = run.requests.map((request) => ({ request, x: endedAt(run, request) / seconds, y: request.total_ms / max }));
  return (
    <Frame
      label="The time of every request of the run, by the second in which it ended"
      seconds={seconds}
      max={max}
      format={formatMs}
      closest={({ x, y, width, height }) => {
        const distance = (dot: { x: number; y: number }) => Math.hypot((dot.x - x) * width, (dot.y - y) * height);
        const [dot] = [...dots].sort((a, b) => distance(a) - distance(b));
        return dot && { x: dot.x, y: dot.y, title: `${dot.request.app}, ${formatMs(dot.request.total_ms)}`, text: fate(dot.request) };
      }}
    >
      {dots.map(({ request, x, y }) => (
        <span
          key={request.n}
          className="absolute flex size-2.5 -translate-x-1/2 translate-y-1/2 items-center justify-center rounded-full ring-2 ring-panel"
          style={{ left: percent(x), bottom: percent(y) }}
        >
          {request.status === "ok" ? (
            <span className={`size-full ${request.failovers > 0 ? FAILED_OVER : ANSWERED}`} />
          ) : (
            <span className="text-md leading-none font-bold text-bad">{FAILED_MARK}</span>
          )}
        </span>
      ))}
    </Frame>
  );
}

const tableColumns: Column<Slot>[] = [
  { header: "Seconds", cell: (slot) => span(slot) },
  { header: "Answered", align: "right", cell: (slot) => formatNumber(slot.answered) },
  { header: "Refused", align: "right", cell: (slot) => formatNumber(slot.refused) },
  { header: "Failed", align: "right", cell: (slot) => formatNumber(slot.failed) },
  { header: "Median time", align: "right", cell: (slot) => formatMs(slot.median) },
];

/** The same numbers for a keyboard or a screen reader. Steps without requests are left out. */
export function ChartTable({ run }: { run: Run }) {
  return (
    <details className="text-sm">
      <summary className="w-fit cursor-pointer py-1 text-ink-2 hover:text-ink">Show both charts as a table</summary>
      <div className="mt-2">
        <DataTable
          columns={tableColumns}
          rows={slots(run).filter((slot) => slot.answered + slot.refused + slot.failed > 0)}
          rowKey={(slot) => slot.from}
        />
      </div>
    </details>
  );
}

type LegendItem = { label: string; className?: string; mark?: string };

export const TRAFFIC_LEGEND: LegendItem[] = [
  { label: "Answered", className: "rounded-[2px] bg-chart" },
  { label: "Refused", className: "rounded-[2px] bg-chart-context" },
  { label: "Failed", className: "rounded-[2px] bg-bad", mark: FAILED_MARK },
];

export const LATENCY_LEGEND: LegendItem[] = [
  { label: "Answered", className: ANSWERED },
  { label: "After a failover", className: FAILED_OVER },
  { label: "Failed", mark: FAILED_MARK },
];

export function Legend({ items }: { items: LegendItem[] }) {
  return (
    <ul className="flex flex-wrap gap-x-3 text-xs text-ink-2">
      {items.map(({ label, className, mark }) => (
        <li key={label} className="flex items-center gap-1.5">
          {className && <span aria-hidden className={`inline-block size-2 ${className}`} />}
          {mark && <span aria-hidden className="font-bold text-bad">{mark}</span>}
          {label}
        </li>
      ))}
    </ul>
  );
}
