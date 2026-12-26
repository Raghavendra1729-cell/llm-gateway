type Props = { children: string; note: string };

export function PageTitle({ children, note }: Props) {
  return (
    <div className="mb-6 max-w-[75ch]">
      <h1 className="text-xl font-bold">{children}</h1>
      <p className="mt-1 text-ink-2">{note}</p>
    </div>
  );
}
