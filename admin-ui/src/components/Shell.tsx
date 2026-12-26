import { Button } from "./Button";
import { Link, NavLink, Outlet } from "react-router-dom";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { LiveIndicator } from "./LiveIndicator";
import { SkipLink } from "./SkipLink";

const links = [
  { to: "/admin", label: "Overview", end: true },
  { to: "/admin/keys", label: "Keys" },
  { to: "/admin/requests", label: "Requests" },
  { to: "/admin/refusals", label: "Refusals" },
  { to: "/admin/providers", label: "Providers" },
];

export function Shell() {
  const { logout } = useAdminKeyState();
  return (
    <>
      <SkipLink />
      <header className="sticky top-0 z-20 border-b border-rule bg-panel">
        <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 px-4 md:h-12 md:grid-cols-[auto_1fr_auto_auto] md:gap-x-6 md:px-6">
          <p className="flex items-baseline gap-2 whitespace-nowrap py-2 text-lg font-semibold md:py-0">
            LLM Gateway <span className="text-sm font-medium text-ink-3 max-md:sr-only">admin</span>
          </p>
          <nav aria-label="Main" className="col-span-full row-start-2 pb-2 md:col-span-1 md:col-start-2 md:row-start-1 md:pb-0">
            <ul className="flex justify-between gap-1 md:justify-start">
              {links.map((link) => (
                <li key={link.to}>
                  <NavLink
                    to={link.to}
                    end={link.end}
                    className={({ isActive }) =>
                      `block rounded-sm px-1.5 py-2 text-center text-sm font-medium md:px-2.5 md:py-1.5 md:text-base ${isActive ? "bg-accent-soft text-ink" : "text-ink-2 hover:text-ink"}`
                    }
                  >
                    {link.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
          <LiveIndicator shortOnPhone />
          <span className="flex items-center">
            <Link to="/" className="whitespace-nowrap rounded-sm px-2 text-sm font-medium text-ink-2 hover:text-ink hover:underline">
              Public page
            </Link>
            <Button variant="quiet" onClick={logout}>
              Log out
            </Button>
          </span>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] p-4 outline-none md:p-6">
        <Outlet />
      </main>
    </>
  );
}
