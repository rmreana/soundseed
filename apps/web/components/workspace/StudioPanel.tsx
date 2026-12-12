"use client";
import { useRef, useState } from "react";
import {
  AlertTriangle,
  Gauge,
  ImagePlus,
  Play,
  Clapperboard,
  Columns2,
  Download,
  ExternalLink,
  Film,
  Pencil,
  RefreshCw,
  RotateCcw,
  Sparkles,
  X,
} from "lucide-react";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { AudienceHypothesis, ConceptOut, ContentEvaluation, JobOut, VideoOut } from "@/types/api";
import { EVALUATION_DISCLAIMER } from "@/types/api";
import { Button, buttonClasses } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, SectionTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { CopyButton } from "@/components/ui/CopyButton";
import { cn } from "@/lib/cn";
import { formatBytes, formatDuration, humanize } from "@/lib/format";
import { audienceLabel, conceptModeLabel, generationMethodBadge, sourceLabel } from "@/lib/labels";
import { isJobActive } from "@/lib/status";
import { resolveMediaUrl, safeExternalUrl } from "@/lib/urls";
import { ActiveJobLine, latestJobByTarget } from "./conceptBits";
import { ConceptEditDialog } from "./ConceptEditDialog";
import { useConceptActions } from "./useConceptActions";
import { useCapabilities } from "@/components/CapabilitiesProvider";

interface Entry {
  concept: ConceptOut;
  video: VideoOut | null;
  audience: AudienceHypothesis | undefined;
  formatName: string;
  job: JobOut | undefined;
}

function scoreTone(score: number) {
  return score >= 70 ? "text-accent" : score >= 45 ? "text-fg" : "text-warning";
}

function Player({
  video,
  title,
  large,
  canceled,
}: {
  video: VideoOut | null;
  title: string;
  large?: boolean;
  canceled?: boolean;
}) {
  const src = video?.status === "READY" ? resolveMediaUrl(video.stream_url) : null;
  const poster = resolveMediaUrl(video?.thumbnail_url) ?? undefined;
  return (
    <div
      className={cn(
        "relative mx-auto aspect-[9/16] w-full overflow-hidden rounded-2xl border border-line bg-ink-0",
        large ? "max-w-[22rem]" : "max-w-[20rem]",
      )}
    >
      {src ? (
        <video
          src={src}
          poster={poster}
          controls
          playsInline
          preload="metadata"
          crossOrigin="anonymous"
          aria-label={`Video: ${title}`}
          className="h-full w-full object-cover"
        />
      ) : (
        <div className="grid h-full w-full place-items-center bg-gradient-to-b from-ink-2 to-ink-0 p-6 text-center">
          {video?.status === "FAILED" ? (
            <div>
              <AlertTriangle className={cn("mx-auto h-8 w-8", canceled ? "text-warning" : "text-danger")} aria-hidden />
              <p className="mt-2 text-sm text-fg-muted">{canceled ? "Render canceled" : "Render failed"}</p>
            </div>
          ) : video?.status === "PENDING" || video?.status === "RENDERING" ? (
            <div>
              <Film className="mx-auto h-8 w-8 animate-pulse-soft text-violet" aria-hidden />
              <p className="mt-2 text-sm text-fg-muted">{video.status === "PENDING" ? "Queued" : "Rendering…"}</p>
            </div>
          ) : (
            <div>
              <Clapperboard className="mx-auto h-8 w-8 text-fg-subtle" aria-hidden />
              <p className="mt-2 text-sm text-fg-subtle">Not rendered yet</p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const pctScore = (n: number) => Math.round(Math.min(100, Math.max(0, Number.isFinite(n) ? n : 0)));

function EvaluationPanel({ ev, compact }: { ev: ContentEvaluation; compact?: boolean }) {
  const overall = pctScore(ev.overall_score);
  return (
    <div className="rounded-xl border border-line bg-ink-0/50 p-4">
      <div className="flex items-center gap-4">
        <div
          className="relative grid h-16 w-16 shrink-0 place-items-center rounded-full"
          style={{ background: `conic-gradient(var(--color-violet) ${overall * 3.6}deg, var(--color-ink-3) 0deg)` }}
          aria-hidden
        >
          <div className="grid h-[3.25rem] w-[3.25rem] place-items-center rounded-full bg-ink-1">
            <span className={cn("font-display text-xl font-semibold tabular-nums", scoreTone(overall))}>{overall}</span>
          </div>
        </div>
        <div className="min-w-0">
          <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Creative-quality review</h4>
          <p className="text-sm text-fg-muted">
            <span className="sr-only">Overall {overall} out of 100. </span>
            {ev.mode === "ai_assisted" ? "AI-assisted heuristic" : "Heuristic"} estimate · 0–100
          </p>
        </div>
      </div>
      <ul className="mt-4 space-y-2.5">
        {ev.dimensions.map((d) => (
          <li key={d.dimension}>
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="min-w-0 truncate text-fg-muted" title={d.explanation}>
                {d.label}
              </span>
              <span className="shrink-0 text-fg-subtle tabular-nums">
                {pctScore(d.score)} · {d.method === "deterministic" ? "measured" : d.method === "ai_assisted" ? "AI-assisted" : "heuristic"}
              </span>
            </div>
            <div className="mt-1 h-1 overflow-hidden rounded-full bg-ink-3" aria-hidden>
              <div className="h-full rounded-full bg-violet" style={{ width: `${pctScore(d.score)}%` }} />
            </div>
          </li>
        ))}
      </ul>
      {!compact ? (
        <details className="group mt-4 border-t border-line pt-3">
          <summary className="cursor-pointer text-xs font-semibold text-fg-muted hover:text-fg">
            Strengths, weaknesses &amp; recommendations
          </summary>
          <div className="mt-3 space-y-3 text-sm">
            {ev.dimensions.some((d) => d.explanation) ? (
              <ul className="space-y-1 text-xs text-fg-subtle">
                {ev.dimensions.map((d) => (
                  <li key={d.dimension}>
                    <span className="text-fg-muted">{d.label}:</span> {d.explanation}
                  </li>
                ))}
              </ul>
            ) : null}
            {(
              [
                ["Strengths", ev.strengths, "text-success"],
                ["Weaknesses", ev.weaknesses, "text-warning"],
                ["Recommendations", ev.recommendations, "text-violet"],
              ] as const
            ).map(([label, items, tone]) => (
              <div key={label}>
                <h5 className={cn("text-xs font-semibold", tone)}>{label}</h5>
                {items.length ? (
                  <ul className="mt-1 space-y-1 text-xs text-fg-muted">
                    {items.map((s, i) => (
                      <li key={i}>• {s}</li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-1 text-xs text-fg-subtle">None reported.</p>
                )}
              </div>
            ))}
          </div>
        </details>
      ) : null}
      <p className="mt-4 border-t border-line pt-3 text-[11px] text-fg-subtle">{ev.disclaimer || EVALUATION_DISCLAIMER}</p>
    </div>
  );
}

/** Shown when a READY video carries no evaluation (engine missing, or not evaluated yet). Never invents a score. */
function EvaluationUnavailable({ reason }: { reason: string }) {
  return (
    <div className="flex items-start gap-3 rounded-xl border border-dashed border-line-strong px-4 py-3">
      <Gauge className="mt-0.5 h-4 w-4 shrink-0 text-fg-subtle" aria-hidden />
      <div className="min-w-0">
        <p className="text-sm font-medium text-fg-muted">Evaluation not available</p>
        <p className="mt-0.5 text-xs text-fg-subtle">{reason}</p>
      </div>
    </div>
  );
}

function AssetsList({ video }: { video: VideoOut }) {
  if (!video.used_assets.length) return null;
  return (
    <details className="group rounded-xl border border-line px-4 py-3 text-sm">
      <summary className="cursor-pointer text-xs font-semibold tracking-wide text-fg-subtle uppercase">
        Visual sources & licenses ({video.used_assets.length})
      </summary>
      <ul className="mt-3 space-y-2 text-xs">
        {video.used_assets.map((u, i) => {
          const href = safeExternalUrl(u.source_url);
          return (
            <li key={i} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-fg">Scene {u.scene_index + 1}</span>
              <span className="text-fg-muted">
                {sourceLabel(u.source)} · {u.provider}
              </span>
              <span className="text-fg-subtle">{u.license}</span>
              {u.attribution ? <span className="text-fg-subtle">· {u.attribution}</span> : null}
              {href ? (
                <a
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  referrerPolicy="no-referrer"
                  className="inline-flex items-center gap-1 text-violet hover:underline"
                >
                  source <ExternalLink className="h-3 w-3" aria-hidden />
                </a>
              ) : null}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

/** Reason shown when a ready video has no evaluation; taken from real capability state only. */
function useEvaluationReason(): string {
  const { capabilities } = useCapabilities();
  const p = capabilities?.providers.find((x) => x.capability === "evaluation");
  if (p && !p.available) return p.reason || "No evaluation engine is available on this machine.";
  if (p?.available) return "This video has not been evaluated yet. Re-render it to run the review.";
  return "No creative-quality review was reported for this video.";
}

export function StudioPanel({ ws }: { ws: Workspace }) {
  const { data } = ws;
  const actions = useConceptActions(ws);
  const evaluationReason = useEvaluationReason();
  const [editing, setEditing] = useState<ConceptOut | null>(null);
  const [compare, setCompare] = useState(false);
  const [picked, setPicked] = useState<string[]>([]);
  const compareRef = useRef<HTMLDivElement>(null);

  const cs = data.concepts;
  if (!cs || cs.concepts.length === 0) {
    return (
      <EmptyState icon={Clapperboard} title="No videos yet">
        Videos are rendered from creative concepts. Follow progress in the Processing tab.
      </EmptyState>
    );
  }

  const jobsByTarget = latestJobByTarget(data.jobs);
  const formatName = new Map(cs.formats.map((f) => [f.id, f.name]));
  const audience = new Map(cs.audiences.map((a) => [a.id, a]));
  const videoFor = new Map(data.videos.map((v) => [v.concept_id, v]));
  const entries: Entry[] = cs.concepts.map((c) => ({
    concept: c,
    video: videoFor.get(c.id) ?? null,
    audience: audience.get(c.audience_id),
    formatName: formatName.get(c.format_id) ?? humanize(c.format_id),
    job: jobsByTarget.get(c.id),
  }));
  const comparable = entries.filter((e) => e.video?.status === "READY");
  const compared = picked.map((id) => entries.find((e) => e.concept.id === id)).filter((e): e is Entry => !!e);
  const anyActive = entries.some((e) => !!e.job && isJobActive(e.job));
  const staleCount = entries.filter((e) => e.video?.status === "READY" && e.concept.stale_video).length;
  const missingCount = entries.filter((e) => !e.video || e.video.status === "FAILED").length;
  const todo = staleCount + missingCount;
  // Newest user visual; a READY video rendered before it does not include it (derived from real timestamps).
  const newestAssetAt = data.assets.reduce((m, a) => Math.max(m, Date.parse(a.created_at) || 0), 0);

  const togglePick = (id: string) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p.slice(-1), id]));

  const playBoth = () => {
    const vids = Array.from(compareRef.current?.querySelectorAll("video") ?? []);
    vids.forEach((v, i) => {
      v.currentTime = 0;
      v.muted = i > 0; // one audio track at a time
      void v.play().catch(() => undefined);
    });
  };

  return (
    <div className="space-y-10">
      <SectionTitle
        eyebrow="Video studio"
        title="Your campaign, in 9:16"
        description="Every video is rendered on this machine. Labels show exactly how the visuals were made."
        actions={
          <>
            <Button
              variant={compare ? "primary" : "outline"}
              onClick={() => {
                setCompare((c) => !c);
                setPicked([]);
              }}
              disabled={comparable.length < 2}
              aria-pressed={compare}
            >
              <Columns2 className="h-4 w-4" aria-hidden />
              {compare ? "Exit compare" : "Compare"}
            </Button>
            <Button
              variant={staleCount ? "primary" : "outline"}
              onClick={() => void actions.renderAll()}
              loading={actions.pending === "renderAll"}
              disabled={todo === 0 || anyActive}
              title={todo === 0 ? "Every concept has an up-to-date video" : undefined}
            >
              <Clapperboard className="h-4 w-4" aria-hidden />
              {staleCount
                ? `Re-render ${todo} out of date`
                : missingCount
                  ? `Render ${missingCount} missing`
                  : "All videos up to date"}
            </Button>
          </>
        }
      />

      {compare ? (
        <Card className="p-5 sm:p-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-fg-muted">
              {compared.length < 2 ? `Pick ${2 - compared.length} more video${compared.length ? "" : "s"} below to compare side by side.` : "Side-by-side comparison"}
            </p>
            <div className="flex gap-2">
              {compared.length === 2 ? (
                <Button size="sm" variant="secondary" onClick={playBoth}>
                  <Play className="h-3.5 w-3.5" aria-hidden />
                  Play both from start
                </Button>
              ) : null}
              {compared.length ? (
                <Button size="sm" variant="ghost" onClick={() => setPicked([])}>
                  <X className="h-3.5 w-3.5" aria-hidden />
                  Clear
                </Button>
              ) : null}
            </div>
          </div>
          {compared.length === 2 ? (
            <div ref={compareRef} className="grid gap-6 md:grid-cols-2">
              {compared.map((e) => (
                <div key={e.concept.id} className="space-y-4">
                  <Player video={e.video} title={e.concept.title} large />
                  <div>
                    <h3 className="text-xl font-semibold break-words">{e.concept.title}</h3>
                    <p className="text-sm text-fg-muted">
                      {e.formatName} · {e.audience?.label ?? "—"}
                    </p>
                    <p className="mt-2 text-sm text-accent">“{e.concept.opening_hook}”</p>
                  </div>
                  {e.video?.evaluation ? (
                    <EvaluationPanel ev={e.video.evaluation} compact />
                  ) : (
                    <EvaluationUnavailable reason={evaluationReason} />
                  )}
                </div>
              ))}
            </div>
          ) : null}
        </Card>
      ) : null}

      {/* Centered wrap: 3 across on wide screens, 2 on tablets, 1 on phones; a last odd card is centered. */}
      <div className="flex flex-wrap justify-center gap-6 xl:gap-5">
        {entries.map((e) => {
          const { concept: c, video: v, job } = e;
          const busy = !!job && isJobActive(job);
          const method = v && v.status !== "FAILED" ? generationMethodBadge(v) : null;
          const download = v?.status === "READY" ? resolveMediaUrl(v.download_url) : null;
          const isPicked = picked.includes(c.id);
          const stale = v?.status === "READY" && c.stale_video;
          // A FAILED video whose latest render job was canceled by the user is a cancellation, not an error.
          const canceled = v?.status === "FAILED" && job?.type === "RENDER_VIDEO" && job.status === "CANCELED";
          const missingVisuals =
            v?.status === "READY" && !stale && newestAssetAt > (Date.parse(v.created_at) || Infinity);
          return (
            <article
              key={c.id}
              aria-labelledby={`v-${c.id}`}
              className={cn(
                "flex w-full min-w-0 flex-col gap-4 rounded-[var(--radius-card)] border bg-ink-1 p-4 transition-colors sm:p-5 md:w-[calc(50%-0.75rem)] xl:w-[calc(33.333%-0.84rem)]",
                isPicked ? "border-accent" : stale ? "border-warning/40" : "border-line",
              )}
            >
              <div className="relative">
                <Player video={v} title={c.title} canceled={canceled} />
                {stale ? (
                  <span className="pointer-events-none absolute top-3 left-1/2 -translate-x-1/2 rounded-full border border-warning/40 bg-ink-0/85 px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap text-warning backdrop-blur">
                    Out of date
                  </span>
                ) : null}
              </div>
              {compare && v?.status === "READY" ? (
                <label className="flex cursor-pointer items-center justify-center gap-2 rounded-xl border border-line py-2 text-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent">
                  <input type="checkbox" checked={isPicked} onChange={() => togglePick(c.id)} className="accent-[var(--color-accent)]" />
                  Compare this video
                </label>
              ) : null}

              <div>
                <div className="flex flex-wrap gap-1.5">
                  <Badge tone="accent">{e.formatName}</Badge>
                  {method ? (
                    <Badge tone={method.generative ? "violet" : "neutral"} title={v?.generation_summary ?? undefined}>
                      {method.label}
                    </Badge>
                  ) : null}
                  <Badge>{conceptModeLabel(c.generation_mode)} concept</Badge>
                </div>
                <h3 id={`v-${c.id}`} className="mt-3 text-xl font-semibold break-words">
                  {c.title}
                </h3>
                {e.audience ? (
                  <p className="mt-1 text-sm text-fg-muted">
                    {e.audience.label}{" "}
                    <span className="text-xs text-fg-subtle">({audienceLabel(e.audience)})</span>
                  </p>
                ) : null}
                {v?.generation_summary ? (
                  // Shown in full: it may carry a short provider warning (e.g. "AI images unavailable: …").
                  <p className="mt-1.5 text-xs whitespace-pre-line text-fg-muted [overflow-wrap:anywhere]" data-generation-summary>
                    {v.generation_summary}
                  </p>
                ) : null}
              </div>

              <ActiveJobLine job={job} />

              {(stale || missingVisuals) && !busy ? (
                <div
                  className={cn(
                    "flex flex-col items-start gap-2.5 rounded-xl border p-3 text-sm",
                    stale ? "border-warning/30 bg-warning/10" : "border-line bg-ink-0/50",
                  )}
                >
                  <p className="text-fg-muted">
                    {stale ? (
                      <>
                        <span className="font-medium text-warning">Out of date.</span> The concept or its excerpt
                        changed after this video was rendered.
                      </>
                    ) : (
                      <>
                        <ImagePlus className="mr-1 inline h-3.5 w-3.5 align-[-2px] text-fg-subtle" aria-hidden />
                        Visuals were added after this render.
                      </>
                    )}
                  </p>
                  <Button
                    size="sm"
                    variant={stale ? "primary" : "outline"}
                    onClick={() => void actions.render(c.id)}
                    loading={actions.pending === `render:${c.id}`}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden />
                    Re-render now
                  </Button>
                </div>
              ) : null}

              {v?.status === "FAILED" ? (
                <div
                  role={canceled ? undefined : "alert"}
                  className={cn(
                    "rounded-xl border p-3 text-sm",
                    canceled ? "border-warning/30 bg-warning/10" : "border-danger/30 bg-danger-soft",
                  )}
                >
                  <p className="font-medium">{canceled ? "This render was canceled." : "This render failed."}</p>
                  {!canceled ? (
                    <p className="mt-0.5 break-words text-fg-muted">{v.error_message || "No error details were reported."}</p>
                  ) : null}
                  <Button
                    size="sm"
                    variant="outline"
                    className="mt-3"
                    onClick={() => void actions.render(c.id)}
                    loading={actions.pending === `render:${c.id}`}
                    disabled={busy}
                  >
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                    {canceled ? "Render again" : "Retry render"}
                  </Button>
                </div>
              ) : null}

              <div className="rounded-xl border border-line bg-ink-0/50 p-3.5">
                <div className="flex items-center justify-between">
                  <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Caption</h4>
                  <CopyButton text={c.caption} label="caption" />
                </div>
                <p className="mt-1 text-sm break-words whitespace-pre-line">{c.caption}</p>
                <div className="mt-2 flex items-start justify-between gap-2">
                  <p className="min-w-0 text-sm break-words text-violet">{c.hashtags.join(" ")}</p>
                  <CopyButton text={c.hashtags.join(" ")} label="hashtags" />
                </div>
              </div>

              {v?.evaluation ? (
                <EvaluationPanel ev={v.evaluation} />
              ) : v?.status === "READY" ? (
                <EvaluationUnavailable reason={evaluationReason} />
              ) : null}
              {v ? <AssetsList video={v} /> : null}
              {v?.probe ? (
                <p className="text-[11px] text-fg-subtle">
                  {v.probe.width}×{v.probe.height} · {v.probe.fps.toFixed(0)} fps · {v.probe.duration_s.toFixed(1)} s ·{" "}
                  {formatBytes(v.probe.size_bytes)}
                  {v.render_seconds != null ? ` · rendered in ${formatDuration(v.render_seconds)}` : ""}
                </p>
              ) : null}

              <div className="mt-auto flex flex-wrap gap-2 pt-1">
                {download ? (
                  <a href={download} download className={buttonClasses("primary", "sm")} rel="noopener noreferrer">
                    <Download className="h-3.5 w-3.5" aria-hidden />
                    Download
                  </a>
                ) : null}
                <Button size="sm" variant="secondary" onClick={() => setEditing(c)} disabled={busy}>
                  <Pencil className="h-3.5 w-3.5" aria-hidden />
                  Edit
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void actions.regenerate(c.id)}
                  loading={actions.pending === `regen:${c.id}`}
                  disabled={busy}
                >
                  <Sparkles className="h-3.5 w-3.5" aria-hidden />
                  Regenerate
                </Button>
                {v?.status !== "FAILED" && !stale ? (
                  <Button
                    size="sm"
                    variant={!v ? "primary" : "ghost"}
                    onClick={() => void actions.render(c.id)}
                    loading={actions.pending === `render:${c.id}`}
                    disabled={busy}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden />
                    {v ? "Re-render" : "Render"}
                  </Button>
                ) : null}
              </div>
            </article>
          );
        })}
      </div>

      <ConceptEditDialog
        concept={editing}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          void ws.refresh();
        }}
      />
    </div>
  );
}
