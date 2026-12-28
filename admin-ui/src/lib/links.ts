export const REPO_URL = "https://github.com/Raghavendra1729-cell/llm-gateway";
export const DIABLO_URL = "https://diablo-raghav.duckdns.org";
export const SASTA_URL = "https://raghavendra1729-cell.github.io/sasta-ollama/";
export const LIVE_METRICS_URL = "https://gateway-raghav.duckdns.org/grafana";

const doc = (name: string, heading?: string) => `${REPO_URL}/blob/main/docs/${name}.md${heading ? `#${heading}` : ""}`;

export const API_DOCS_URL = doc("API");
export const LOAD_TEST_URL = doc("load-test", "load-15-december-2026");
export const FAILURE_TEST_URL = doc("load-test", "failure-runs-15-december-2026");
export const HANG_TEST_URL = doc("load-test", "faster-server-libraries-and-a-pool-per-provider-26-december-2026");
export const DEPLOY_TEST_URL = doc("DEPLOYMENT", "what-i-ran");

export const readMoreLinks = [
  { label: "Architecture", href: doc("ARCHITECTURE"), about: "the path of a request, step by step" },
  { label: "Decisions", href: doc("DECISIONS"), about: "what I chose and what I gave up" },
  { label: "Load tests", href: doc("load-test"), about: "every run with its result file" },
  { label: "Incidents", href: doc("incidents"), about: "bugs I found and how I fixed them" },
  { label: "API", href: API_DOCS_URL, about: "every endpoint, limit and error" },
  { label: "Diablo", href: DIABLO_URL, about: "my chat agent, which runs on this gateway" },
  { label: "Sasta Ollama", href: SASTA_URL, about: "a recording of my model server, which runs on my Mac" },
];
