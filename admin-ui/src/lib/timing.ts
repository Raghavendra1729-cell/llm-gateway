type Timed = { total_ms: number; gateway_ms: number };

export type TimeSplit = { gatewayMedian: number; providerMedian: number; share: number };

/** total_ms without the part the gateway added is the time spent waiting for providers. */
export const providerMs = (row: Timed) => Math.max(0, row.total_ms - row.gateway_ms);

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);

/** Always one of the values, never one in between. Null without values. */
export const percentile = (values: number[], share: number): number | null =>
  [...values].sort((a, b) => a - b)[Math.ceil(values.length * share) - 1] ?? null;

export const median = (values: number[]) => percentile(values, 0.5);

export function timeSplit(rows: Timed[]): TimeSplit | null {
  const gateway = rows.map((row) => Math.min(row.gateway_ms, row.total_ms));
  const provider = rows.map(providerMs);
  const gatewayMs = sum(gateway);
  const total = gatewayMs + sum(provider);
  if (total === 0) return null;
  return { gatewayMedian: median(gateway)!, providerMedian: median(provider)!, share: gatewayMs / total };
}
