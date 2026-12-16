import { useEffect, useRef, useState } from "react";
import { Button } from "../Button";

export const TOUR_KEY = "gw-tour-done";

export function tourDone(): boolean {
  try {
    return localStorage.getItem(TOUR_KEY) === "1";
  } catch {
    return false; // no storage: the tour shows once per page load
  }
}

export function markTourDone() {
  try {
    localStorage.setItem(TOUR_KEY, "1");
  } catch {
    // ignored on purpose
  }
}

const STEPS = [
  {
    target: "tour-intro",
    title: "What an LLM gateway is",
    text: "A gateway sits between apps and AI providers and handles keys, limits, failover and usage records. Everything here is example data; real traffic is admin-only.",
  },
  {
    target: "tour-demo",
    title: "Run example traffic",
    text: "Sends about 45 requests through the real gateway to a simulated provider. No AI tokens are used.",
  },
  {
    target: "tour-kpis",
    title: "The numbers",
    text: "Requests, success rate, latency, failovers, refusals and tokens for the last 24 hours.",
  },
  {
    target: "tour-health",
    title: "Traffic and failover",
    text: "Charts show load and speed. Providers show health, and when the gateway switched to another.",
  },
  {
    target: "tour-requests",
    title: "Requests and admin",
    text: "Each request appears live, with no prompts stored. Log in as admin to see real traffic.",
  },
];

export function Tour({ onClose }: { onClose: () => void }) {
  const [step, setStep] = useState(0);
  const card = useRef<HTMLDivElement>(null);
  const last = step === STEPS.length - 1;
  const current = STEPS[step]!;

  useEffect(() => {
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    card.current?.focus();
    return () => opener?.focus();
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    const target = document.getElementById(current.target);
    if (!target) return;
    target.setAttribute("data-tour-active", "");
    const calm = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    target.scrollIntoView?.({ behavior: calm ? "auto" : "smooth", block: "center" });
    return () => target.removeAttribute("data-tour-active");
  }, [current.target]);

  return (
    <div
      ref={card}
      role="dialog"
      aria-labelledby="tour-title"
      tabIndex={-1}
      className="fixed bottom-4 z-30 w-[calc(100%-2rem)] max-w-sm rounded-md border border-rule-strong bg-panel p-4 shadow-lg outline-none max-md:left-1/2 max-md:-translate-x-1/2 md:right-4"
    >
      <p className="text-xs text-ink-3">Step {step + 1} of {STEPS.length}</p>
      <h2 id="tour-title" className="mt-0.5 text-md font-semibold">{current.title}</h2>
      <p className="mt-1 text-sm text-ink-2">{current.text}</p>
      <div className="mt-3 flex items-center justify-between gap-2">
        <Button variant="quiet" onClick={onClose}>Skip</Button>
        <span className="flex gap-2">
          <Button variant="secondary" disabled={step === 0} onClick={() => setStep(step - 1)}>Back</Button>
          <Button onClick={() => (last ? onClose() : setStep(step + 1))}>{last ? "Finish" : "Next"}</Button>
        </span>
      </div>
    </div>
  );
}
