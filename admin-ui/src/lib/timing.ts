type Timed = { total_ms: number; gateway_ms: number };

export type TimeSplit = { count: number; gatewayMedian: number; providerMedian: number; share: number };

/** total_ms without the part the gateway added is the time spent waiting for providers. */
export const providerMs = (row: Timed) => Math.max(0, row.total_ms - row.gateway_ms);

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0);

// The lower middle value, like percentile_disc in the backend's queries.
const median = (values: number[]) => [...values].sort((a, b) => a - b)[Math.ceil(values.length / 2) - 1] ?? 0;

export function timeSplit(rows: Timed[]): TimeSplit | null {
  const gateway = rows.map((row) => Math.min(row.gateway_ms, row.total_ms));
  const provider = rows.map(providerMs);
  const gatewayMs = sum(gateway);
  const total = gatewayMs + sum(provider);
  if (total === 0) return null;
  return { count: rows.length, gatewayMedian: median(gateway), providerMedian: median(provider), share: gatewayMs / total };
}
