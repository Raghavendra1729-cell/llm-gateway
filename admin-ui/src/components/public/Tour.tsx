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
    text: "It sits between apps and AI providers and handles keys, limits, failover and usage records. Everything here is example data from a simulated provider. Real traffic is only visible to the admin.",
  },
  {
    target: "tour-demo",
    title: "Run example traffic",
    text: "This button sends about 45 requests through the real gateway to a simulated provider. It costs no AI tokens, and the example rows delete themselves after 30 minutes.",
  },
  {
    target: "tour-kpis",
    title: "The numbers",
    text: "Requests, success rate, latency, failovers and refusals for the last 24 hours. The Tokens panel below shows how much text the AI read and wrote.",
  },
  {
    target: "tour-health",
    title: "Traffic, latency and failover",
    text: "The charts show load and speed over time. The provider panel shows which AI providers are healthy, and the event list shows when the gateway switched to another one.",
  },
  {
    target: "tour-requests",
    title: "Requests and admin",
    text: "Every request is listed with a short key hash, never a prompt. The Log in as admin button at the top opens the real dashboard, which only the admin can see.",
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
