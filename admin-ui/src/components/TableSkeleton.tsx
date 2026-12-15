export function TableSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div role="status" className="overflow-hidden rounded-md border border-rule bg-panel">
      <span className="sr-only">Loading</span>
      <div className="h-8 border-b border-rule bg-bg" />
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} data-skeleton-row className="flex h-9 items-center border-b border-rule px-3 last:border-b-0">
          <div className="h-2.5 w-3/5 rounded-sm bg-off-soft" />
        </div>
      ))}
    </div>
  );
}
