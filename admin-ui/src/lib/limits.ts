export function parseLimit(text: string): number | null {
  const value = Number(text);
  return text.trim() !== "" && Number.isInteger(value) && value >= 1 ? value : null;
}

export const LIMIT_HINT = "Limits must be whole numbers of at least 1";
