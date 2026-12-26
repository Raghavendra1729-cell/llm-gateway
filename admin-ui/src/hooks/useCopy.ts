import { useState } from "react";

export type CopyState = "idle" | "copied" | "failed";

export const copyLabel: Record<CopyState, string> = { idle: "Copy", copied: "Copied", failed: "Copy failed" };

export function useCopy() {
  const [state, setState] = useState<CopyState>("idle");
  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
  }
  return { state, copy: (text: string) => void copy(text) };
}
