import { Button } from "./Button";
import { ApiError, NetworkError } from "../api/client";

type Props = { error: Error; onRetry?: () => void };

export const errorMessage = (error: Error) => {
  if (error instanceof NetworkError) return "Can't reach the gateway. Check that it is running.";
  return error instanceof ApiError ? error.message : "Request failed";
};

export function ErrorState({ error, onRetry }: Props) {
  return (
    <div
      role="alert"
      className="mb-3 flex items-center gap-3 rounded-sm border border-rule bg-bad-soft px-3 py-2 text-base text-bad"
    >
      <span>{errorMessage(error)}</span>
      {onRetry && (
        <Button variant="secondary" onClick={onRetry}>Retry</Button>
      )}
    </div>
  );
}
