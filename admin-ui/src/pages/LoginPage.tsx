import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { checkSession } from "../api/admin";
import { ApiError } from "../api/client";
import { useAdminKeyState } from "../auth/AdminKeyContext";
import { Button } from "../components/Button";
import { useNow } from "../hooks/useNow";

type Problem = { text: string } | { until: number };

function problemFor(error: unknown): Problem {
  if (!(error instanceof ApiError)) return { text: "Cannot reach the gateway API" };
  if (error.status === 401) return { text: "That admin key was refused." };
  if (error.status === 429) return { until: Date.now() + (error.retryAfter ?? 60) * 1000 };
  if (error.code === "admin_disabled") {
    return { text: "The admin API is off. Set ADMIN_KEY to at least 32 characters and restart the gateway." };
  }
  return { text: error.message };
}

function WaitMessage({ until }: { until: number }) {
  const now = useNow();
  const seconds = Math.max(0, Math.ceil((until - now) / 1000));
  return seconds > 0 ? <>Too many wrong keys from this address. Try again in {seconds} s.</> : <>You can try again now.</>;
}

export function LoginPage() {
  const { login, notice } = useAdminKeyState();
  const [key, setKey] = useState("");
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      await checkSession(key);
      login(key);
    } catch (error) {
      setProblem(problemFor(error));
      setBusy(false);
    }
  }

  const message = problem ? ("until" in problem ? <WaitMessage until={problem.until} /> : problem.text) : notice;

  return (
    <main className="flex min-h-full items-center justify-center px-4">
      <form onSubmit={submit} className="w-full max-w-80 space-y-4 rounded-md border border-rule bg-panel p-6">
        <h1 className="text-lg font-semibold">Gateway</h1>
        <label className="block">
          <span className="mb-1 block text-ink-2">Admin key</span>
          <input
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
        <Button type="submit" className="w-full" disabled={busy || key === ""}>
          Log in
        </Button>
        <p className="text-center text-sm">
          <Link to="/" className="text-ink-2 hover:text-ink hover:underline">Back to the public dashboard</Link>
        </p>
      </form>
    </main>
  );
}
