"use client";
import { useCallback, useMemo, useState } from "react";
import { AudioWaveform, Info, Pause, Play, Plus, RotateCcw, Save, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { SegmentOut } from "@/types/api";
import { LIMITS } from "@/types/api";
import { resolveMediaUrl } from "@/lib/urls";
import { clamp, formatTime, humanize } from "@/lib/format";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, SectionTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useToast } from "@/components/ui/Toast";
import { cn } from "@/lib/cn";
import { DISTINCTIVENESS_HELP, SCORE_COMPONENT_HELP, SCORE_COMPONENT_LABEL, splitScoreComponents } from "@/lib/labels";
import { useSegmentPlayback } from "@/hooks/useSegmentPlayback";
import { excerptProgress, TRACK_PLAYBACK_ID, type PlaybackErrorKind } from "@/lib/segmentPlayback";
import { EnergyCurve, VocalBand, Waveform, type Region } from "./Waveform";
import { AffectMeters } from "./MusicInsights";

type Draft = { start: number; end: number };

function omitKey<T>(rec: Record<string, T>, key: string): Record<string, T> {
  const next = { ...rec };
  delete next[key];
  return next;
}

export function MusicPanel({ ws }: { ws: Workspace }) {
  const { data } = ws;
  const toast = useToast();
  const analysis = data.analysis?.result ?? null;
  const duration = analysis?.track.duration_s ?? data.track?.info.duration_s ?? 0;
  const audioSrc = resolveMediaUrl(data.track?.audio_url);

  const [picked, setSelected] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [toDelete, setToDelete] = useState<SegmentOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  // Waveform cursor (last click / seek) used when nothing is playing.
  const [cursor, setCursor] = useState<number | null>(null);
  const [reanalyzing, setReanalyzing] = useState(false);

  const segments = data.segments;

  const selected = picked && segments.some((s) => s.id === picked) ? picked : (segments[0]?.id ?? null);

  const regions: Region[] = useMemo(
    () =>
      segments.map((s) => {
        const d = drafts[s.id];
        return { id: s.id, start: d?.start ?? s.start_s, end: d?.end ?? s.end_s, label: s.segment_type, dirty: !!d };
      }),
    [segments, drafts],
  );

  const onPlaybackError = useCallback(
    (kind: PlaybackErrorKind) =>
      kind === "blocked"
        ? toast.error("Playback was blocked by the browser.", "Click play again to allow audio on this page.")
        : toast.error("Couldn't play the track audio.", "The audio file failed to load. Try reloading the page."),
    [toast],
  );
  const {
    bindAudio,
    ready: audioReady,
    state: pb,
    toggle: togglePlayback,
    toggleTrack,
    seek,
  } = useSegmentPlayback({ segments: regions, onError: onPlaybackError });
  const playingId = pb.status === "playing" ? pb.activeId : null;
  const trackPlaying = playingId === TRACK_PLAYBACK_ID;
  const playhead = pb.position ?? cursor;

  const toggleExcerpt = (id: string) => {
    const r = regions.find((x) => x.id === id);
    if (r) togglePlayback({ id: r.id, start: r.start, end: r.end });
  };

  const save = async (s: SegmentOut) => {
    const d = drafts[s.id];
    if (!d) return;
    const len = d.end - d.start;
    if (len < LIMITS.MIN_SEGMENT_S || len > LIMITS.MAX_SEGMENT_S) {
      toast.error(`Excerpts must be ${LIMITS.MIN_SEGMENT_S}–${LIMITS.MAX_SEGMENT_S} seconds long.`);
      return;
    }
    setSaving(s.id);
    try {
      const updated = await api.updateSegment(s.id, { start_s: d.start, end_s: d.end });
      ws.replaceSegment(updated);
      setDrafts((d) => omitKey(d, s.id));
      toast.success("Excerpt saved", "It was re-scored. Concepts using it are marked for re-render.");
      await ws.refresh();
    } catch (e) {
      toast.error("Couldn't save the excerpt", e instanceof ApiError ? e.message : undefined);
    } finally {
      setSaving(null);
    }
  };

  const addCustom = async () => {
    if (duration < LIMITS.MIN_SEGMENT_S) return;
    const len = Math.min(15, duration);
    const start = clamp(Math.round((playhead ?? 0) * 10) / 10, 0, Math.max(0, duration - len));
    setAdding(true);
    try {
      const seg = await api.createSegment(data.campaign!.id, { start_s: start, end_s: Math.round((start + len) * 10) / 10 });
      ws.replaceSegment(seg);
      setSelected(seg.id);
      toast.success("Custom excerpt added", "Drag its edges to adjust, then save.");
    } catch (e) {
      toast.error("Couldn't add the excerpt", e instanceof ApiError ? e.message : undefined);
    } finally {
      setAdding(false);
    }
  };

  const confirmDelete = async () => {
    if (!toDelete) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await api.deleteSegment(toDelete.id);
      if (selected === toDelete.id) setSelected(null);
      toast.success("Excerpt deleted");
      setToDelete(null);
      await ws.refresh();
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Couldn't delete the excerpt.");
    } finally {
      setDeleting(false);
    }
  };

  if (!analysis) {
    return (
      <EmptyState icon={AudioWaveform} title="No analysis yet">
        {data.campaign?.status === "ANALYZING"
          ? "The track is being analyzed. Results appear here as soon as the backend finishes."
          : "Run the pipeline from the Processing tab to analyze the track."}
      </EmptyState>
    );
  }

  const lyrics = analysis.lyrics;
  // The user added lyrics after this analysis ran: offer to re-analyse.
  const lyricsNotAnalyzed = !!data.campaign?.lyrics?.trim() && (!lyrics || lyrics.source !== "manual");
  const seekTo = (t: number) => {
    setCursor(t);
    seek(t);
  };
  const reanalyze = async () => {
    if (!data.campaign) return;
    setReanalyzing(true);
    try {
      ws.trackJob(await api.analyze(data.campaign.id));
      toast.info("Re-analysing the track with your lyrics…");
      await ws.refresh();
    } catch (e) {
      toast.error("Couldn't start the analysis", e instanceof ApiError ? e.message : undefined);
    } finally {
      setReanalyzing(false);
    }
  };

  return (
    <div className="space-y-8">
      <SectionTitle
        eyebrow="Music intelligence"
        title="Where the song hits"
        description="Excerpts are proposed from measured energy, structure and repetition. Drag an excerpt's edges to adjust it, or add your own."
      />

      <Card className="p-4 sm:p-6">
        {audioSrc ? (
          // One shared element for the whole tab; useSegmentPlayback drives it (start/stop at excerpt bounds).
          <audio ref={bindAudio} src={audioSrc} preload="metadata" crossOrigin="anonymous" className="hidden" />
        ) : null}
        <Waveform
          peaks={analysis.waveform_peaks}
          duration={duration}
          regions={regions}
          selectedId={selected}
          playhead={playhead}
          playingId={playingId}
          onSelect={setSelected}
          onSeek={seekTo}
          onChange={(id, start, end) => setDrafts((d) => ({ ...d, [id]: { start, end } }))}
          onRegionActivate={toggleExcerpt}
          below={<VocalBand activity={analysis.vocal_activity ?? []} hopS={analysis.energy_hop_s} duration={duration} />}
        />
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            onClick={() => toggleTrack(cursor ?? 0, duration)}
            disabled={!audioSrc}
            aria-pressed={trackPlaying}
            aria-label="Play the whole track from the cursor"
          >
            {trackPlaying ? <Pause className="h-4 w-4" aria-hidden /> : <Play className="h-4 w-4" aria-hidden />}
            {trackPlaying ? "Pause" : "Play track"}
          </Button>
          <span className="text-sm text-fg-subtle tabular-nums">
            {formatTime(playhead ?? 0, true)} / {formatTime(duration)}
          </span>
          <div className="flex-1" />
          <Button variant="outline" onClick={() => void addCustom()} loading={adding} disabled={!duration}>
            <Plus className="h-4 w-4" aria-hidden />
            Add excerpt at playhead
          </Button>
        </div>
        {!audioSrc ? <p className="mt-2 text-xs text-fg-subtle">Audio preview unavailable.</p> : null}
      </Card>

      <div className="grid gap-6 lg:grid-cols-[1.4fr_1fr]">
        <section aria-labelledby="excerpts-h">
          <h3 id="excerpts-h" className="mb-3 text-lg font-semibold">
            Excerpts
          </h3>
          <ul className="space-y-3">
            {segments.map((s, i) => {
              const d = drafts[s.id];
              const start = d?.start ?? s.start_s;
              const end = d?.end ?? s.end_s;
              const isSel = s.id === selected;
              const isPlaying = playingId === s.id;
              const isActive = pb.activeId === s.id;
              const prog = excerptProgress(pb, s.id, start, end);
              // Q-102: distinctiveness relates this excerpt to the OTHER selected excerpts; it is not part of
              // its own suitability score, so it is shown once next to the score, never in the component grid.
              const { suitability, distinctiveness: distinct } = splitScoreComponents(s.score_components);
              // Whole seconds for the "0:07 / 0:16" label: a 15.998 s excerpt reads 0:16, elapsed never exceeds it.
              const lenLabel = formatTime(Math.round(prog.length));
              const elapsedLabel = formatTime(Math.min(Math.floor(prog.elapsed), Math.round(prog.length)));
              const name = `excerpt ${i + 1}, ${humanize(s.segment_type)}, ${formatTime(start, true)} to ${formatTime(end, true)}`;
              return (
                <li key={s.id}>
                  <Card
                    data-excerpt-id={s.id}
                    data-playing={isPlaying || undefined}
                    className={cn(
                      "p-4 transition-colors motion-reduce:transition-none",
                      isPlaying
                        ? "border-accent bg-accent/5 shadow-[0_0_0_1px_rgb(212_255_58/0.35)]"
                        : isSel
                          ? "border-accent/60"
                          : "hover:border-line-strong",
                    )}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <Button
                        size="icon"
                        variant={isPlaying ? "primary" : "secondary"}
                        className="shrink-0 rounded-full"
                        onClick={() => toggleExcerpt(s.id)}
                        disabled={!audioSrc || !audioReady}
                        aria-pressed={isPlaying}
                        aria-label={`Play ${name}`}
                        data-excerpt-play={s.id}
                      >
                        {isPlaying ? <Pause className="h-4 w-4" aria-hidden /> : <Play className="h-4 w-4" aria-hidden />}
                      </Button>
                      <button
                        type="button"
                        onClick={() => setSelected(s.id)}
                        className="min-w-0 flex-1 text-left"
                        aria-pressed={isSel}
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold">{humanize(s.segment_type)}</span>
                          <span className="text-sm text-fg-subtle tabular-nums">
                            {formatTime(start, true)} – {formatTime(end, true)} · {(end - start).toFixed(1)} s
                          </span>
                          {s.user_adjusted ? <Badge tone="violet">Adjusted by you</Badge> : null}
                          {d ? <Badge tone="warning">Unsaved</Badge> : null}
                        </div>
                        <p className="mt-1.5 text-sm text-fg-muted">{s.explanation}</p>
                      </button>
                      <div className="text-right">
                        <p className="font-display text-2xl font-semibold tabular-nums">{Math.round(s.score)}</p>
                        <p className="text-[11px] text-fg-subtle">heuristic suitability</p>
                        {distinct !== null ? (
                          <p
                            className="mt-2 border-t border-line pt-1.5 text-[11px] text-fg-muted tabular-nums"
                            title={DISTINCTIVENESS_HELP}
                            data-distinctiveness
                          >
                            <span className="text-fg-subtle">distinctiveness</span>{" "}
                            <span className="font-semibold text-violet">{Math.round(distinct * 100)}%</span>
                            <span className="text-fg-subtle"> · heuristic</span>
                            <Info className="ml-1 inline h-3 w-3 align-[-2px] text-fg-subtle" aria-hidden />
                            <span className="sr-only">. {DISTINCTIVENESS_HELP}</span>
                          </p>
                        ) : null}
                      </div>
                    </div>
                    <div className="mt-3 flex items-center gap-3">
                      <div
                        role="progressbar"
                        aria-label={`Playback progress, ${name}`}
                        aria-valuemin={0}
                        aria-valuemax={Math.round(prog.length * 10) / 10}
                        aria-valuenow={Math.round(prog.elapsed * 10) / 10}
                        aria-valuetext={`${elapsedLabel} of ${lenLabel}`}
                        className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-3"
                      >
                        <div
                          className={cn("h-full rounded-full", isActive ? "bg-accent" : "bg-transparent")}
                          style={{ width: `${prog.fraction * 100}%` }}
                        />
                      </div>
                      <span
                        className={cn("text-xs tabular-nums", isActive ? "text-fg" : "text-fg-subtle")}
                        data-excerpt-elapsed
                      >
                        {elapsedLabel} / {lenLabel}
                      </span>
                    </div>
                    {suitability.length > 0 && isSel ? (
                      <dl
                        className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-3"
                        aria-label="Suitability score components"
                        data-score-components
                      >
                        {suitability.map(([k, v]) => (
                          <div key={k} title={SCORE_COMPONENT_HELP[k]} data-component={k}>
                            <dt className="text-[11px] text-fg-subtle">
                              {SCORE_COMPONENT_LABEL[k] ?? humanize(k)}
                              {SCORE_COMPONENT_HELP[k] ? <span className="sr-only">. {SCORE_COMPONENT_HELP[k]}</span> : null}
                            </dt>
                            <dd className="mt-0.5 h-1 overflow-hidden rounded-full bg-ink-3">
                              <span
                                className="block h-full bg-violet"
                                style={{ width: `${clamp(v, 0, 1) * 100}%` }}
                              />
                              <span className="sr-only">{Math.round(clamp(v, 0, 1) * 100)}%</span>
                            </dd>
                          </div>
                        ))}
                      </dl>
                    ) : null}
                    {isSel ? (
                      <div className="mt-4 flex flex-wrap gap-2">
                        {d ? (
                          <>
                            <Button size="sm" variant="primary" onClick={() => void save(s)} loading={saving === s.id}>
                              <Save className="h-3.5 w-3.5" aria-hidden />
                              Save
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => setDrafts((d) => omitKey(d, s.id))}
                            >
                              <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                              Reset
                            </Button>
                          </>
                        ) : null}
                        <Button size="sm" variant="ghost" onClick={() => setToDelete(s)} aria-label="Delete excerpt">
                          <Trash2 className="h-3.5 w-3.5" aria-hidden />
                          Delete
                        </Button>
                      </div>
                    ) : null}
                  </Card>
                </li>
              );
            })}
          </ul>
          <p className="mt-3 text-xs text-fg-subtle">
            Scores are heuristic suitability estimates for short-form use, not predictions of views or engagement.
          </p>
        </section>

        <aside className="space-y-4">
          <Card className="p-5">
            <div className="grid grid-cols-2 gap-4">
              <div>
                <p className="text-xs text-fg-subtle">Tempo</p>
                <p className="font-display text-3xl font-semibold tabular-nums">{Math.round(analysis.bpm)}</p>
                <p className="text-xs text-fg-subtle">
                  BPM · {Math.round(analysis.bpm_confidence * 100)}% confidence
                </p>
              </div>
              <div>
                <p className="text-xs text-fg-subtle">Energy</p>
                <p className="font-display text-3xl font-semibold capitalize">{analysis.energy_level}</p>
                <p className="text-xs text-fg-subtle">{analysis.sections.length} sections detected</p>
              </div>
            </div>
            <div className="mt-5">
              <p className="mb-1 text-xs text-fg-subtle">Energy over time (smoothed)</p>
              <EnergyCurve energy={analysis.energy} label="Normalized energy curve of the track" />
            </div>
            <AffectMeters arousal={analysis.arousal} valence={analysis.valence} />
          </Card>
          <Card className="p-5">
            <h4 className="font-sans text-sm font-semibold tracking-normal">Moods</h4>
            <p className="text-[11px] text-fg-subtle">Heuristic descriptors from the audio</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {analysis.moods.length ? analysis.moods.map((m) => <Badge key={m}>{m}</Badge>) : <span className="text-sm text-fg-subtle">—</span>}
            </div>
            {lyrics && (lyrics.themes.length || lyrics.emotional_tone.length || lyrics.memorable_phrases.length) ? (
              <>
                <h4 className="mt-5 font-sans text-sm font-semibold tracking-normal">Lyric themes</h4>
                <p className="text-[11px] text-fg-subtle">
                  From the lyrics you provided ·{" "}
                  {lyrics.method === "llm" ? "AI-assisted" : "heuristic"}
                </p>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {lyrics.themes.map((t) => (
                    <Badge key={t} tone="violet">
                      {t}
                    </Badge>
                  ))}
                  {lyrics.emotional_tone.map((t) => (
                    <Badge key={`tone-${t}`}>{t}</Badge>
                  ))}
                </div>
                {lyrics.memorable_phrases.length ? (
                  <ul className="mt-3 space-y-1.5 text-sm text-fg-muted">
                    {lyrics.memorable_phrases.slice(0, 4).map((p, i) => (
                      <li key={i} className="border-l-2 border-accent/50 pl-3 whitespace-pre-line">
                        {p}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </>
            ) : (
              <p className="mt-5 text-xs text-fg-subtle">
                {lyrics?.source === "manual" ? "No lyric themes were found." : "No lyrics were provided, so no themes were extracted."}
              </p>
            )}
          </Card>
          {lyricsNotAnalyzed ? (
            <Card className="space-y-2 p-5" data-lyrics-not-analyzed>
              <p className="text-sm text-fg-muted">
                Your lyrics were added after this analysis. Re-run it to use them for themes.
              </p>
              <Button size="sm" variant="outline" onClick={() => void reanalyze()} loading={reanalyzing}>
                <RotateCcw className="h-3.5 w-3.5" aria-hidden />
                Re-analyse with my lyrics
              </Button>
            </Card>
          ) : null}
          {analysis.warnings.length ? (
            <Card className="border-warning/30 p-5">
              <h4 className="font-sans text-sm font-semibold tracking-normal text-warning">Analysis notes</h4>
              <ul className="mt-2 space-y-1 text-sm text-fg-muted">
                {analysis.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </Card>
          ) : null}
        </aside>
      </div>

      <ConfirmDialog
        open={!!toDelete}
        title="Delete this excerpt?"
        confirmLabel="Delete excerpt"
        destructive
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          setToDelete(null);
          setDeleteError(null);
        }}
        onConfirm={() => void confirmDelete()}
      >
        Excerpts used by a concept can&apos;t be deleted; the API will tell you if that&apos;s the case.
      </ConfirmDialog>
    </div>
  );
}
