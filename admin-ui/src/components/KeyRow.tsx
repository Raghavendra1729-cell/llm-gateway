import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import type { ApiKey } from "../api/types";
import { usePatchKey } from "../hooks/useKeys";
import { formatNumber } from "../lib/format";
import { LIMIT_HINT, parseLimit } from "../lib/limits";
import { BudgetBar } from "./BudgetBar";
import { Button } from "./Button";
import type { Column } from "./DataTable";
import { NumberField } from "./NumberField";
import { ConfirmAction } from "./ConfirmAction";
import { Chip } from "./StatusChip";
import { Time } from "./Time";

const UNKNOWN_USAGE_TITLE = "Unknown, the limiter could not read usage";

function KeyStatus({ active }: { active: boolean }) {
  return active ? <Chip tone="ok" dot="filled" label="Active" /> : <Chip tone="off" dot="ring" label="Disabled" />;
}

export const editButtonId = (id: string) => `edit-key-${id}`;

function KeyActions({ apiKey, onEdit }: { apiKey: ApiKey; onEdit: () => void }) {
  const patch = usePatchKey();
  const setActive = (active: boolean) => patch.mutate({ id: apiKey.id, body: { active } });
  return (
    <>
      <div className="flex min-w-36 flex-wrap justify-end gap-1">
        <Button id={editButtonId(apiKey.id)} variant="quiet" disabled={patch.isPending} aria-label={`Edit ${apiKey.name}`} onClick={onEdit}>
          Edit
        </Button>
        {apiKey.active ? (
          <ConfirmAction
            label="Disable"
            accessibleLabel={`Disable ${apiKey.name}`}
            question={`Disable ${apiKey.name}? Its requests get 401 at once.`}
            confirmLabel="Disable key"
            disabled={patch.isPending}
            onConfirm={() => setActive(false)}
          />
        ) : (
          <Button variant="quiet" disabled={patch.isPending} aria-label={`Enable ${apiKey.name}`} onClick={() => setActive(true)}>
            Enable
          </Button>
        )}
      </div>
      {patch.error && <p role="alert" className="ml-auto mt-1 max-w-52 text-bad">{patch.error.message}</p>}
    </>
  );
}

const perMinute = (value: number | null) => (value === null ? "–" : formatNumber(value));

export const keyColumns = (onEdit: (apiKey: ApiKey) => void): Column<ApiKey>[] => [
  {
    header: "Name",
    cell: (apiKey) => (
      <>
        <span className="block font-medium">{apiKey.name}</span>
        <span className="block font-mono text-xs text-ink-3">{apiKey.key_prefix}</span>
      </>
    ),
  },
  { header: "Created", cell: (apiKey) => <Time value={apiKey.created_at} /> },
  { header: "Requests/min", align: "right", cell: (apiKey) => formatNumber(apiKey.rpm_limit) },
  { header: "Tokens/min", align: "right", cell: (apiKey) => formatNumber(apiKey.tpm_limit) },
  { header: "Per user/min", align: "right", cell: (apiKey) => perMinute(apiKey.user_rpm_limit) },
  {
    header: "Tokens today",
    align: "right",
    cell: (apiKey) => {
      const { tokens_used_today: used, daily_tokens: budget } = apiKey;
      const over = used !== null && used >= budget;
      return (
        <div title={used === null ? UNKNOWN_USAGE_TITLE : undefined} className="inline-block text-right">
          <span className={over ? "text-bad" : ""}>
            {used === null ? "–" : formatNumber(used)} of {formatNumber(budget)}
          </span>
          <BudgetBar used={used} budget={budget} />
        </div>
      );
    },
  },
  { header: "Status", cell: (apiKey) => <KeyStatus active={apiKey.active} /> },
  { header: "Actions", hideHeader: true, align: "right", cell: (apiKey) => <KeyActions apiKey={apiKey} onEdit={() => onEdit(apiKey)} /> },
];

export function EditKeyForm({ apiKey, onDone }: { apiKey: ApiKey; onDone: () => void }) {
  const patch = usePatchKey();
  const form = useRef<HTMLFormElement>(null);
  const hintId = useId();
  const [rpm, setRpm] = useState(String(apiKey.rpm_limit));
  const [tpm, setTpm] = useState(String(apiKey.tpm_limit));
  const [daily, setDaily] = useState(String(apiKey.daily_tokens));
  const [perUser, setPerUser] = useState(apiKey.user_rpm_limit === null ? "" : String(apiKey.user_rpm_limit));
  const rpmLimit = parseLimit(rpm);
  const tpmLimit = parseLimit(tpm);
  const dailyTokens = parseLimit(daily);
  const perUserLimit = perUser === "" ? null : parseLimit(perUser);
  const perUserInvalid = perUser !== "" && perUserLimit === null;
  const valid = rpmLimit !== null && tpmLimit !== null && dailyTokens !== null && !perUserInvalid;

  useEffect(() => form.current?.querySelector("input")?.focus(), []);

  function save(event: FormEvent) {
    event.preventDefault();
    if (rpmLimit === null || tpmLimit === null || dailyTokens === null || perUserInvalid) return;
    const body = { rpm_limit: rpmLimit, tpm_limit: tpmLimit, daily_tokens: dailyTokens, user_rpm_limit: perUserLimit };
    patch.mutate({ id: apiKey.id, body }, { onSuccess: onDone });
  }

  function cancelOnEscape(event: KeyboardEvent) {
    if (event.key === "Escape") onDone();
  }

  return (
    <form ref={form} onSubmit={save} onKeyDown={cancelOnEscape}>
      <div className="flex flex-wrap items-end gap-3">
        <NumberField label="Requests per minute" value={rpm} onChange={setRpm} invalid={rpmLimit === null} describedBy={hintId} />
        <NumberField label="Tokens per minute" value={tpm} onChange={setTpm} invalid={tpmLimit === null} describedBy={hintId} />
        <NumberField label="Tokens per day" value={daily} onChange={setDaily} invalid={dailyTokens === null} describedBy={hintId} />
        <NumberField label="Per-user requests per minute" value={perUser} onChange={setPerUser} optional invalid={perUserInvalid} describedBy={hintId} />
        <div className="flex gap-2">
          <Button type="submit" disabled={!valid || patch.isPending}>Save</Button>
          <Button variant="quiet" onClick={onDone}>Cancel</Button>
        </div>
      </div>
      {!valid && <p id={hintId} className="mt-2 text-bad">{LIMIT_HINT}</p>}
      {patch.error && <p role="alert" className="mt-2 text-bad">{patch.error.message}</p>}
    </form>
  );
}
