import measured from "../../data/measured.json";
import { formatNumber } from "../../lib/format";
import { DEPLOY_TEST_URL, FAILURE_TEST_URL, HANG_TEST_URL, LOAD_TEST_URL } from "../../lib/links";
import { Legend } from "./Charts";
import { Panel } from "./Panel";
import { Section } from "./Section";

const { load, overload, killed, hang, rollback_s } = measured;
const fastest = load.at(-1)!;

const WITHOUT = "bg-chart-context";
const WITH = "bg-chart";

const share = ({ answered, sent }: { answered: number; sent: number }) => `${formatNumber(answered)} of ${formatNumber(sent)}`;
const wholeMs = (value: number) => `${formatNumber(Math.round(value))} ms`;

function Figure({ value, meaning, href }: { value: string; meaning: string; href: string }) {
  return (
    <li className="bg-panel px-4 py-3 md:py-4">
      <p className="text-fig font-bold">{value}</p>
      <a href={href} className="text-ink-2 underline decoration-rule-strong underline-offset-4 hover:text-accent hover:decoration-current">
        {meaning}
      </a>
    </li>
  );
}

function Bar({ name, value, max, text, className }: { name?: string; value: number; max: number; text: string; className: string }) {
  return (
    <div className="flex items-center gap-2">
      {name && <span className="sr-only">{name}: </span>}
      {/* Leaves room for the number at its end. */}
      <span aria-hidden className={`h-4 min-w-1 rounded-r-xs ${className}`} style={{ width: `calc((100% - 5rem) * ${value / max})` }} />
      <span className="text-sm font-medium">{text}</span>
    </div>
  );
}

function LoadBars() {
  const max = Math.max(...load.map((step) => step.gateway_p50_ms));
  return (
    <ul className="space-y-3">
      {load.map((step) => (
        <li key={step.rate} className="space-y-0.5">
          <p className="text-sm text-ink-2">{step.rate} requests a second</p>
          <Bar name="straight to the provider" value={step.direct_p50_ms} max={max} text={`${step.direct_p50_ms.toFixed(1)} ms`} className={WITHOUT} />
          <Bar name="through the gateway" value={step.gateway_p50_ms} max={max} text={`${step.gateway_p50_ms.toFixed(1)} ms`} className={WITH} />
        </li>
      ))}
    </ul>
  );
}

function HangBars() {
  return (
    <ul className="space-y-3">
      <li className="space-y-0.5">
        <p className="text-sm text-ink-2">Before: one connection pool for all providers</p>
        <Bar value={hang.before_p50_ms} max={hang.before_p50_ms} text={wholeMs(hang.before_p50_ms)} className={WITHOUT} />
      </li>
      <li className="space-y-0.5">
        <p className="text-sm text-ink-2">After: a pool for each provider</p>
        <Bar value={hang.after_p50_ms} max={hang.before_p50_ms} text={wholeMs(hang.after_p50_ms)} className={WITH} />
      </li>
    </ul>
  );
}

export function Measured() {
  return (
    <Section
      title="What I measured"
      note="Load and failure tests on my laptop (Apple M2), 15 and 26 December 2026, with simulated providers. The release test was on the live server."
    >
      <ul aria-label="Figures" className="grid gap-px overflow-hidden rounded-md border border-rule bg-rule sm:grid-cols-2 lg:grid-cols-4">
        <Figure value={share(fastest)} meaning={`requests answered at ${fastest.rate} a second`} href={LOAD_TEST_URL} />
        <Figure
          value={`+${(fastest.gateway_p50_ms - fastest.direct_p50_ms).toFixed(1)} ms`}
          meaning="added by the gateway at the median"
          href={LOAD_TEST_URL}
        />
        <Figure value={share(killed)} meaning="requests answered while a provider was killed" href={FAILURE_TEST_URL} />
        <Figure value={`${rollback_s} s`} meaning="until the server rolled back a broken release" href={DEPLOY_TEST_URL} />
      </ul>
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel
          title="With and without the gateway"
          note="Median time. The provider takes 20 ms."
          actions={
            <Legend
              items={[
                { label: "Straight to the provider", className: `rounded-[2px] ${WITHOUT}` },
                { label: "Through the gateway", className: `rounded-[2px] ${WITH}` },
              ]}
            />
          }
        >
          <div className="p-4"><LoadBars /></div>
        </Panel>
        <Panel title="When a provider stops answering" note={`Median time at ${hang.rate} requests a second`}>
          <div className="space-y-4 p-4">
            <HangBars />
            <p className="text-pretty text-ink-2">
              Requests that wait for a silent provider keep their connections. In one shared pool they took all of them, and
              requests to the healthy provider had to wait too.{" "}
              <a href={HANG_TEST_URL} className="text-accent underline underline-offset-4 hover:text-accent-strong">How I tested it</a>
            </p>
          </div>
        </Panel>
      </div>
      <p className="text-pretty text-ink-2">
        At {overload.rate} a second one process was full. It answered {share(overload)} requests and refused the others with a 503.
      </p>
    </Section>
  );
}
