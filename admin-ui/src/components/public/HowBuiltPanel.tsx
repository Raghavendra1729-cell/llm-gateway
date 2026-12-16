import { Panel } from "./Panel";

const REPO = "https://github.com/Raghavendra1729-cell/llm-gateway";

const steps = [
  { title: "Push", text: "I push code to GitHub." },
  { title: "Test and scan", text: "Automatic tests and a security scan run." },
  { title: "Build", text: "A container image is built and scanned." },
  { title: "Deploy", text: "It goes live on a free Oracle Cloud server." },
  { title: "Roll back", text: "If the health check fails, it rolls back on its own." },
];

export function HowBuiltPanel() {
  return (
    <Panel title="How this is built and deployed" note="Built with FastAPI, Postgres, Redis, React, Caddy and Docker.">
      <ol className="grid gap-px bg-rule md:grid-cols-5">
        {steps.map((step, index) => (
          <li key={step.title} className="bg-panel px-4 py-3">
            <p className="flex items-center gap-2 font-medium">
              <span aria-hidden className="flex size-5 items-center justify-center rounded-full bg-accent-soft text-xs text-accent">{index + 1}</span>
              {step.title}
            </p>
            <p className="mt-1 text-sm text-ink-2">{step.text}</p>
          </li>
        ))}
      </ol>
      <p className="border-t border-rule px-4 py-3 text-sm">
        <a href={`${REPO}#readme`} target="_blank" rel="noreferrer" className="text-accent underline underline-offset-2 hover:text-accent-strong">
          Read the README on GitHub
        </a>
      </p>
    </Panel>
  );
}
