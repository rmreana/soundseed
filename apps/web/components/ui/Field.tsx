import { useId, type ReactNode } from "react";
import { cn } from "@/lib/cn";

/** Label + control + hint/error wiring. `children` receives the ids to put on the control. */
export function Field({
  label,
  hint,
  error,
  optional,
  counter,
  className,
  children,
}: {
  label: string;
  hint?: ReactNode;
  error?: string;
  optional?: boolean;
  counter?: { value: number; max: number };
  className?: string;
  children: (ids: { id: string; describedBy: string | undefined; invalid: boolean }) => ReactNode;
}) {
  const id = useId();
  const hintId = `${id}-hint`;
  const errId = `${id}-err`;
  const describedBy = [hint ? hintId : null, error ? errId : null].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cn("space-y-1.5", className)}>
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
          {optional ? <span className="ml-1.5 text-xs font-normal text-fg-subtle">optional</span> : null}
        </label>
        {counter ? (
          <span
            className={cn("text-xs tabular-nums", counter.value > counter.max ? "text-danger" : "text-fg-subtle")}
            aria-hidden
          >
            {counter.value.toLocaleString("en-US")}/{counter.max.toLocaleString("en-US")}
          </span>
        ) : null}
      </div>
      {children({ id, describedBy, invalid: !!error })}
      {hint ? (
        <p id={hintId} className="text-xs text-fg-subtle">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={errId} className="text-xs text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}
