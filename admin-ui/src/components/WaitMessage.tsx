import type { Wait } from "../hooks/useWait";
import { formatWait } from "../lib/format";

type Props = { reason: string; wait: Wait; left: number };

/** The exact wait replaces the server's "try again soon". The ticking number is hidden from screen readers, which hear the full wait once. */
export function WaitMessage({ reason, wait, left }: Props) {
  if (left === 0) return <>You can try again now.</>;
  return (
    <>
      {reason.replace(/, try again soon\.$/, ".")} <span aria-hidden>Try again in {formatWait(left)}.</span>
      <span className="sr-only">Try again in {formatWait(wait.seconds)}.</span>
    </>
  );
}
