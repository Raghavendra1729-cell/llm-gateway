export const REPO_URL = "https://github.com/Raghavendra1729-cell/llm-gateway";
export const DIABLO_URL = "https://diablo-raghav.duckdns.org";

// The public Grafana overview. Empty hides the link. Once Caddy serves it, set this to
// https://gateway-raghav.duckdns.org/grafana and push.
export const LIVE_METRICS_URL = "";

const doc = (name: string) => `${REPO_URL}/blob/main/docs/${name}.md`;

export const LOAD_TESTS_URL = doc("load-test");

export type PageLink = { label: string; href: string };

export const headerLinks: PageLink[] = [
  { label: "Diablo", href: DIABLO_URL },
  { label: "API docs", href: doc("API") },
  { label: "Code on GitHub", href: REPO_URL },
  { label: "Live metrics", href: LIVE_METRICS_URL },
].filter((link) => link.href !== "");

export const readMoreLinks: (PageLink & { about: string })[] = [
  { label: "Architecture", href: doc("ARCHITECTURE"), about: "the path of a request, step by step" },
  { label: "Decisions", href: doc("DECISIONS"), about: "what I chose and what I gave up" },
  { label: "Load tests", href: LOAD_TESTS_URL, about: "every run, also the ones I cannot explain" },
  { label: "Incidents", href: doc("incidents"), about: "bugs I found and how I fixed them" },
];
