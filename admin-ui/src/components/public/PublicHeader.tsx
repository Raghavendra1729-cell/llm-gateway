import { Link } from "react-router-dom";
import { useAdminKeyState } from "../../auth/AdminKeyContext";
import { headerLinks } from "../../lib/links";

const linkClass = "py-1 text-sm font-medium text-ink-2 underline-offset-4 hover:text-ink hover:underline";

export function PublicHeader() {
  const { adminKey } = useAdminKeyState();
  return (
    <header className="border-b border-rule bg-panel">
      <div className="mx-auto flex w-full max-w-[1240px] flex-wrap items-center justify-between gap-x-6 gap-y-1 px-4 py-3 md:px-6">
        <p className="text-md font-semibold">LLM Gateway</p>
        <nav aria-label="Links" className="flex flex-wrap items-center gap-x-4 md:gap-x-5">
          {headerLinks.map((link) => (
            <a key={link.label} href={link.href} className={linkClass}>{link.label}</a>
          ))}
          <Link to="/admin" className={linkClass}>{adminKey === null ? "Admin login" : "Admin"}</Link>
        </nav>
      </div>
    </header>
  );
}
