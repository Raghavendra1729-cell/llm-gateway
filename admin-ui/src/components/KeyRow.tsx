import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import type { ApiKey } from "../api/types";
import { usePatchKey } from "../hooks/useKeys";
import { formatNumber } from "../lib/format";
import { BudgetBar } from "./BudgetBar";
import { Button } from "./Button";
import type { Column } from "./DataTable";
import { FormError } from "./FormError";
import { LimitFields, LimitHint, limitsFrom } from "./LimitFields";
import { ConfirmPanel } from "./ConfirmPanel";
import { Chip } from "./StatusChip";
import { Time } from "./Time";

const UNKNOWN_USAGE_TITLE = "Unknown, the limiter could not read usage";

function KeyStatus({ active }: { active: boolean }) {
  return active ? <Chip tone="ok" dot="filled" label="Active" /> : <Chip tone="off" dot="ring" label="Disabled" />;
}

/** What is open under a row of the table. */
export type RowAction = "edit" | "disable";
export const actionButtonId = (id: string, action: RowAction) => `${action}-key-${id}`;

function KeyActions({ apiKey, onOpen }: { apiKey: ApiKey; onOpen: (action: RowAction) => void }) {
  const patch = usePatchKey();
  // One button for both states, so the focus stays on it when the key changes.
  const toggle = () => (apiKey.active ? onOpen("disable") : patch.mutate({ id: apiKey.id, body: { active: true } }));
  const label = apiKey.active ? "Disable" : "Enable";
  return (
    <>
      <div className="flex justify-end gap-1 max-md:flex-col max-md:items-end">
        <Button id={actionButtonId(apiKey.id, "edit")} variant="quiet" disabled={patch.isPending} aria-label={`Edit ${apiKey.name}`} onClick={() => onOpen("edit")}>
          Edit
        </Button>
        <Button id={actionButtonId(apiKey.id, "disable")} variant="quiet" disabled={patch.isPending} aria-label={`${label} ${apiKey.name}`} onClick={toggle}>
          {label}
        </Button>
      </div>
      <FormError error={patch.error} className="ml-auto mt-1 max-w-52 whitespace-normal" />
    </>
  );
}

export function DisableKeyPanel({ apiKey, onDone }: { apiKey: ApiKey; onDone: () => void }) {
  const patch = usePatchKey();
  return (
    <>
      <ConfirmPanel
        question={`Disable ${apiKey.name}? Its requests get 401 at once.`}
        confirmLabel="Disable key"
        disabled={patch.isPending}
        onConfirm={() => patch.mutate({ id: apiKey.id, body: { active: false } }, { onSuccess: onDone })}
        onCancel={onDone}
      />
      <FormError error={patch.error} />
    </>
  );
}

const perMinute = (value: number | null) => (value === null ? "–" : formatNumber(value));

export const keyColumns = (onOpen: (apiKey: ApiKey, action: RowAction) => void): Column<ApiKey>[] => [
  {
    header: "Name",
    cell: (apiKey) => (
      <>
        <span className="block font-medium">{apiKey.name}</span>
        <span className="block font-mono text-xs text-ink-3">{apiKey.key_prefix}</span>
      </>
    ),
  },
  { header: "Created", hideOnPhone: true, cell: (apiKey) => <Time value={apiKey.created_at} /> },
  { header: "Requests/min", hideOnPhone: true, align: "right", cell: (apiKey) => formatNumber(apiKey.rpm_limit) },
  { header: "Tokens/min", hideOnPhone: true, align: "right", cell: (apiKey) => formatNumber(apiKey.tpm_limit) },
  { header: "Per user/min", hideOnPhone: true, align: "right", cell: (apiKey) => perMinute(apiKey.user_rpm_limit) },
  {
    header: "Tokens today",
    align: "right",
    cell: (apiKey) => {
      const { tokens_used_today: used, daily_tokens: budget } = apiKey;
      const over = used !== null && used >= budget;
      return (
        <div title={used === null ? UNKNOWN_USAGE_TITLE : undefined} className="inline-block text-right max-md:whitespace-normal">
          <span className={over ? "text-bad" : ""}>
            {used === null ? "–" : formatNumber(used)} of {formatNumber(budget)}
          </span>
          <BudgetBar used={used} budget={budget} />
        </div>
      );
    },
  },
  { header: "Status", cell: (apiKey) => <KeyStatus active={apiKey.active} /> },
  { header: "Actions", hideHeader: true, align: "right", cell: (apiKey) => <KeyActions apiKey={apiKey} onOpen={(action) => onOpen(apiKey, action)} /> },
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
