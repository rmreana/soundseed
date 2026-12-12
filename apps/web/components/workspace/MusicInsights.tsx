"use client";
import { arousalFraction, arousalWord, valenceFraction, valenceWord } from "@/lib/lyrics";

/**
 * Two small labelled meters for the heuristic affect estimates (contracts v1.9.0 `arousal` 0..1,
 * `valence` -1..1). These drive the recommended palette (docs/research/SYNTHESIS.md §6). Hidden when unknown.
 */
export function AffectMeters({ arousal, valence }: { arousal?: number | null; valence?: number | null }) {
  const a = arousalFraction(arousal);
  const v = valenceFraction(valence);
  if (a === null && v === null) return null;
  return (
    <div className="mt-5 space-y-3" data-affect-meters>
      {a !== null ? (
        <Meter label="Energy / arousal" low="calm" high="intense" fraction={a} valueText={`${arousalWord(a)} (heuristic)`} />
      ) : null}
      {v !== null ? (
        <Meter label="Mood" low="darker" high="brighter" fraction={v} valueText={`${valenceWord(v)} (heuristic)`} />
      ) : null}
      <p className="text-[11px] text-fg-subtle">Heuristic estimates from the audio; used to suggest colours.</p>
    </div>
  );
}

function Meter({ label, low, high, fraction, valueText }: { label: string; low: string; high: string; fraction: number; valueText: string }) {
  return (
    <div>
      <div className="flex items-baseline justify-between text-xs">
        <span className="text-fg-subtle">{label}</span>
        <span className="text-fg-muted">{valueText.replace(" (heuristic)", "")}</span>
      </div>
      <div
        role="meter"
        aria-label={`${label}: ${low} to ${high}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(fraction * 100)}
        aria-valuetext={valueText}
        className="relative mt-1 h-1.5 rounded-full bg-ink-3"
      >
        <span
          className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink-1 bg-violet"
          style={{ left: `${fraction * 100}%` }}
        />
      </div>
      <div className="mt-0.5 flex justify-between text-[10px] text-fg-subtle" aria-hidden>
        <span>{low}</span>
        <span>{high}</span>
      </div>
    </div>
  );
}
