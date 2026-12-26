import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { EmptyState } from "../components/EmptyState";
import { TableSkeleton } from "../components/TableSkeleton";
import { PageTitle } from "../components/PageTitle";
import { ProviderDetail } from "../components/ProviderDetail";
import { QueryView } from "../components/QueryView";
import { useProviders } from "../hooks/useProviders";

export function ProvidersPage() {
  const providers = useProviders();
  const { hash } = useLocation();
  const loaded = providers.data !== undefined;
  useEffect(() => {
    if (loaded && hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
  }, [loaded, hash]);
  return (
    <>
      <PageTitle note="Where requests can go. A disabled provider, or one with an open breaker, is skipped.">Providers</PageTitle>
      <QueryView query={providers} loading={<TableSkeleton rows={4} />}>
        {(list) =>
          list.length === 0 ? (
            <EmptyState>No providers configured.</EmptyState>
          ) : (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              {list.map((p) => (
                <ProviderDetail key={p.name} provider={p} />
              ))}
            </div>
          )
        }
      </QueryView>
    </>
  );
}
