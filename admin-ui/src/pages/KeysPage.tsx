import { useState } from "react";
import type { CreatedKey } from "../api/types";
import { CreatedKeyNotice } from "../components/CreatedKeyNotice";
import { DataTable } from "../components/DataTable";
import { EmptyState } from "../components/EmptyState";
import { EditKeyForm, editButtonId, keyColumns } from "../components/KeyRow";
import { TableSkeleton } from "../components/TableSkeleton";
import { NewKeyForm } from "../components/NewKeyForm";
import { PageTitle } from "../components/PageTitle";
import { QueryView } from "../components/QueryView";
import { useKeys } from "../hooks/useKeys";

export function KeysPage() {
  const keys = useKeys();
  const [created, setCreated] = useState<CreatedKey | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const closeEditor = (id: string) => {
    setEditingId(null);
    document.getElementById(editButtonId(id))?.focus();
  };
  const columns = keyColumns((apiKey) => setEditingId(apiKey.id));
  return (
    <>
      <PageTitle>Keys</PageTitle>
      {created && <CreatedKeyNotice key={created.id} created={created} onDismiss={() => setCreated(null)} />}
      <NewKeyForm onCreated={setCreated} />
      <QueryView query={keys} loading={<TableSkeleton />}>
        {(list) =>
          list.length === 0 ? (
            <EmptyState>No keys yet. Create one above.</EmptyState>
          ) : (
            <DataTable
              columns={columns}
              rows={list}
              rowKey={(apiKey) => apiKey.id}
              expandedRow={(apiKey) =>
                apiKey.id === editingId ? <EditKeyForm apiKey={apiKey} onDone={() => closeEditor(apiKey.id)} /> : null
              }
            />
          )
        }
      </QueryView>
    </>
  );
}
