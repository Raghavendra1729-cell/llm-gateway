import { useId, useState, type FormEvent } from "react";
import type { CreatedKey, NewKey } from "../api/types";
import { useCreateKey } from "../hooks/useKeys";
import { Button } from "./Button";
import { FormError } from "./FormError";
import { LimitFields, LimitHint, limitsFrom } from "./LimitFields";

const DEFAULTS = { rpm: "60", tpm: "20000", daily: "200000", perUser: "" };

type Props = { onCreated: (key: CreatedKey) => void; focusName: boolean };

export function NewKeyForm({ onCreated, focusName }: Props) {
  const create = useCreateKey();
  const [name, setName] = useState("");
  const [texts, setTexts] = useState(DEFAULTS);
  const [nameMissing, setNameMissing] = useState(false);
  const nameHint = useId();
  const limitHint = useId();
  const limits = limitsFrom(texts);

  function submit(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    setNameMissing(!trimmed);
    if (!trimmed || !limits) return;
    const { user_rpm_limit, ...rest } = limits;
    const body: NewKey = { name: trimmed, ...rest };
    if (user_rpm_limit !== null) body.user_rpm_limit = user_rpm_limit;
    create.mutate(body, { onSuccess: onCreated });
  }

  return (
    <form onSubmit={submit} aria-label="New key" className="mb-6 rounded-md border border-rule bg-panel p-4">
      <div className="flex flex-wrap items-end gap-4">
        <label className="block">
          <span className="mb-1 block text-ink-2">Name</span>
          <input
            value={name}
            autoFocus={focusName}
            placeholder="The app that will use it"
            aria-invalid={nameMissing || undefined}
            aria-describedby={nameMissing ? nameHint : undefined}
            onChange={(e) => {
              setName(e.target.value);
              setNameMissing(false);
            }}
            className="input w-52"
          />
        </label>
        <LimitFields texts={texts} onChange={setTexts} hintId={limitHint} />
        <Button type="submit" disabled={create.isPending || !limits}>
          {create.isPending ? "Creating key" : "Create key"}
        </Button>
      </div>
      {nameMissing && <p id={nameHint} role="alert" className="mt-2 text-bad">Give the key a name, so you can tell later which app uses it.</p>}
      {!limits && <LimitHint id={limitHint} />}
      <FormError error={create.error} />
    </form>
  );
}
