import { useState, type FormEvent } from "react";
import type { RequestQuery } from "../api/types";
import { useKeys } from "../hooks/useKeys";
import { useProviders } from "../hooks/useProviders";
import { REQUEST_STATUSES } from "../lib/requestStatus";
import { Button } from "./Button";

type Props = { filters: RequestQuery; onChange: (filters: RequestQuery) => void };

function Select({ label, value, options, onChange }: { label: string; value: string; options: [string, string][]; onChange: (value: string) => void }) {
  return (
    <label className="block">
      <span className="mb-1 block text-ink-2">{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)} className="input w-40">
        <option value="">Any</option>
        {options.map(([optionValue, text]) => (
          <option key={optionValue} value={optionValue}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

export function RequestFilters({ filters, onChange }: Props) {
  const keys = useKeys();
  const providers = useProviders();
  const [search, setSearch] = useState(filters.client_request_id ?? "");
  const set = (change: RequestQuery) => onChange({ ...filters, ...change });

  function submit(event: FormEvent) {
    event.preventDefault();
    set({ client_request_id: search.trim() || undefined });
  }

  return (
    <div className="mb-4 flex flex-wrap items-end gap-4">
      <Select label="Key" value={filters.key_id ?? ""} options={(keys.data ?? []).map((apiKey) => [apiKey.id, apiKey.name])} onChange={(value) => set({ key_id: value || undefined })} />
      <Select label="Provider" value={filters.provider ?? ""} options={(providers.data ?? []).map((provider) => [provider.name, provider.name])} onChange={(value) => set({ provider: value || undefined })} />
      <Select label="Status" value={filters.status ?? ""} options={REQUEST_STATUSES.map((status) => [status.value, status.label])} onChange={(value) => set({ status: value || undefined })} />
      <label className="flex items-center gap-2 pb-2">
        <input type="checkbox" checked={!!filters.failovers_gt0} onChange={(e) => set({ failovers_gt0: e.target.checked || undefined })} />
        Only failovers
      </label>
      {Object.values(filters).some(Boolean) && <Button variant="quiet" onClick={() => onChange({})}>Clear filters</Button>}
      <form onSubmit={submit} className="flex w-full items-end gap-2 md:ml-auto md:w-auto">
        <label className="block min-w-0 flex-1">
          <span className="mb-1 block text-ink-2">X-Request-Id</span>
          <input value={search} onChange={(e) => setSearch(e.target.value)} className="input w-full font-mono md:w-64" />
        </label>
        <Button type="submit" variant="secondary">Find</Button>
      </form>
    </div>
  );
}
