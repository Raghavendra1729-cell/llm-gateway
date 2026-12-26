type Timed = { total_ms: number; gateway_ms: number };

export type TimeShare = { count: number; totalMs: number; gatewayMs: number; providerMs: number; share: number };

/** total_ms without the part the gateway added is the time spent waiting for providers. */
export const providerMs = (row: Timed) => Math.max(0, row.total_ms - row.gateway_ms);

export function timeShare(rows: Timed[]): TimeShare | null {
  const totalMs = rows.reduce((sum, row) => sum + row.total_ms, 0);
  if (totalMs === 0) return null;
  const waitedMs = rows.reduce((sum, row) => sum + providerMs(row), 0);
  const gatewayMs = totalMs - waitedMs;
  return { count: rows.length, totalMs, gatewayMs, providerMs: waitedMs, share: gatewayMs / totalMs };
}
