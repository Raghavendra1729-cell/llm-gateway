export function Code({ label, children }: { label: string; children: string }) {
  return (
    <div className="min-w-0">
      <h3 className="mb-1 text-sm font-medium text-ink-2">{label}</h3>
      <pre className="whitespace-pre-wrap rounded-sm bg-bg p-3 font-mono text-xs [overflow-wrap:anywhere]">{children}</pre>
    </div>
  );
}
