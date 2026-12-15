import { useState, type FormEvent } from "react";
import { listKeys } from "../api/admin";
import { ApiError, NetworkError } from "../api/client";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { Button } from "../components/Button";

export function LoginPage() {
  const { login, notice } = useAdminKeyState();
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await listKeys(key);
      login(key);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setError("That admin key was refused.");
      else if (e instanceof NetworkError || !(e instanceof ApiError)) setError("Cannot reach the gateway API");
      else setError(e.message);
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full items-center justify-center px-4">
      <form onSubmit={submit} className="w-80 space-y-3 rounded-md border border-rule bg-panel p-6">
        <h1 className="text-lg font-semibold">Gateway</h1>
        <label className="block">
          <span className="mb-1 block text-ink-2">Admin key</span>
          <input
            type="password"
            autoComplete="off"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            className="input w-full"
          />
        </label>
        <p className="text-xs text-ink-3">Kept in memory only. Reloading the page logs you out.</p>
        {(error ?? notice) && (
          <p role="alert" className="text-bad">
            {error ?? notice}
          </p>
        )}
        <Button type="submit" className="w-full" disabled={busy || key === ""}>
          Log in
        </Button>
      </form>
    </div>
  );
}
