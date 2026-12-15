import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

type AdminKeyValue = {
  adminKey: string | null;
  login: (key: string) => void;
  logout: () => void;
  expire: () => void;
  notice: string | null;
};

const AdminKeyContext = createContext<AdminKeyValue | null>(null);

export function AdminKeyProvider({ children, initialKey = null }: { children: ReactNode; initialKey?: string | null }) {
  const [adminKey, setAdminKey] = useState<string | null>(initialKey);
  const [notice, setNotice] = useState<string | null>(null);
  const login = useCallback((key: string) => {
    setNotice(null);
    setAdminKey(key);
  }, []);
  const logout = useCallback(() => {
    setNotice(null);
    setAdminKey(null);
  }, []);
  const expire = useCallback(() => {
    setNotice("The gateway refused the admin key. Log in again.");
    setAdminKey(null);
  }, []);
  const value = useMemo(() => ({ adminKey, login, logout, expire, notice }), [adminKey, login, logout, expire, notice]);
  return <AdminKeyContext value={value}>{children}</AdminKeyContext>;
}

export function useAdminKeyState(): AdminKeyValue {
  const value = useContext(AdminKeyContext);
  if (!value) throw new Error("AdminKeyProvider is missing");
  return value;
}

export function useAdminKey(): string {
  const { adminKey } = useAdminKeyState();
  if (adminKey === null) throw new Error("Not logged in");
  return adminKey;
}
