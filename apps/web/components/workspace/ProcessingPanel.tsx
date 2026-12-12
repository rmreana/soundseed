"use client";
import { useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  AudioWaveform,
  Check,
  Clapperboard,
  Lightbulb,
  Loader2,
  Play,
  RotateCcw,
  Square,
  Upload,
} from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { JobOut } from "@/types/api";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card } from "@/components/ui/Card";
import { Progress } from "@/components/ui/Progress";
import { EmptyState } from "@/components/ui/EmptyState";
import { useToast } from "@/components/ui/Toast";
import { cn } from "@/lib/cn";
import { formatDateTime, formatDuration } from "@/lib/format";
import { deriveSteps, isJobActive, JOB_TYPE_LABEL, jobTone, PIPELINE_STEPS, type StepState } from "@/lib/status";
import { checkAudioFile, DEFAULT_MAX_UPLOAD_MB } from "@/lib/validation";
import { useCapabilities } from "@/components/CapabilitiesProvider";

type TabKey = "processing" | "music" | "strategy" | "studio" | "report";

function seconds(a?: string | null, b?: string | null): number | null {
  if (!a || !b) return null;
  const d = (new Date(b).getTime() - new Date(a).getTime()) / 1000;
  return Number.isFinite(d) && d >= 0 ? d : null;
}

function Stepper({ steps }: { steps: StepState[] }) {
  return (
    <ol className="grid grid-cols-5 gap-2" aria-label="Pipeline progress">
      {PIPELINE_STEPS.map((s, i) => {
        const st = steps[i] ?? "pending";
        return (
          <li key={s.key} className="min-w-0">
            <div
              className={cn(
                "h-1.5 rounded-full",
                st === "done" && "bg-accent",
                st === "active" && "animate-pulse-soft bg-violet",
                st === "failed" && "bg-danger",
                st === "warning" && "bg-warning",
                st === "pending" && "bg-ink-3",
                st === "skipped" && "border border-dashed border-line-strong bg-transparent",
              )}
            />
            {/* Phones: no icon and a smaller label so all five names fit; the bar color carries the state. */}
            <div className="mt-2 flex items-start gap-1.5 text-[10px] leading-tight sm:items-center sm:text-xs">
              {st === "done" ? (
                <Check className="hidden h-3.5 w-3.5 shrink-0 text-accent sm:block" aria-hidden />
              ) : st === "active" ? (
                <Loader2 className="hidden h-3.5 w-3.5 shrink-0 animate-spin text-violet sm:block" aria-hidden />
              ) : st === "failed" || st === "warning" ? (
                <AlertTriangle className={cn("hidden h-3.5 w-3.5 shrink-0 sm:block", st === "failed" ? "text-danger" : "text-warning")} aria-hidden />
              ) : null}
              <span
                className={cn(
                  "min-w-0 break-words sm:truncate",
                  st === "pending" || st === "skipped" ? "text-fg-subtle" : "text-fg",
                  st === "failed" && "text-danger",
                )}
              >
                {s.label}
                {st === "skipped" ? (
                  <span className="block sm:inline">
                    <span className="hidden sm:inline"> · </span>unavailable
                  </span>
                ) : null}
              </span>
              <span className="sr-only">
                {" "}
                — {st === "done" ? "complete" : st === "active" ? "in progress" : st === "failed" ? "failed" : st === "warning" ? "partially complete" : st === "skipped" ? "not available on this machine" : "not started"}
              </span>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function JobRow({
  job,
  child,
  targetName,
  onRetry,
  onCancel,
  pending,
}: {
  job: JobOut;
  child: boolean;
  targetName?: string;
  onRetry: (j: JobOut) => void;
  onCancel: (j: JobOut) => void;
  pending: boolean;
}) {
  const active = isJobActive(job);
  const dur = seconds(job.started_at, job.finished_at);
  return (
    <li className={cn("p-4", child && "pl-8 sm:pl-12")}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">
            {JOB_TYPE_LABEL[job.type] ?? job.type}
            {targetName ? <span className="font-normal text-fg-muted"> · {targetName}</span> : null}
          </p>
          <p className="mt-0.5 text-xs text-fg-subtle">
            {job.stage ? <span className="text-fg-muted">{job.stage}</span> : null}
            {job.stage ? " · " : ""}
            Attempt {job.attempt}/{job.max_attempts}
            {" · "}
            {job.finished_at ? `finished ${formatDateTime(job.finished_at)}` : `created ${formatDateTime(job.created_at)}`}
            {dur != null ? ` · ${formatDuration(dur)}` : ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={jobTone(job.status)} dot={job.status === "RUNNING"}>
            {job.status.charAt(0) + job.status.slice(1).toLowerCase()}
          </Badge>
          {active ? (
            <Button size="sm" variant="ghost" onClick={() => onCancel(job)} disabled={pending} aria-label={`Cancel ${JOB_TYPE_LABEL[job.type]}`}>
              <Square className="h-3.5 w-3.5" aria-hidden />
              Cancel
            </Button>
          ) : null}
          {job.status === "FAILED" || job.status === "CANCELED" ? (
            <Button size="sm" variant="outline" onClick={() => onRetry(job)} loading={pending} aria-label={`Retry ${JOB_TYPE_LABEL[job.type]}`}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden />
              Retry
            </Button>
          ) : null}
        </div>
      </div>
      {active ? (
        <div className="mt-3 flex items-center gap-3">
          <Progress value={job.progress} label={`${JOB_TYPE_LABEL[job.type]} progress`} tone="violet" />
          <span className="w-10 text-right text-xs text-fg-subtle tabular-nums">{Math.round(job.progress * 100)}%</span>
        </div>
      ) : null}
      {job.status === "FAILED" && job.error_message ? (
        <p className="mt-3 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm break-words text-fg-muted">
          {job.error_message}
          {job.retryable ? <span className="text-fg-subtle"> (retryable)</span> : null}
        </p>
      ) : null}
    </li>
  );
}

export function ProcessingPanel({ ws, onOpenTab }: { ws: Workspace; onOpenTab: (t: TabKey) => void }) {
  const { data, busy } = ws;
  const c = data.campaign!;
  const toast = useToast();
  const { capabilities } = useCapabilities();
  const [pendingJob, setPendingJob] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [upload, setUpload] = useState<number | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const latestFailed = data.jobs.find((j) => j.status === "FAILED" && j.type !== "RUN_PIPELINE") ?? null;
  const evaluationAvailable =
    data.videos.some((v) => !!v.evaluation) ||
    (capabilities ? capabilities.providers.some((p) => p.capability === "evaluation" && p.available) : undefined);
  const steps = deriveSteps(c.status, latestFailed?.type, { evaluationAvailable });
  const conceptTitle = new Map(data.concepts?.concepts.map((x) => [x.id, x.title]) ?? []);

  const topLevel = data.jobs.filter((j) => !j.parent_job_id || !data.jobs.some((p) => p.id === j.parent_job_id));
  const childrenOf = (id: string) => data.jobs.filter((j) => j.parent_job_id === id);

  const act = async (fn: () => Promise<JobOut>, okMsg: string, id: string) => {
    setPendingJob(id);
    try {
      const job = await fn();
      ws.trackJob(job);
      toast.success(okMsg);
      await ws.refresh();
    } catch (e) {
      toast.error("Action failed", e instanceof ApiError ? e.message : undefined);
    } finally {
      setPendingJob(null);
    }
  };

  const run = async (force = false) => {
    setStarting(true);
    try {
      const job = await api.runPipeline(c.id, { force });
      ws.trackJob(job);
      await ws.refresh();
    } catch (e) {
      toast.error("Couldn't start the pipeline", e instanceof ApiError ? e.message : undefined);
    } finally {
      setStarting(false);
    }
  };

  const uploadTrack = async (file: File | undefined) => {
    if (!file) return;
    const problem = checkAudioFile(file, capabilities?.limits.max_upload_size_mb ?? DEFAULT_MAX_UPLOAD_MB);
    if (problem) {
      toast.error("Can't use this file", problem);
      return;
    }
    setUpload(0);
    try {
      await api.uploadTrack(c.id, file, { onProgress: setUpload });
      toast.success("Track uploaded");
      await ws.refresh();
    } catch (e) {
      toast.error("Upload failed", e instanceof ApiError ? e.message : undefined);
    } finally {
      setUpload(null);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const analysis = data.analysis?.result;
  const readyVideos = data.videos.filter((v) => v.status === "READY").length;
  const failedVideos = data.videos.filter((v) => v.status === "FAILED").length;

  return (
    <div className="space-y-8">
      <Card className="p-6">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold">Pipeline</h2>
            <p className="text-sm text-fg-muted">
              {busy ? "Working — progress below comes straight from the backend." : "Idle."}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {!c.has_track ? (
              <>
                <Button variant="primary" onClick={() => fileRef.current?.click()} loading={upload !== null}>
                  <Upload className="h-4 w-4" aria-hidden />
                  Upload track
                </Button>
                <input
                  ref={fileRef}
                  type="file"
                  accept=".mp3,.wav,.m4a,audio/mpeg,audio/wav,audio/mp4"
                  className="sr-only"
                  tabIndex={-1}
                  aria-hidden
                  onChange={(e) => void uploadTrack(e.target.files?.[0])}
                />
              </>
            ) : !busy && c.status !== "COMPLETED" ? (
              <Button variant="primary" onClick={() => void run(false)} loading={starting}>
                <Play className="h-4 w-4" aria-hidden />
                {c.status === "TRACK_UPLOADED" || c.status === "DRAFT" ? "Start pipeline" : "Run remaining steps"}
              </Button>
            ) : null}
          </div>
        </div>
        <Stepper steps={steps} />
        {upload !== null ? <Progress className="mt-4" value={upload} label="Track upload progress" /> : null}
      </Card>

      <div className="grid gap-4 sm:grid-cols-3">
        <ResultTile
          icon={AudioWaveform}
          title="Music analysis"
          ready={!!analysis}
          onOpen={() => onOpenTab("music")}
          body={
            analysis
              ? `${Math.round(analysis.bpm)} BPM · ${analysis.energy_level} energy · ${data.segments.length} excerpts`
              : "Not available yet"
          }
        />
        <ResultTile
          icon={Lightbulb}
          title="Creative concepts"
          ready={!!data.concepts?.concepts.length}
          onOpen={() => onOpenTab("strategy")}
          body={
            data.concepts?.concepts.length
              ? `${data.concepts.concepts.length} concepts · ${data.concepts.audiences.length} audience hypotheses`
              : "Not available yet"
          }
        />
        <ResultTile
          icon={Clapperboard}
          title="Videos"
          ready={readyVideos > 0}
          onOpen={() => onOpenTab("studio")}
          body={
            data.videos.length
              ? `${readyVideos} ready${failedVideos ? ` · ${failedVideos} failed` : ""}`
              : "Not available yet"
          }
        />
      </div>

      <section aria-labelledby="jobs-h">
        <h2 id="jobs-h" className="mb-3 text-xl font-semibold">
          Jobs
        </h2>
        {data.jobs.length === 0 ? (
          <EmptyState icon={Play} title="No jobs yet">
            {c.has_track ? "Start the pipeline to analyze the track." : "Upload a track to begin."}
          </EmptyState>
        ) : (
          <Card>
            <ul className="divide-y divide-line" aria-live="polite">
              {topLevel.map((j) => (
                <JobGroup
                  key={j.id}
                  job={j}
                  childJobs={childrenOf(j.id)}
                  conceptTitle={conceptTitle}
                  pendingJob={pendingJob}
                  onRetry={(job) => void act(() => api.retryJob(job.id), "Retry queued", job.id)}
                  onCancel={(job) => void act(() => api.cancelJob(job.id), "Cancel requested", job.id)}
                />
              ))}
            </ul>
          </Card>
        )}
      </section>
    </div>
  );
}

function JobGroup({
  job,
  childJobs,
  conceptTitle,
  pendingJob,
  onRetry,
  onCancel,
}: {
  job: JobOut;
  childJobs: JobOut[];
  conceptTitle: Map<string, string>;
  pendingJob: string | null;
  onRetry: (j: JobOut) => void;
  onCancel: (j: JobOut) => void;
}) {
  return (
    <>
      <JobRow
        job={job}
        child={false}
        targetName={job.target_id ? conceptTitle.get(job.target_id) : undefined}
        onRetry={onRetry}
        onCancel={onCancel}
        pending={pendingJob === job.id}
      />
      {childJobs.map((cj) => (
        <JobRow
          key={cj.id}
          job={cj}
          child
          targetName={cj.target_id ? conceptTitle.get(cj.target_id) : undefined}
          onRetry={onRetry}
          onCancel={onCancel}
          pending={pendingJob === cj.id}
        />
      ))}
    </>
  );
}

function ResultTile({
  icon: Icon,
  title,
  body,
  ready,
  onOpen,
}: {
  icon: typeof AudioWaveform;
  title: string;
  body: string;
  ready: boolean;
  onOpen: () => void;
}) {
  return (
    <Card className={cn("flex flex-col p-5", !ready && "opacity-60")}>
      <div className="flex items-center gap-2">
        <Icon className={cn("h-4 w-4", ready ? "text-accent" : "text-fg-subtle")} aria-hidden />
        <h3 className="font-sans text-sm font-semibold tracking-normal">{title}</h3>
      </div>
      <p className="mt-2 flex-1 text-sm text-fg-muted">{body}</p>
      {ready ? (
        <button type="button" onClick={onOpen} className="mt-3 inline-flex items-center gap-1 self-start text-sm text-accent hover:underline">
          Open <ArrowRight className="h-3.5 w-3.5" aria-hidden />
        </button>
      ) : null}
    </Card>
  );
}
