"use client";
import { Cpu, Radio, ServerOff, Loader2 } from "lucide-react";
import { useCapabilities, hasLiveProvider } from "@/components/CapabilitiesProvider";
import { Popover } from "@/components/ui/Popover";
import { Badge } from "@/components/ui/Badge";
import { cn } from "@/lib/cn";
import { humanize } from "@/lib/format";

/** Persistent mode badge + capabilities popover, driven only by GET /capabilities. */
export function ModeBadge() {
  const { capabilities: c, loading, unreachable, error, reload } = useCapabilities();

  let label: string;
  let Icon = Cpu;
  let tone = "border-line bg-ink-2 text-fg-muted";
  if (loading && !c) {
    label = "Checking API…";
    Icon = Loader2;
  } else if (!c) {
    label = unreachable ? "API offline" : "API error";
    Icon = ServerOff;
    tone = "border-danger/40 bg-danger-soft text-danger";
  } else if (c.demo_mode || !hasLiveProvider(c)) {
    label = "Demo mode — local templates & visuals";
    tone = "border-accent/30 bg-accent-soft text-accent";
  } else {
    label = "Live providers configured";
    Icon = Radio;
    tone = "border-violet/40 bg-violet-soft text-violet";
  }

  return (
    <Popover
      triggerLabel={`Mode: ${label}. Show provider capabilities`}
      triggerClassName={cn(
        "inline-flex h-8 max-w-[50vw] items-center gap-2 rounded-full border px-3 text-xs font-medium transition-colors hover:brightness-125",
        tone,
      )}
      trigger={
        <>
          <Icon className={cn("h-3.5 w-3.5 shrink-0", loading && !c && "animate-spin")} aria-hidden />
          <span className="truncate sm:hidden">{label.split(" — ")[0]}</span>
          <span className="hidden truncate sm:inline">{label}</span>
        </>
      }
    >
      {!c ? (
        <div className="space-y-3 text-sm">
          <p className="font-medium">{unreachable ? "The Soundseed API is not reachable." : "Capabilities unavailable."}</p>
          <p className="text-fg-muted">{error?.message}</p>
          <button type="button" onClick={reload} className="text-accent underline underline-offset-4">
            Try again
          </button>
        </div>
      ) : (
        <div className="space-y-4 text-sm">
          <div>
            <p className="font-display text-base font-semibold">Provider capabilities</p>
            <p className="mt-0.5 text-xs text-fg-subtle">
              Reported by the local API. Paid generation is{" "}
              {c.paid_generation_enabled ? "enabled" : "disabled"}.
            </p>
          </div>
          <ul className="divide-y divide-line rounded-xl border border-line">
            {c.providers.map((p) => (
              <li key={`${p.capability}-${p.provider}`} className="flex items-start justify-between gap-3 p-3">
                <div className="min-w-0">
                  <p className="font-medium">{humanize(p.capability)}</p>
                  <p className="truncate text-xs text-fg-subtle">{p.provider}</p>
                  {p.reason ? <p className="mt-1 text-xs text-fg-muted">{p.reason}</p> : null}
                </div>
                <div className="flex shrink-0 flex-col items-end gap-1">
                  <Badge tone={!p.available ? "neutral" : p.mode === "live" ? "violet" : "accent"}>
                    {p.available ? (p.mode === "live" ? "Live" : p.mode === "local" ? "Local" : "Disabled") : "Unavailable"}
                  </Badge>
                  {p.paid ? <span className="text-[10px] text-warning">paid</span> : null}
                </div>
              </li>
            ))}
          </ul>
          {c.notices.length > 0 ? (
            <ul className="space-y-1 text-xs text-fg-muted">
              {c.notices.map((n, i) => (
                <li key={i}>• {n}</li>
              ))}
            </ul>
          ) : null}
        </div>
      )}
    </Popover>
  );
}
