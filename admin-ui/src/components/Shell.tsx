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
      <header className="sticky top-0 z-20 flex h-12 items-center gap-3 border-b border-rule bg-panel px-4 md:gap-6 md:px-6">
        <p className="shrink-0 text-lg font-semibold">Gateway</p>
        <nav aria-label="Main" className="-mx-1 min-w-0 flex-1 overflow-x-auto px-1 py-1">
          <ul className="flex gap-1">
            {links.map((link) => (
              <li key={link.to} className="shrink-0">
                <NavLink
                  to={link.to}
                  end={link.end}
                  className={({ isActive }) =>
                    `block rounded-[4px] px-2.5 py-1.5 text-base font-medium ${isActive ? "bg-accent-soft text-ink" : "text-ink-2 hover:text-ink"}`
                  }
                >
                  {link.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </nav>
        <LiveIndicator />
        <Button variant="quiet" onClick={logout} className="shrink-0">
          Log out
        </Button>
      </header>
      <main className="mx-auto w-full max-w-[1240px] p-4 md:p-6">
        <Outlet />
      </main>
    </>
  );
}
