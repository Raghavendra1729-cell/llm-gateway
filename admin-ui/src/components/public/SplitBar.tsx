import { formatShare } from "../../lib/format";
import { Legend } from "./Charts";

/** One bar for the whole time: the gateway's part, then the providers' part. */
export function SplitBar({ share }: { share: number }) {
  return (
    <div>
      <div aria-hidden className="flex h-4 gap-0.5">
        <span className="min-w-1 rounded-l-xs bg-chart" style={{ width: `${share * 100}%` }} />
        <span className="flex-1 rounded-r-xs bg-chart-context" />
      </div>
      <div className="mt-2">
        <Legend
          items={[
            { label: `Gateway ${formatShare(share)} of the time`, className: "rounded-[2px] bg-chart" },
            { label: "Providers, the rest", className: "rounded-[2px] bg-chart-context" },
          ]}
        />
      </div>
    </div>
  );
}
