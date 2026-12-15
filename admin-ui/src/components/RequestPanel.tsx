import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import type { UsageRecord } from "../api/types";
import { ApiError } from "../api/client";
import { useRequest } from "../hooks/useRequest";
import { dateTime, formatMs, formatNumber } from "../lib/format";
import { Button } from "./Button";
import { RequestStatusChip } from "./RequestStatusChip";
import { SidePanel } from "./SidePanel";

type Props = {
  requestId: string;
  loaded: UsageRecord | undefined;
  keyName: (keyId: string) => string;
  onClose: () => void;
};

const Group = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="mt-4">
    <h3 className="text-xs font-medium text-ink-2">{title}</h3>
    <dl className="mt-1 space-y-1">{children}</dl>
  </section>
);

const Field = ({ name, children }: { name: string; children: ReactNode }) => (
  <div className="flex items-baseline justify-between gap-4">
    <dt className="shrink-0 text-ink-2">{name}</dt>
    <dd className="break-all text-right">{children}</dd>
  </div>
);

function CopyId({ value }: { value: string }) {
  const [copied, setCopied] = useState<"idle" | "copied" | "failed">("idle");
  const copy = () => {
    navigator.clipboard.writeText(value).then(() => setCopied("copied"), () => setCopied("failed"));
  };
  return (
    <span className="inline-flex items-baseline gap-2">
      <span className="font-mono">{value}</span>
      <Button variant="quiet" className="h-6" onClick={copy}>{copied === "copied" ? "Copied" : copied === "failed" ? "Copy failed" : "Copy"}</Button>
    </span>
  );
}

function Details({ row, keyName }: { row: UsageRecord; keyName: string }) {
  return (
    <>
      <RequestStatusChip status={row.status} />
      <Group title="Request">
        <Field name="Time"><time dateTime={row.created_at}>{dateTime(row.created_at)}</time></Field>
        <Field name="Request id"><span className="font-mono">{row.request_id}</span></Field>
        <Field name="X-Request-Id">{row.client_request_id ? <CopyId value={row.client_request_id} /> : "–"}</Field>
      </Group>
      <Group title="Routing">
        <Field name="Key">{keyName}</Field>
        <Field name="Alias">{row.alias}</Field>
        <Field name="Provider">{row.provider ?? "–"}</Field>
        <Field name="Failovers">{formatNumber(row.failovers)}</Field>
        <Field name="Model">{row.model ?? "–"}</Field>
      </Group>
      <Group title="Tokens">
        <Field name="In">{formatNumber(row.prompt_tokens)}</Field>
        <Field name="Out">{formatNumber(row.completion_tokens)}</Field>
        {row.tokens_estimated && <p className="text-ink-3">Token counts are estimated</p>}
      </Group>
      <Group title="Timing">
        <Field name="First token">{formatMs(row.ttft_ms)}</Field>
        <Field name="Total">{formatMs(row.total_ms)}</Field>
        <Field name="Overhead">{formatMs(row.gateway_ms)}</Field>
      </Group>
    </>
  );
}

export function RequestPanel({ requestId, loaded, keyName, onClose }: Props) {
  const fetched = useRequest(requestId, !loaded);
  const row = loaded ?? fetched.data;
  const missing = fetched.error instanceof ApiError && fetched.error.status === 404;
  return (
    <SidePanel title="Request" onClose={onClose}>
      {row && <Details key={row.request_id} row={row} keyName={keyName(row.key_id)} />}
      {!row && fetched.isPending && <p role="status" className="text-ink-3">Loading request</p>}
      {!row && missing && (
        <p>
          No request with id {requestId}.{" "}
          <Link to="/requests" className="text-ink-2 hover:text-ink hover:underline">Back to requests</Link>
        </p>
      )}
      {!row && fetched.error && !missing && <p role="alert" className="text-bad">Couldn't load this request.</p>}
    </SidePanel>
  );
}
