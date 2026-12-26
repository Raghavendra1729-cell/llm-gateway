import { formatNumber } from "./format";

// The limit columns are Postgres integers.
const MAX_LIMIT = 2_147_483_647;

export function parseLimit(text: string): number | null {
  const value = Number(text);
  return text.trim() !== "" && Number.isInteger(value) && value >= 1 && value <= MAX_LIMIT ? value : null;
}

export const LIMIT_HINT = `Limits must be whole numbers of at least 1 and at most ${formatNumber(MAX_LIMIT)}.`;
