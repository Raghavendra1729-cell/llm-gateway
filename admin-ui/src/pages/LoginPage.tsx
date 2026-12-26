import { useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { checkSession } from "../api/admin";
import { ApiError } from "../api/client";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { Button } from "../components/Button";
import { WaitMessage } from "../components/WaitMessage";
import { useWait } from "../hooks/useWait";

const TOO_MANY = "Too many wrong keys from this address.";
const DEFAULT_WAIT_S = 60;

function problemFor(error: unknown): string {
  if (!(error instanceof ApiError)) return "Can't reach the gateway. Check that it is running.";
  if (error.status === 401) return "That admin key was refused.";
  if (error.status === 429) return TOO_MANY;
  if (error.code === "admin_disabled") return "The admin API is off. Set ADMIN_KEY to at least 32 characters and restart the gateway.";
  return error.message;
}

export function LoginPage() {
  const { login, notice } = useAdminKeyState();
  const [key, setKey] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const { wait, left, start, clear } = useWait();
  const field = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem(null);
    clear();
    try {
      await checkSession(key);
      login(key);
    } catch (error) {
      setProblem(problemFor(error));
      if (error instanceof ApiError && error.status === 429) start(error.retryAfter ?? DEFAULT_WAIT_S);
      field.current?.focus();
      setBusy(false);
    }
  }

  const message = problem && wait ? <WaitMessage reason={problem} wait={wait} left={left} /> : (problem ?? notice);

  return (
    <main className="flex min-h-full items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-80 space-y-4 rounded-md border border-rule bg-panel p-6">
        <h1 className="text-lg font-semibold">LLM Gateway admin</h1>
        <label className="block">
          <span className="mb-1 block text-ink-2">Admin key</span>
          <input
            ref={field}
            type="password"
            name="admin-key"
            autoComplete="current-password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            className="input w-full"
          />
        </label>
        <p className="text-xs text-ink-3">Kept in memory only. Reloading the page logs you out.</p>
        {message && (
          <p role="alert" className="text-bad">
            {message}
          </p>
        )}
        <Button type="submit" className="w-full" disabled={busy || key === "" || left > 0}>
          {busy ? "Checking the key" : "Log in"}
        </Button>
        <p className="text-center text-sm">
          <Link to="/" className="text-ink-2 hover:text-ink hover:underline">Back to the public page</Link>
        </p>
      </form>
    </main>
  );
}
