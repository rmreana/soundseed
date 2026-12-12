"use client";
import { ServerOff } from "lucide-react";
import { useCapabilities } from "@/components/CapabilitiesProvider";
import { Button } from "@/components/ui/Button";
import { API_BASE_URL } from "@/lib/config";

/** Global API-unreachable state with instructions. */
export function ApiStatusBanner() {
  const { unreachable, loading, reload } = useCapabilities();
  if (!unreachable) return null;
  return (
    <div role="alert" className="border-b border-danger/30 bg-danger-soft">
      <div className="mx-auto flex max-w-7xl flex-col gap-3 px-4 py-4 text-sm sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <div className="flex gap-3">
          <ServerOff className="mt-0.5 h-4 w-4 shrink-0 text-danger" aria-hidden />
          <div>
            <p className="font-medium">Can&apos;t reach the Soundseed API at {API_BASE_URL}.</p>
            <p className="mt-1 text-fg-muted">
              Start the backend from the repository root:{" "}
              <code className="rounded bg-ink-2 px-1.5 py-0.5 font-mono text-xs text-fg">
                scripts/dev-api.sh
              </code>
              {" "}— or, for UI development only, <code className="rounded bg-ink-2 px-1.5 py-0.5 font-mono text-xs text-fg">npm run mock-api</code> in <code className="font-mono text-xs">apps/web</code>.
            </p>
          </div>
        </div>
        <Button variant="outline" size="sm" onClick={reload} loading={loading}>
          Retry
        </Button>
      </div>
    </div>
  );
}
