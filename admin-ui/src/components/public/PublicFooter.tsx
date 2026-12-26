import { readMoreLinks } from "../../lib/links";

export function PublicFooter() {
  return (
    <footer className="border-t border-rule bg-panel">
      <nav aria-label="Read more" className="mx-auto w-full max-w-[1240px] px-4 py-8 md:px-6">
        <ul className="grid gap-x-8 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
          {readMoreLinks.map((link) => (
            <li key={link.label}>
              <a href={link.href} className="font-medium text-accent underline underline-offset-4 hover:text-accent-strong">{link.label}</a>
              <p className="mt-1 text-sm text-ink-2">{link.about}</p>
            </li>
          ))}
        </ul>
      </nav>
    </footer>
  );
}
