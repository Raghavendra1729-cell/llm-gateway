import type { ComponentProps } from "react";

type Variant = "primary" | "secondary" | "quiet" | "danger";

const variants: Record<Variant, string> = {
  primary: "bg-accent px-3 text-on-accent enabled:hover:bg-accent-strong",
  secondary: "border border-rule-strong bg-panel px-3 text-ink enabled:hover:bg-bg",
  quiet: "px-2 text-ink-2 enabled:hover:text-ink enabled:hover:underline",
  danger: "border border-bad bg-panel px-3 text-bad enabled:hover:bg-bad-soft",
};

/** `paused` is for a button that comes back by itself. It keeps the keyboard focus, which `disabled` would take away. */
type Props = ComponentProps<"button"> & { variant?: Variant; paused?: boolean };

export function Button({ variant = "primary", className = "", paused = false, onClick, ...props }: Props) {
  return (
    <button
      type="button"
      aria-disabled={paused || undefined}
      onClick={paused ? undefined : onClick}
      className={`inline-flex h-8 max-md:h-10 items-center justify-center whitespace-nowrap select-none rounded-sm font-medium disabled:opacity-40 aria-disabled:pointer-events-none aria-disabled:opacity-40 ${variants[variant]} ${className}`}
      {...props}
    />
  );
}
