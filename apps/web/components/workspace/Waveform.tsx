"use client";
import { memo, useCallback, useRef, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { clamp, formatTime, humanize, smoothEnvelope } from "@/lib/format";
import { LIMITS } from "@/types/api";

export interface Region {
  id: string;
  start: number;
  end: number;
  label: string;
  dirty?: boolean;
}

type DragMode = "start" | "end" | "move";

/**
 * Interactive waveform drawn from backend `waveform_peaks` (0..1). Excerpt regions are overlaid;
 * the selected region has draggable / keyboard-adjustable start and end handles (role="slider").
 * Enforces the contract's 5–30 s excerpt length while dragging.
 *
 * Playback: clicking a region asks the parent to play/pause that excerpt (`onRegionActivate`); the region
 * that is playing (`playingId`) is highlighted and the others are de-emphasised while it plays.
 */
export function Waveform({
  peaks,
  duration,
  regions,
  selectedId,
  playhead,
  playingId = null,
  onSelect,
  onSeek,
  onChange,
  onRegionActivate,
  below,
}: {
  peaks: number[];
  duration: number;
  regions: Region[];
  selectedId: string | null;
  playhead: number | null;
  /** Excerpt currently playing (not paused), or null. */
  playingId?: string | null;
  onSelect: (id: string) => void;
  onSeek: (t: number) => void;
  onChange: (id: string, start: number, end: number) => void;
  /** Region clicked: play (or pause) that excerpt. */
  onRegionActivate?: (id: string) => void;
  /** Full-width content drawn right under the waveform, above the time axis (e.g. the vocal band). */
  below?: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: string; mode: DragMode; startX: number; s0: number; e0: number } | null>(null);
  // Set when a drag actually moved something, so the click that ends the drag does not start playback.
  const dragMoved = useRef(false);
  const safeDur = duration > 0 ? duration : 1;
  const pct = (t: number) => `${(clamp(t, 0, safeDur) / safeDur) * 100}%`;

  const timeAt = useCallback(
    (clientX: number) => {
      const r = box.current?.getBoundingClientRect();
      if (!r || r.width === 0) return 0;
      return clamp(((clientX - r.left) / r.width) * safeDur, 0, safeDur);
    },
    [safeDur],
  );

  const constrain = useCallback(
    (mode: DragMode, s: number, e: number, s0: number, e0: number): [number, number] => {
      const { MIN_SEGMENT_S: MIN, MAX_SEGMENT_S: MAX } = LIMITS;
      if (mode === "move") {
        const len = e0 - s0;
        const ns = clamp(s, 0, safeDur - len);
        return [ns, ns + len];
      }
      if (mode === "start") {
        const ns = clamp(s, Math.max(0, e0 - MAX), e0 - MIN);
        return [ns, e0];
      }
      const ne = clamp(e, s0 + MIN, Math.min(safeDur, s0 + MAX));
      return [s0, ne];
    },
    [safeDur],
  );

  const round = (t: number) => Math.round(t * 10) / 10;

  const onPointerDown = (ev: PointerEvent, id: string, mode: DragMode, s0: number, e0: number) => {
    ev.stopPropagation();
    ev.preventDefault();
    onSelect(id);
    (ev.currentTarget as HTMLElement).setPointerCapture(ev.pointerId);
    drag.current = { id, mode, startX: ev.clientX, s0, e0 };
    dragMoved.current = false;
  };
  const onPointerMove = (ev: PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dt = timeAt(ev.clientX) - timeAt(d.startX);
    const [s, e] = constrain(d.mode, d.s0 + dt, d.e0 + dt, d.s0, d.e0);
    const [rs, re] = [round(s), round(e)];
    if (rs === round(d.s0) && re === round(d.e0) && !dragMoved.current) return;
    dragMoved.current = true;
    onChange(d.id, rs, re);
  };
  const onPointerUp = () => {
    drag.current = null;
  };

  const onHandleKey = (ev: KeyboardEvent, r: Region, which: "start" | "end") => {
    const step = ev.shiftKey ? 1 : 0.1;
    let delta = 0;
    if (ev.key === "ArrowLeft" || ev.key === "ArrowDown") delta = -step;
    else if (ev.key === "ArrowRight" || ev.key === "ArrowUp") delta = step;
    else return;
    ev.preventDefault();
    const [s, e] = constrain(
      which,
      which === "start" ? r.start + delta : r.start,
      which === "end" ? r.end + delta : r.end,
      r.start,
      r.end,
    );
    onChange(r.id, round(s), round(e));
  };

  return (
    <div className="select-none">
      <div
        ref={box}
        className="relative h-40 cursor-pointer overflow-hidden rounded-2xl border border-line bg-ink-0 sm:h-48"
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onClick={(e) => {
          if (dragMoved.current) {
            dragMoved.current = false;
            return;
          }
          if (!drag.current) onSeek(timeAt(e.clientX));
        }}
        role="group"
        aria-label="Track waveform. Click an excerpt to play it, or elsewhere to move the cursor."
      >
        <WaveBars peaks={peaks} />
        {regions.map((r) => {
          const sel = r.id === selectedId;
          const isPlaying = r.id === playingId;
          const dimmed = playingId != null && !isPlaying;
          return (
            <div
              key={r.id}
              data-region-id={r.id}
              data-playing={isPlaying || undefined}
              className={cn(
                "absolute inset-y-0 border-x transition-[background-color,border-color,opacity] motion-reduce:transition-none",
                isPlaying
                  ? "z-10 border-accent bg-accent/25 shadow-[inset_0_0_0_1px_rgb(212_255_58/0.5)]"
                  : sel
                    ? "z-10 border-accent bg-accent/15"
                    : "border-violet/50 bg-violet/10 hover:bg-violet/20",
                dimmed && "opacity-45",
              )}
              style={{ left: pct(r.start), width: `calc(${pct(r.end)} - ${pct(r.start)})` }}
              onPointerDown={(e) => (sel ? onPointerDown(e, r.id, "move", r.start, r.end) : undefined)}
              onClick={(e) => {
                e.stopPropagation();
                if (dragMoved.current) {
                  dragMoved.current = false;
                  return;
                }
                onSelect(r.id);
                onRegionActivate?.(r.id);
              }}
            >
              <span
                className={cn(
                  "pointer-events-none absolute top-1.5 left-1.5 max-w-[calc(100%-0.75rem)] truncate rounded px-1.5 py-0.5 text-[10px] font-medium",
                  sel || isPlaying ? "bg-accent text-accent-ink" : "bg-ink-2/90 text-fg-muted",
                )}
              >
                {humanize(r.label)}
                {r.dirty ? " •" : ""}
              </span>
              {sel ? (
                <>
                  {(["start", "end"] as const).map((which) => (
                    <div
                      key={which}
                      role="slider"
                      tabIndex={0}
                      aria-label={`Excerpt ${which}`}
                      aria-valuemin={0}
                      aria-valuemax={Math.round(safeDur * 10) / 10}
                      aria-valuenow={which === "start" ? r.start : r.end}
                      aria-valuetext={formatTime(which === "start" ? r.start : r.end, true)}
                      onKeyDown={(e) => onHandleKey(e, r, which)}
                      onPointerDown={(e) => onPointerDown(e, r.id, which, r.start, r.end)}
                      onClick={(e) => {
                        // Grabbing a handle adjusts the excerpt; it must not toggle playback.
                        e.stopPropagation();
                        dragMoved.current = false;
                      }}
                      className={cn(
                        "absolute inset-y-0 z-20 flex w-4 cursor-ew-resize items-center justify-center",
                        which === "start" ? "-left-2" : "-right-2",
                      )}
                    >
                      <span className="h-10 w-1.5 rounded-full bg-accent shadow" />
                    </div>
                  ))}
                </>
              ) : null}
            </div>
          );
        })}
        {playhead != null ? (
          <div
            aria-hidden
            data-playhead
            className={cn(
              "pointer-events-none absolute inset-y-0 z-30 w-px",
              playingId != null ? "bg-accent shadow-[0_0_8px_rgb(212_255_58/0.8)]" : "bg-fg",
            )}
            style={{ left: pct(playhead) }}
          />
        ) : null}
      </div>
      {below}
      <div className="mt-1.5 flex justify-between text-[11px] text-fg-subtle tabular-nums" aria-hidden>
        <span>0:00</span>
        <span>{formatTime(safeDur / 2)}</span>
        <span>{formatTime(safeDur)}</span>
      </div>
    </div>
  );
}

/** Static bars from `waveform_peaks`; memoized so the moving playhead does not re-render them. */
const WaveBars = memo(function WaveBars({ peaks }: { peaks: number[] }) {
  const n = peaks.length;
  return (
    <svg
      className="absolute inset-0 h-full w-full"
      viewBox={`0 0 ${Math.max(1, n)} 100`}
      preserveAspectRatio="none"
      aria-hidden
    >
      {peaks.map((v, i) => {
        const h = clamp(Number.isFinite(v) ? v : 0, 0, 1) * 92 + 2;
        return <rect key={i} x={i + 0.15} width={0.7} y={(100 - h) / 2} height={h} fill="#5c5c66" />;
      })}
    </svg>
  );
});

/** Small SVG line chart of the normalized energy envelope (0..1), smoothed for display. */
export function EnergyCurve({ energy: raw, label }: { energy: number[]; label: string }) {
  if (raw.length < 2) return <p className="text-sm text-fg-subtle">No energy data.</p>;
  const energy = smoothEnvelope(raw);
  const pts = energy
    .map((v, i) => `${(i / (energy.length - 1)) * 1000},${100 - clamp(Number.isFinite(v) ? v : 0, 0, 1) * 96 - 2}`)
    .join(" ");
  return (
    <svg viewBox="0 0 1000 100" preserveAspectRatio="none" className="h-24 w-full" role="img" aria-label={label}>
      <defs>
        <linearGradient id="energy-fill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor="#f472b6" stopOpacity="0.35" />
          <stop offset="100%" stopColor="#f472b6" stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={`0,100 ${pts} 1000,100`} fill="url(#energy-fill)" />
      <polyline points={pts} fill="none" stroke="#f472b6" strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/**
 * Thin band of estimated singing under the waveform (contracts v1.9.0 `vocal_activity`, 0..1 on the energy hop
 * grid). Opacity follows the estimate; times line up with the waveform above (0..duration across the width).
 * Research basis: docs/research/SYNTHESIS.md §3 (vocal presence is the strongest missing signal). Heuristic.
 */
export const VocalBand = memo(function VocalBand({
  activity,
  hopS,
  duration,
}: {
  activity: number[];
  hopS: number;
  duration: number;
}) {
  if (!activity.length || !(hopS > 0) || !(duration > 0)) return null;
  const share = activity.filter((v) => Number.isFinite(v) && v >= 0.5).length / activity.length;
  return (
    <div className="mt-1" data-vocal-band>
      <svg
        className="h-2.5 w-full rounded-sm bg-ink-2"
        viewBox="0 0 1000 10"
        preserveAspectRatio="none"
        role="img"
        aria-label={`Estimated singing: about ${Math.round(share * 100)}% of the track (heuristic)`}
      >
        {activity.map((v, i) => {
          const a = clamp(Number.isFinite(v) ? v : 0, 0, 1);
          if (a < 0.05) return null;
          const x0 = ((i * hopS) / duration) * 1000;
          const w = (hopS / duration) * 1000;
          if (x0 >= 1000) return null;
          return <rect key={i} x={x0} width={Math.min(w + 0.5, 1000 - x0)} y={0} height={10} fill="#ff9ad5" fillOpacity={a} />;
        })}
      </svg>
      <p className="mt-0.5 flex items-center gap-1.5 text-[11px] text-fg-subtle">
        <span className="inline-block h-2 w-3 rounded-sm bg-[#ff9ad5]" aria-hidden />
        estimated singing · heuristic
      </p>
    </div>
  );
});
