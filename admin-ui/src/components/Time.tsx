import { formatMinute, formatTime, fullTime } from "../lib/format";

export function Time({ value, minute = false }: { value: string; minute?: boolean }) {
  return (
    <time dateTime={value} title={fullTime(value)} className="whitespace-nowrap">
      {minute ? formatMinute(value) : formatTime(value)}
    </time>
  );
}
