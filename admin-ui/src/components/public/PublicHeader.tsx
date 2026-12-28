import { API_DOCS_URL, DIABLO_URL, LIVE_METRICS_URL, REPO_URL } from "../../lib/links";

// A phone shows the last two, the footer has the others.
const links = [
  { label: "Diablo", href: DIABLO_URL, className: "hidden sm:inline" },
  { label: "API docs", href: API_DOCS_URL, className: "hidden sm:inline" },
  { label: "Live metrics", href: LIVE_METRICS_URL, className: "" },
  { label: "GitHub", href: REPO_URL, className: "" },
];

export function PublicHeader() {
  return (
    <header className="border-b border-rule bg-panel">
      <div className="mx-auto flex w-full max-w-[1240px] items-center justify-between gap-4 px-4 py-3 md:px-6">
        <p className="text-md font-semibold">LLM Gateway</p>
        <nav aria-label="Links" className="flex items-center gap-4 md:gap-5">
          {links.map(({ label, href, className }) => (
            <a key={label} href={href} className={`py-1 text-sm font-medium text-ink-2 underline-offset-4 hover:text-ink hover:underline ${className}`}>
              {label}
            </a>
          ))}
        </nav>
      </div>
    </header>
  );
}
