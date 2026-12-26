import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import type { ApiKey } from "../api/types";
import { usePatchKey } from "../hooks/useKeys";
import { formatNumber } from "../lib/format";
import { BudgetBar } from "./BudgetBar";
import { Button } from "./Button";
import type { Column } from "./DataTable";
import { FormError } from "./FormError";
import { LimitFields, LimitHint, limitsFrom } from "./LimitFields";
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
      <FormError error={patch.error} className="ml-auto mt-1 max-w-52 whitespace-normal" />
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

const asText = (value: number | null) => (value === null ? "" : String(value));

export function EditKeyForm({ apiKey, onDone }: { apiKey: ApiKey; onDone: () => void }) {
  const patch = usePatchKey();
  const form = useRef<HTMLFormElement>(null);
  const hintId = useId();
  const [texts, setTexts] = useState({
    rpm: asText(apiKey.rpm_limit),
    tpm: asText(apiKey.tpm_limit),
    daily: asText(apiKey.daily_tokens),
    perUser: asText(apiKey.user_rpm_limit),
  });
  const limits = limitsFrom(texts);

  useEffect(() => form.current?.querySelector("input")?.focus(), []);

  function save(event: FormEvent) {
    event.preventDefault();
    if (limits) patch.mutate({ id: apiKey.id, body: limits }, { onSuccess: onDone });
  }

  function cancelOnEscape(event: KeyboardEvent) {
    if (event.key === "Escape") onDone();
  }

  return (
    <form ref={form} aria-label={`Limits of ${apiKey.name}`} onSubmit={save} onKeyDown={cancelOnEscape}>
      <div className="flex flex-wrap items-end gap-3">
        <LimitFields texts={texts} onChange={setTexts} hintId={hintId} />
        <div className="flex gap-2">
          <Button type="submit" disabled={!limits || patch.isPending}>{patch.isPending ? "Saving" : "Save"}</Button>
          <Button variant="quiet" onClick={onDone}>Cancel</Button>
        </div>
      </div>
      {!limits && <LimitHint id={hintId} />}
      <FormError error={patch.error} />
    </form>
  );
}
