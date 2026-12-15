import { Button } from "./Button";
import { NavLink, Outlet } from "react-router-dom";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { LiveIndicator } from "./LiveIndicator";

const links = [
  { to: "/", label: "Overview", end: true },
  { to: "/keys", label: "Keys" },
  { to: "/requests", label: "Requests" },
  { to: "/providers", label: "Providers" },
];

export function Shell() {
  const { logout } = useAdminKeyState();
  return (
    <>
      <a
        href="#main"
        className="sr-only z-30 rounded-sm bg-panel px-3 py-2 focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-20 border-b border-rule bg-panel">
        <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 px-4 md:h-12 md:grid-cols-[auto_1fr_auto_auto] md:gap-x-6 md:px-6">
          <p className="py-2 text-lg font-semibold md:py-0">Gateway</p>
          <nav aria-label="Main" className="col-span-full row-start-2 pb-2 md:col-span-1 md:col-start-2 md:row-start-1 md:pb-0">
            <ul className="grid grid-cols-4 gap-1 md:flex">
              {links.map((link) => (
                <li key={link.to}>
                  <NavLink
                    to={link.to}
                    end={link.end}
                    className={({ isActive }) =>
                      `block rounded-sm px-2 py-1.5 text-center text-sm font-medium md:px-2.5 md:text-base ${isActive ? "bg-accent-soft text-ink" : "text-ink-2 hover:text-ink"}`
                    }
                  >
                    {link.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </nav>
          <LiveIndicator />
          <Button variant="quiet" onClick={logout}>
            Log out
          </Button>
        </div>
      </header>
      <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1240px] p-4 outline-none md:p-6">
        <Outlet />
      </main>
    </>
  );
}
