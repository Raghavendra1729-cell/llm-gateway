import { useState, type FormEvent } from "react";
import type { CreatedKey, NewKey } from "../api/types";
import { useCreateKey } from "../hooks/useKeys";
import { LIMIT_HINT, parseLimit } from "../lib/limits";
import { Button } from "./Button";
import { NumberField } from "./NumberField";

const DEFAULTS = { rpm: "60", tpm: "20000", daily: "200000" };

export function NewKeyForm({ onCreated }: { onCreated: (key: CreatedKey) => void }) {
  const create = useCreateKey();
  const [name, setName] = useState("");
  const [rpm, setRpm] = useState(DEFAULTS.rpm);
  const [tpm, setTpm] = useState(DEFAULTS.tpm);
  const [daily, setDaily] = useState(DEFAULTS.daily);
  const [userRpm, setUserRpm] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  function reset() {
    setName("");
    setRpm(DEFAULTS.rpm);
    setTpm(DEFAULTS.tpm);
    setDaily(DEFAULTS.daily);
    setUserRpm("");
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    const rpmLimit = parseLimit(rpm);
    const tpmLimit = parseLimit(tpm);
    const dailyTokens = parseLimit(daily);
    const userRpmLimit = userRpm === "" ? undefined : parseLimit(userRpm);
    if (!trimmed) {
      setProblem("Name is required");
      return;
    }
    if (rpmLimit === null || tpmLimit === null || dailyTokens === null || userRpmLimit === null) {
      setProblem(LIMIT_HINT);
      return;
    }
    setProblem(null);
    const body: NewKey = { name: trimmed, rpm_limit: rpmLimit, tpm_limit: tpmLimit, daily_tokens: dailyTokens };
    if (userRpmLimit !== undefined) body.user_rpm_limit = userRpmLimit;
    create.mutate(body, {
      onSuccess: (created) => {
        reset();
        onCreated(created);
      },
    });
  }

  return (
    <form onSubmit={submit} className="mb-6 flex flex-wrap items-end gap-4 rounded-md border border-rule bg-panel p-4">
      <label className="block">
        <span className="mb-1 block text-ink-2">Name</span>
        <input value={name} onChange={(e) => setName(e.target.value)} className="input w-44" />
      </label>
      <NumberField label="Requests per minute" value={rpm} onChange={setRpm} />
      <NumberField label="Tokens per minute" value={tpm} onChange={setTpm} />
      <NumberField label="Tokens per day" value={daily} onChange={setDaily} />
      <NumberField label="Per-user requests per minute" value={userRpm} onChange={setUserRpm} optional />
      <Button type="submit" disabled={create.isPending}>
        New key
      </Button>
      {(problem || create.error) && (
        <p role="alert" className="basis-full text-bad">
          {problem ?? create.error?.message}
        </p>
      )}
    </form>
  );
}
