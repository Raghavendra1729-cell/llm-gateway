import { SkipLink } from "../components/SkipLink";
import { ExampleTraffic } from "../components/public/ExampleTraffic";
import { LimitsPanel } from "../components/public/LimitsPanel";
import { Measured } from "../components/public/Measured";
import { PublicFooter } from "../components/public/PublicFooter";
import { PublicHeader } from "../components/public/PublicHeader";
import { TryPanel } from "../components/public/TryPanel";
import { usePublicPage } from "../hooks/usePublicPage";
import { DIABLO_URL } from "../lib/links";

function Intro() {
  return (
    <div className="space-y-4 pt-4 md:pt-8">
      <h1 className="max-w-[18ch] text-display font-extrabold text-balance">Every AI call my apps make goes through here.</h1>
      <p className="max-w-[62ch] text-lead text-ink-2">
        One OpenAI-style API in front of the AI providers. It checks the key, applies limits, moves to the next provider when one fails,
        and records what each request used. My chat agent{" "}
        <a href={DIABLO_URL} className="text-accent underline underline-offset-4 hover:text-accent-strong">Diablo</a> runs on it.
      </p>
    </div>
  );
}

export function PublicDashboard() {
  const { data: page, isError } = usePublicPage();
  return (
    <>
      <SkipLink />
      <PublicHeader />
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] space-y-12 px-4 py-6 outline-none md:space-y-16 md:px-6 md:pb-16">
        <Intro />
        <Measured />
        <TryPanel />
        <ExampleTraffic page={page} failing={isError} />
        <LimitsPanel page={page} />
      </main>
      <PublicFooter />
    </>
  );
}
