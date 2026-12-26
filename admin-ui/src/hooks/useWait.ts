import { useCallback, useState } from "react";
import { useNow } from "./useNow";

export type Wait = { until: number; seconds: number };

/** Counts down to the moment a limited visitor may try again. */
export function useWait() {
  const [wait, setWait] = useState<Wait | null>(null);
  const now = useNow();
  const left = wait === null ? 0 : Math.min(wait.seconds, Math.max(0, Math.ceil((wait.until - now) / 1000)));
  const start = useCallback((seconds: number) => setWait({ until: Date.now() + seconds * 1000, seconds }), []);
  const clear = useCallback(() => setWait(null), []);
  return { wait, left, start, clear };
}
