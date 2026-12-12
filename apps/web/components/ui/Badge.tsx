import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import type { Tone } from "@/lib/status";

const tones: Record<Tone | "accent" | "violet", string> = {
  neutral: "bg-ink-3 text-fg-muted border-line",
  active: "bg-violet-soft text-violet border-violet/30",
  success: "bg-maroon-2 text-violet border-maroon-line",
  warning: "bg-warning/10 text-warning border-warning/30",
  danger: "bg-danger-soft text-danger border-danger/30",
  accent: "bg-accent-soft text-accent border-accent/30",
  violet: "bg-violet-soft text-violet border-violet/30",
};

export function Badge({
  tone = "neutral",
  children,
  className,
  dot,
  title,
}: {
  tone?: Tone | "accent" | "violet";
  children: ReactNode;
  className?: string;
  dot?: boolean;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 font-mono text-[0.6875rem] tracking-wide whitespace-nowrap",
        tones[tone],
        className,
      )}
    >
      {dot ? (
        <span
          aria-hidden
          className={cn("h-1.5 w-1.5 rounded-full bg-current", tone === "active" && "animate-pulse-soft")}
        />
      ) : null}
      {children}
    </span>
  );
}
