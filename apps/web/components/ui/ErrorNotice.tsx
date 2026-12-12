import { AlertTriangle } from "lucide-react";
import type { ReactNode } from "react";
import { ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";

/** Displays an API error message as plain text, with its request id for support. */
export function ErrorNotice({
  error,
  title,
  action,
  className,
}: {
  error: unknown;
  title?: string;
  action?: ReactNode;
  className?: string;
}) {
  const message = error instanceof ApiError ? error.message : typeof error === "string" ? error : "Something went wrong.";
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div
      role="alert"
      className={cn("flex gap-3 rounded-2xl border border-danger/30 bg-danger-soft p-4 text-sm", className)}
    >
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden />
      <div className="min-w-0 flex-1">
        {title ? <p className="font-medium text-fg">{title}</p> : null}
        <p className="break-words text-fg-muted">{message}</p>
        {requestId ? <p className="mt-1 font-mono text-xs text-fg-subtle">Request ID: {requestId}</p> : null}
        {action ? <div className="mt-3">{action}</div> : null}
      </div>
    </div>
  );
}
