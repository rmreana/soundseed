"use client";
import { FileText } from "lucide-react";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import { EVALUATION_DISCLAIMER } from "@/types/api";
import { Badge } from "@/components/ui/Badge";
import { Card, SectionTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { formatDateTime, formatDuration, formatScore, humanize } from "@/lib/format";

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-5">
      <p className="text-xs text-fg-subtle">{label}</p>
      <p className="mt-1 font-display text-3xl font-semibold tabular-nums">{value}</p>
      {hint ? <p className="mt-1 text-xs text-fg-subtle">{hint}</p> : null}
    </Card>
  );
}

export function ReportPanel({ ws }: { ws: Workspace }) {
  const { data } = ws;
  const r = data.report?.report;
  if (!r) {
    return (
      <EmptyState icon={FileText} title="No report yet">
        {data.reportUnavailable ?? "The report appears after videos have been attempted."}
      </EmptyState>
    );
  }
  const conceptTitles = new Map(data.concepts?.concepts.map((c) => [c.id, c]) ?? []);
  const formatName = new Map(data.concepts?.formats.map((f) => [f.id, f.name]) ?? []);
  // The contract has no "not scored" value for diversity: without any evaluation the backend sends 0.
  // Showing "0" would read as a measured result, so it is shown as not scored instead.
  const anyEvaluated =
    data.videos.some((v) => !!v.evaluation) || r.recommended_testing_order.some((e) => e.overall_score != null);
  const diversityScored = anyEvaluated || r.diversity_score > 0;

  return (
    <div className="space-y-10">
      <SectionTitle
        eyebrow="Campaign report"
        title="What to test first"
        description={`Generated ${formatDateTime(data.report?.generated_at)}. All numbers below are measured from this campaign's own processing or are labeled heuristics.`}
      />

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        <Stat label="Concepts" value={String(r.concepts_total)} />
        <Stat label="Videos rendered" value={String(r.videos_ready)} />
        <Stat label="Videos failed" value={String(r.videos_failed)} />
        <Stat
          label="Diversity"
          value={diversityScored ? formatScore(r.diversity_score) : "—"}
          hint={diversityScored ? "heuristic, 0–100" : "not scored"}
        />
        <Stat label="Processing time" value={formatDuration(r.processing_seconds)} hint="sum of measured job durations" />
      </div>
      <p className="-mt-6 text-sm text-fg-muted">{r.diversity_explanation}</p>

      <section aria-labelledby="order-h">
        <h3 id="order-h" className="mb-3 text-xl font-semibold">
          Recommended testing order
        </h3>
        <Card>
          <ol className="divide-y divide-line">
            {[...r.recommended_testing_order]
              .sort((a, b) => a.test_priority - b.test_priority)
              .map((e) => {
                const concept = conceptTitles.get(e.concept_id);
                return (
                  <li key={e.concept_id} className="flex gap-4 p-4 sm:p-5">
                    <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-ink-3 font-display font-semibold text-accent">
                      {e.test_priority}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="font-semibold">{e.title}</p>
                        {concept ? <Badge>{formatName.get(concept.format_id) ?? humanize(concept.format_id)}</Badge> : null}
                        {e.rendered ? <Badge tone="success">Rendered</Badge> : <Badge tone="danger">Not rendered</Badge>}
                      </div>
                      <p className="mt-1 text-sm text-fg-muted">{e.reasoning}</p>
                    </div>
                    <div className="shrink-0 text-right">
                      {e.overall_score != null ? (
                        <>
                          <p className="font-display text-2xl font-semibold tabular-nums">{formatScore(e.overall_score)}</p>
                          <p className="text-[11px] text-fg-subtle">heuristic</p>
                        </>
                      ) : (
                        <p className="pt-1 text-xs text-fg-subtle">Not scored</p>
                      )}
                    </div>
                  </li>
                );
              })}
          </ol>
        </Card>
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        <section aria-labelledby="prov-h">
          <h3 id="prov-h" className="mb-3 text-xl font-semibold">
            Provider usage
          </h3>
          <Card className="p-5">
            {r.provider_usage.length === 0 ? (
              <p className="text-sm text-fg-muted">No external providers used. Everything ran on this machine.</p>
            ) : (
              <ul className="divide-y divide-line text-sm">
                {r.provider_usage.map((u, i) => (
                  <li key={i} className="flex flex-wrap items-baseline justify-between gap-2 py-2.5">
                    <span>
                      <span className="font-medium">{u.provider}</span>{" "}
                      <span className="text-fg-subtle">
                        · {humanize(u.capability)}
                        {u.model ? ` · ${u.model}` : ""}
                      </span>
                    </span>
                    <span className="text-xs text-fg-muted">
                      {Object.entries(u.units)
                        .map(([k, v]) => `${v} ${humanize(k).toLowerCase()}`)
                        .join(" · ")}
                      {u.paid
                        ? ` · ${u.estimated_cost_usd != null ? `est. $${u.estimated_cost_usd.toFixed(4)}` : "paid, cost not estimated"}`
                        : " · free"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </section>
        <section aria-labelledby="assume-h">
          <h3 id="assume-h" className="mb-3 text-xl font-semibold">
            Assumptions
          </h3>
          <Card className="p-5">
            {r.assumptions.length ? (
              <ul className="space-y-2 text-sm text-fg-muted">
                {r.assumptions.map((a, i) => (
                  <li key={i}>• {a}</li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-fg-subtle">None listed.</p>
            )}
          </Card>
        </section>
      </div>

      <p className="rounded-xl border border-line bg-ink-1 px-4 py-3 text-xs text-fg-subtle">
        {r.disclaimer || EVALUATION_DISCLAIMER}
      </p>
    </div>
  );
}
