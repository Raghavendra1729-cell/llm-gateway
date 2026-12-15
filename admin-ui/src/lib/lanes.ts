import type { MinuteCount, RefusedMinute } from "../api/types";

const MINUTE = 60_000;
export const SLOTS = 60;
const MAX_AHEAD = 5 * MINUTE;

export type LaneKind = "provider" | "none" | "refused";
export type Lane = { name: string; kind: LaneKind; counts: number[]; total: number; lastAt: number | null };

const sum = (counts: number[]) => counts.reduce((total, count) => total + count, 0);

export function buildLanes(
  perMinute: MinuteCount[],
  refusedPerMinute: RefusedMinute[],
  providerNames: string[],
  now: number,
): { lanes: Lane[]; max: number } {
  const floorMinute = (iso: string) => Math.floor(new Date(iso).getTime() / MINUTE) * MINUTE;
  const current = Math.floor(now / MINUTE) * MINUTE;
  const newest = Math.max(
    ...[...perMinute, ...refusedPerMinute].map((entry) => floorMinute(entry.minute)).filter((at) => at <= current + MAX_AHEAD),
  );
  const end = Math.max(current, newest);
  const start = end - (SLOTS - 1) * MINUTE;
  const slotOf = (minute: string) => (floorMinute(minute) - start) / MINUTE;

  const counts = new Map<string, number[]>(providerNames.map((name) => [name, new Array<number>(SLOTS).fill(0)]));
  const unserved = new Array<number>(SLOTS).fill(0);
  const refused = new Array<number>(SLOTS).fill(0);

  for (const { minute, provider, requests } of perMinute) {
    const slot = slotOf(minute);
    if (slot < 0 || slot >= SLOTS) continue;
    const target = provider === null ? unserved : counts.get(provider);
    if (target) target[slot]! += requests;
  }
  for (const { minute, count } of refusedPerMinute) {
    const slot = slotOf(minute);
    if (slot >= 0 && slot < SLOTS) refused[slot]! += count;
  }

  const lane = (name: string, kind: LaneKind, laneCounts: number[]): Lane => {
    const newest = laneCounts.findLastIndex((count) => count > 0);
    return { name, kind, counts: laneCounts, total: sum(laneCounts), lastAt: newest === -1 ? null : start + newest * MINUTE };
  };

  const lanes = providerNames.map((name) => lane(name, "provider", counts.get(name)!));
  if (sum(unserved) > 0) lanes.push(lane("No provider", "none", unserved));
  if (sum(refused) > 0) lanes.push(lane("Refused", "refused", refused));
  return { lanes, max: Math.max(0, ...lanes.flatMap((entry) => entry.counts)) };
}
