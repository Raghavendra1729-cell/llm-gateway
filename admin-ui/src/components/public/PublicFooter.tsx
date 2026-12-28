import { Link } from "react-router-dom";
import { useAdminKeyState } from "../../auth/AdminKeyContext";
import { readMoreLinks } from "../../lib/links";

export function PublicFooter() {
  const { adminKey } = useAdminKeyState();
  return (
    <footer className="border-t border-rule bg-panel">
      <div className="mx-auto w-full max-w-[1240px] space-y-8 px-4 py-8 md:px-6">
        <nav aria-label="Read more">
          <ul className="grid gap-x-8 gap-y-5 sm:grid-cols-2 lg:grid-cols-4">
            {readMoreLinks.map((link) => (
              <li key={link.label}>
                <a href={link.href} className="font-medium text-accent underline underline-offset-4 hover:text-accent-strong">{link.label}</a>
                <p className="mt-1 text-sm text-ink-2">{link.about}</p>
              </li>
            ))}
          </ul>
        </nav>
        <Link to="/admin" className="inline-block py-1 text-sm text-ink-2 underline underline-offset-4 hover:text-ink">
          {adminKey === null ? "Admin login" : "Admin"}
        </Link>
      </div>
    </footer>
  );
}
