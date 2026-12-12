"use client";
import { useState } from "react";
import { Clapperboard, Lightbulb, Pencil, RefreshCw, Sparkles, Users } from "lucide-react";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { ConceptOut } from "@/types/api";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, SectionTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { CopyButton } from "@/components/ui/CopyButton";
import { audienceLabel, conceptModeLabel } from "@/lib/labels";
import { formatTime, humanize, PLATFORM_LABEL } from "@/lib/format";
import { isJobActive } from "@/lib/status";
import { ActiveJobLine, latestJobByTarget, StaleBadge, StoryboardTimeline } from "./conceptBits";
import { ConceptPalette } from "./PalettePicker";
import { ConceptEditDialog } from "./ConceptEditDialog";
import { useConceptActions } from "./useConceptActions";

export function StrategyPanel({ ws }: { ws: Workspace }) {
  const { data } = ws;
  const actions = useConceptActions(ws);
  const [editing, setEditing] = useState<ConceptOut | null>(null);
  const cs = data.concepts;
  const jobsByTarget = latestJobByTarget(data.jobs);
  const generating = data.jobs.some((j) => j.type === "GENERATE_CONCEPTS" && isJobActive(j));

  if (!cs || cs.concepts.length === 0) {
    return (
      <EmptyState
        icon={Lightbulb}
        title={generating ? "Writing concepts…" : "No concepts yet"}
        action={
          data.analysis && !generating ? (
            <Button variant="primary" onClick={() => void actions.generate(false)} loading={actions.pending === "generate"}>
              <Sparkles className="h-4 w-4" aria-hidden />
              Generate concepts
            </Button>
          ) : null
        }
      >
        {generating
          ? "Concepts appear here as soon as the backend finishes."
          : data.analysis
            ? "The analysis is ready. Generate concepts to get audience hypotheses and storyboards."
            : "Concepts are generated after the music analysis."}
      </EmptyState>
    );
  }

  const formatName = new Map(cs.formats.map((f) => [f.id, f.name]));
  const audience = new Map(cs.audiences.map((a) => [a.id, a]));
  const segment = new Map(data.segments.map((s) => [s.id, s]));
  const videoFor = new Map(data.videos.map((v) => [v.concept_id, v]));

  return (
    <div className="space-y-12">
      <section aria-labelledby="aud-h">
        <SectionTitle
          eyebrow="Audiences"
          title="Who this could reach"
          description="Hypotheses to test, derived from the song and your brief — not measured audience data."
        />
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {cs.audiences.map((a) => (
            <Card key={a.id} className="p-5">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-2">
                  <Users className="h-4 w-4 text-violet" aria-hidden />
                  <h3 className="font-sans text-base font-semibold tracking-normal">{a.label}</h3>
                </div>
              </div>
              <Badge tone={a.generation_mode === "DEMO_TEMPLATE" ? "neutral" : "violet"} className="mt-2">
                {audienceLabel(a)}
              </Badge>
              <p className="mt-3 text-sm text-fg-muted">{a.rationale}</p>
              <dl className="mt-3 space-y-2 text-xs">
                <div>
                  <dt className="text-fg-subtle">Interests</dt>
                  <dd className="mt-0.5 text-fg-muted">{a.interests.join(" · ")}</dd>
                </div>
                <div>
                  <dt className="text-fg-subtle">Motivations</dt>
                  <dd className="mt-0.5 text-fg-muted">{a.emotional_motivations.join(" · ")}</dd>
                </div>
                <div>
                  <dt className="text-fg-subtle">Platforms</dt>
                  <dd className="mt-0.5 text-fg-muted">{a.recommended_platforms.map((p) => PLATFORM_LABEL[p] ?? p).join(" · ")}</dd>
                </div>
              </dl>
            </Card>
          ))}
        </div>
      </section>

      <section aria-labelledby="concepts-h">
        <SectionTitle
          eyebrow="Concepts"
          title="Creative concepts"
          actions={
            <>
              <Button variant="outline" onClick={() => void actions.renderAll()} loading={actions.pending === "renderAll"}>
                <Clapperboard className="h-4 w-4" aria-hidden />
                Render all missing
              </Button>
            </>
          }
        />
        <div className="grid gap-6 xl:grid-cols-2">
          {cs.concepts.map((c) => {
            const job = jobsByTarget.get(c.id);
            const busy = !!job && isJobActive(job);
            const aud = audience.get(c.audience_id);
            const seg = segment.get(c.segment_id);
            const video = videoFor.get(c.id);
            return (
              <Card key={c.id} className="flex flex-col p-6">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone="accent">{formatName.get(c.format_id) ?? humanize(c.format_id)}</Badge>
                  <Badge tone={c.generation_mode === "LLM" ? "violet" : "neutral"}>{conceptModeLabel(c.generation_mode)}</Badge>
                  <Badge>{PLATFORM_LABEL[c.recommended_platform] ?? c.recommended_platform}</Badge>
                  {c.stale_video && video ? <StaleBadge /> : null}
                  <span className="ml-auto text-xs text-fg-subtle">v{c.version}</span>
                </div>
                <h3 className="mt-4 text-2xl font-semibold">{c.title}</h3>
                <p className="mt-2 text-lg text-accent">“{c.opening_hook}”</p>
                <p className="mt-1 text-xs text-fg-subtle">
                  {aud ? `For: ${aud.label}` : null}
                  {seg ? ` · Excerpt ${humanize(seg.segment_type)} ${formatTime(seg.start_s)}–${formatTime(seg.end_s)}` : null}
                </p>

                <div className="mt-5">
                  <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Why this works</h4>
                  <p className="mt-1 text-sm whitespace-pre-line text-fg-muted">{c.justification}</p>
                </div>
                <div className="mt-4">
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Palette</h4>
                    <button
                      type="button"
                      className="text-xs text-fg-subtle underline-offset-4 hover:text-fg hover:underline disabled:opacity-50"
                      onClick={() => setEditing(c)}
                      disabled={busy}
                    >
                      Pick your own colours
                    </button>
                  </div>
                  <ConceptPalette concept={c} disabled={busy} onChanged={() => void ws.refresh()} />
                </div>
                <div className="mt-4">
                  <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Visual direction</h4>
                  <p className="mt-1 text-sm whitespace-pre-line text-fg-muted">{c.visual_direction}</p>
                </div>

                <div className="mt-5">
                  <h4 className="mb-2 text-xs font-semibold tracking-wide text-fg-subtle uppercase">
                    Storyboard · {c.scenes.length} scenes
                  </h4>
                  <StoryboardTimeline scenes={c.scenes} />
                </div>

                <div className="mt-5 rounded-xl border border-line bg-ink-0/50 p-4">
                  <div className="flex items-center justify-between">
                    <h4 className="text-xs font-semibold tracking-wide text-fg-subtle uppercase">Caption</h4>
                    <CopyButton text={`${c.caption}\n\n${c.hashtags.join(" ")}`} label="caption and hashtags" />
                  </div>
                  <p className="mt-1 text-sm whitespace-pre-line">{c.caption}</p>
                  <p className="mt-2 text-sm text-violet">{c.hashtags.join(" ")}</p>
                </div>

                <div className="mt-5 space-y-3">
                  <ActiveJobLine job={job} />
                  {c.stale_video && video && !busy ? (
                    // Same wording as the Studio tab's stale-video callout.
                    <p className="rounded-xl border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-fg-muted" data-stale-callout>
                      <span className="font-medium text-warning">Out of date.</span> The concept or its excerpt changed
                      after this video was rendered. Re-render to apply the change.
                    </p>
                  ) : null}
                  {job?.status === "FAILED" && job.error_message ? (
                    <p className="rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-fg-muted">
                      Last job failed: {job.error_message}
                    </p>
                  ) : null}
                  <div className="flex flex-wrap gap-2">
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
                      <RefreshCw className="h-3.5 w-3.5" aria-hidden />
                      Regenerate
                    </Button>
                    <Button
                      size="sm"
                      variant={!video || c.stale_video ? "primary" : "outline"}
                      onClick={() => void actions.render(c.id)}
                      loading={actions.pending === `render:${c.id}`}
                      disabled={busy}
                    >
                      <Clapperboard className="h-3.5 w-3.5" aria-hidden />
                      {video ? "Re-render" : "Render"}
                    </Button>
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      </section>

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
