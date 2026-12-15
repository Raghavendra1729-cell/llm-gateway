export function PageTitle({ children }: { children: string }) {
  return <h1 className="sr-only">{children}</h1>;
}
