import { errorMessage } from "./ErrorState";

export function FormError({ error, className = "mt-2" }: { error: Error | null; className?: string }) {
  if (!error) return null;
  return <p role="alert" className={`text-bad ${className}`}>{errorMessage(error)}</p>;
}
