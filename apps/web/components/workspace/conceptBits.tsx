"use client";
import { Badge } from "@/components/ui/Badge";
import { Progress } from "@/components/ui/Progress";
import { formatTime, humanize } from "@/lib/format";
import { JOB_TYPE_LABEL, isJobActive } from "@/lib/status";
import type { JobOut, StoryboardScene } from "@/types/api";

const HEX = /^#[0-9a-fA-F]{6}$/;

/** Palette swatches; only contract-valid hex colors are ever placed into a style attribute. */
export function Palette({ colors }: { colors: string[] }) {
  const valid = colors.filter((c) => HEX.test(c));
  return (
    <div className="flex items-center gap-1.5" aria-label={`Palette: ${valid.join(", ")}`} role="img">
      {valid.map((c, i) => (
        <span key={`${c}-${i}`} className="h-6 w-6 rounded-full border border-white/15" style={{ backgroundColor: c }} title={c} />
      ))}
    </div>
  );
}

/** Storyboard timeline: proportional scene blocks + a detail list (times relative to excerpt start). */
export function StoryboardTimeline({ scenes }: { scenes: StoryboardScene[] }) {
  const total = scenes.length ? Math.max(scenes[scenes.length - 1]!.end_s, 0.001) : 1;
  return (
    <div>
      <div className="flex h-9 overflow-hidden rounded-lg border border-line" aria-hidden>
        {scenes.map((s, i) => (
          <div
            key={s.index}
            className={"flex min-w-0 items-center justify-center border-r border-line text-[10px] text-fg-subtle last:border-r-0 " + (i % 2 ? "bg-ink-2" : "bg-ink-3")}
            style={{ width: `${((s.end_s - s.start_s) / total) * 100}%` }}
            title={`Scene ${i + 1}`}
          >
            {i + 1}
          </div>
        ))}
      </div>
      <ol className="mt-3 space-y-2">
        {scenes.map((s, i) => (
          <li key={s.index} className="grid grid-cols-[4.5rem_1fr] gap-3 text-sm">
            <span className="pt-0.5 font-mono text-xs text-fg-subtle tabular-nums">
              {formatTime(s.start_s, true)}–{formatTime(s.end_s, true)}
            </span>
            <div className="min-w-0">
              <p className="text-fg-muted">
                <span className="text-fg">Scene {i + 1}.</span> {s.description}
              </p>
              <div className="mt-1 flex flex-wrap gap-1.5">
                {s.on_screen_text ? (
                  <span className="rounded-md bg-accent-soft px-2 py-0.5 text-xs whitespace-pre-line text-accent">
                    “{s.on_screen_text}”
                  </span>
                ) : null}
                <span className="text-[11px] text-fg-subtle">
                  {humanize(s.motion)} · {humanize(s.transition_in)}
                </span>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

export function ActiveJobLine({ job }: { job: JobOut | undefined }) {
  if (!job || !isJobActive(job)) return null;
  return (
    <div className="space-y-1.5 rounded-xl border border-violet/30 bg-violet-soft p-3" aria-live="polite">
      <div className="flex items-center justify-between gap-2 text-xs">
        <span className="text-violet">
          {JOB_TYPE_LABEL[job.type]} · {job.stage ?? (job.status === "QUEUED" ? "queued" : "running")}
        </span>
        <span className="text-fg-subtle tabular-nums">{Math.round(job.progress * 100)}%</span>
      </div>
      <Progress value={job.progress} label={`${JOB_TYPE_LABEL[job.type]} progress`} tone="violet" />
    </div>
  );
}

export function StaleBadge() {
  return (
    <Badge tone="warning" title="The concept changed since its latest video was rendered">
      Video out of date
    </Badge>
  );
}

/** Latest job per target concept (jobs list is newest first). */
export function latestJobByTarget(jobs: JobOut[]): Map<string, JobOut> {
  const m = new Map<string, JobOut>();
  for (const j of jobs) {
    if (j.target_id && !m.has(j.target_id)) m.set(j.target_id, j);
  }
  return m;
}
