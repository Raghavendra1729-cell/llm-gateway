import { formatTime, fullTime } from "../lib/format";

export function Time({ value }: { value: string }) {
  return (
    <time dateTime={value} title={fullTime(value)} className="whitespace-nowrap">
      {formatTime(value)}
    </time>
  );
}
