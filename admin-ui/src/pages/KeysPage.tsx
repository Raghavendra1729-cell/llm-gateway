import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import type { ApiKey, CreatedKey } from "../api/types";
import { CreatedKeyNotice } from "../components/CreatedKeyNotice";
import { DataTable } from "../components/DataTable";
import { EmptyState } from "../components/EmptyState";
import { DisableKeyPanel, EditKeyForm, actionButtonId, keyColumns, type RowAction } from "../components/KeyRow";
import { TableSkeleton } from "../components/TableSkeleton";
import { NewKeyForm } from "../components/NewKeyForm";
import { PageTitle } from "../components/PageTitle";
import { QueryView } from "../components/QueryView";
import { useKeys } from "../hooks/useKeys";
import { formatCount, formatNumber } from "../lib/format";

const newestFirst = (a: ApiKey, b: ApiKey) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id);

function matches(apiKey: ApiKey, search: string) {
  const needle = search.trim().toLowerCase();
  return !needle || apiKey.name.toLowerCase().includes(needle) || apiKey.key_prefix.toLowerCase().includes(needle);
}

export function KeysPage() {
  const keys = useKeys();
  const [params, setParams] = useSearchParams();
  const search = params.get("q") ?? "";
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [newId, setNewId] = useState<string | null>(null);
  const [open, setOpen] = useState<{ id: string; action: RowAction } | null>(null);
  const sorted = useMemo(() => [...(keys.data ?? [])].sort(newestFirst), [keys.data]);
  const highlighted = useMemo(() => new Set<string | number>(newId ? [newId] : []), [newId]);

  const setSearch = (value: string) => setParams(value ? { q: value } : {}, { replace: true });
  const rowPanel = (apiKey: ApiKey) => {
    if (apiKey.id !== open?.id) return null;
    const close = () => {
      setOpen(null);
      document.getElementById(actionButtonId(open.id, open.action))?.focus();
    };
    const Panel = open.action === "edit" ? EditKeyForm : DisableKeyPanel;
    return <Panel apiKey={apiKey} onDone={close} />;
  };
  const onCreated = (key: CreatedKey) => {
    setCreated(key);
    setNewId(key.id);
    if (search) setSearch("");
  };
  const columns = keyColumns(({ id }, action) => setOpen({ id, action }));

  return (
    <>
      <PageTitle note="One key per app, each with its own limits. Only a hash of the key is stored.">Keys</PageTitle>
      {created ? (
        <CreatedKeyNotice created={created} onDismiss={() => setCreated(null)} />
      ) : (
        <NewKeyForm onCreated={onCreated} focusName={newId !== null} />
      )}
      <QueryView query={keys} loading={<TableSkeleton />}>
        {() => {
          if (sorted.length === 0) return <EmptyState>No keys yet. Create one above.</EmptyState>;
          const shown = sorted.filter((apiKey) => matches(apiKey, search));
          return (
            <>
              <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
                <label className="block w-full sm:w-72">
                  <span className="mb-1 block text-ink-2">Search keys</span>
                  <input
                    type="search"
                    value={search}
                    placeholder="Name or prefix"
                    onChange={(e) => setSearch(e.target.value)}
                    className="input w-full"
                  />
                </label>
                <p className="text-sm text-ink-2" aria-live="polite">
                  {shown.length === sorted.length
                    ? `${formatCount(sorted.length, "key")}, newest first`
                    : `${formatNumber(shown.length)} of ${formatCount(sorted.length, "key")}`}
                </p>
              </div>
              {shown.length === 0 ? (
                <EmptyState>No key matches “{search.trim()}”.</EmptyState>
              ) : (
                <DataTable
                  columns={columns}
                  rows={shown}
                  rowKey={(apiKey) => apiKey.id}
                  newKeys={highlighted}
                  expandedRow={rowPanel}
                />
              )}
            </>
          );
        }}
      </QueryView>
    </>
  );
}
