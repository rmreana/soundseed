import type { CampaignStatus, JobOut, JobStatus, JobType } from "@/types/api";

export const TERMINAL_JOB_STATUSES: ReadonlySet<JobStatus> = new Set(["SUCCEEDED", "FAILED", "CANCELED"]);
export const isJobActive = (j: Pick<JobOut, "status">) => j.status === "QUEUED" || j.status === "RUNNING";
export const isJobTerminal = (j: Pick<JobOut, "status">) => TERMINAL_JOB_STATUSES.has(j.status);

const IN_PROGRESS: ReadonlySet<CampaignStatus> = new Set([
  "ANALYZING",
  "GENERATING_CONCEPTS",
  "GENERATING_ASSETS",
  "RENDERING",
  "EVALUATING",
]);
export const isCampaignBusy = (s: CampaignStatus) => IN_PROGRESS.has(s);

export type Tone = "neutral" | "active" | "success" | "warning" | "danger";

export const CAMPAIGN_STATUS_LABEL: Record<CampaignStatus, string> = {
  DRAFT: "Draft",
  TRACK_UPLOADED: "Track uploaded",
  ANALYZING: "Analyzing",
  ANALYSIS_COMPLETE: "Analysis complete",
  GENERATING_CONCEPTS: "Writing concepts",
  CONCEPTS_READY: "Concepts ready",
  GENERATING_ASSETS: "Preparing visuals",
  RENDERING: "Rendering",
  EVALUATING: "Evaluating",
  COMPLETED: "Completed",
  PARTIALLY_COMPLETED: "Partially completed",
  FAILED: "Failed",
};

export function campaignTone(s: CampaignStatus): Tone {
  if (s === "COMPLETED") return "success";
  if (s === "PARTIALLY_COMPLETED") return "warning";
  if (s === "FAILED") return "danger";
  if (IN_PROGRESS.has(s)) return "active";
  return "neutral";
}

export const JOB_TYPE_LABEL: Record<JobType, string> = {
  ANALYZE: "Music analysis",
  GENERATE_CONCEPTS: "Creative concepts",
  REGENERATE_CONCEPT: "Regenerate concept",
  RENDER_VIDEO: "Render video",
  RUN_PIPELINE: "Full campaign pipeline",
};

export function jobTone(s: JobStatus): Tone {
  if (s === "SUCCEEDED") return "success";
  if (s === "FAILED") return "danger";
  if (s === "CANCELED") return "warning";
  if (s === "RUNNING") return "active";
  return "neutral";
}

export const PIPELINE_STEPS = [
  { key: "upload", label: "Upload" },
  { key: "analyze", label: "Analysis" },
  { key: "concepts", label: "Concepts" },
  { key: "render", label: "Videos" },
  { key: "evaluate", label: "Evaluation" },
] as const;

export type StepState = "done" | "active" | "pending" | "failed" | "warning" | "skipped";

/**
 * Derive the pipeline stepper purely from the campaign status reported by the backend
 * (plus the most recent failed job, to locate a failure). Nothing is advanced client-side.
 */
export function deriveSteps(
  status: CampaignStatus,
  failedJobType?: JobType | null,
  opts: { evaluationAvailable?: boolean } = {},
): StepState[] {
  const steps = deriveRawSteps(status, failedJobType);
  // When no evaluation engine is installed the last step never runs: say so instead of showing it as done.
  if (opts.evaluationAvailable === false && steps[4] === "done") steps[4] = "skipped";
  return steps;
}

function deriveRawSteps(status: CampaignStatus, failedJobType?: JobType | null): StepState[] {
  const n = PIPELINE_STEPS.length;
  const fill = (doneUntil: number, current: StepState | null): StepState[] =>
    Array.from({ length: n }, (_, i) => (i < doneUntil ? "done" : i === doneUntil && current ? current : "pending"));
  switch (status) {
    case "DRAFT":
      return fill(0, "active");
    case "TRACK_UPLOADED":
      return fill(1, null);
    case "ANALYZING":
      return fill(1, "active");
    case "ANALYSIS_COMPLETE":
      return fill(2, null);
    case "GENERATING_CONCEPTS":
      return fill(2, "active");
    case "CONCEPTS_READY":
      return fill(3, null);
    case "GENERATING_ASSETS":
    case "RENDERING":
      return fill(3, "active");
    case "EVALUATING":
      return fill(4, "active");
    case "COMPLETED":
      return fill(n, null);
    case "PARTIALLY_COMPLETED":
      return [...fill(3, null).slice(0, 3), "warning", "done"];
    case "FAILED": {
      const at =
        failedJobType === "ANALYZE"
          ? 1
          : failedJobType === "GENERATE_CONCEPTS" || failedJobType === "REGENERATE_CONCEPT"
            ? 2
            : failedJobType === "RENDER_VIDEO"
              ? 3
              : null;
      if (at === null) return fill(1, null);
      return fill(at, "failed");
    }
  }
}
