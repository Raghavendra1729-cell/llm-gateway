import type { ButtonHTMLAttributes } from "react";

type Variant = "primary" | "secondary" | "quiet";

const variants: Record<Variant, string> = {
  primary: "bg-accent px-3 text-white enabled:hover:bg-accent-strong",
  secondary: "border border-rule-strong bg-panel px-3 text-ink enabled:hover:bg-bg",
  quiet: "px-2 text-ink-2 enabled:hover:text-ink enabled:hover:underline",
};

type Props = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant };

export function Button({ variant = "primary", className = "", ...props }: Props) {
  return (
    <button
      type="button"
      className={`inline-flex h-8 items-center justify-center whitespace-nowrap rounded-sm font-medium disabled:opacity-40 ${variants[variant]} ${className}`}
      {...props}
    />
  );
}
