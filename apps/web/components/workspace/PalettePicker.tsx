"use client";
import { useState } from "react";
import { Check, Info, Minus, Plus } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { ConceptOut, PaletteSource } from "@/types/api";
import { Button } from "@/components/ui/Button";
import { useToast } from "@/components/ui/Toast";
import { cn } from "@/lib/cn";
import {
  activeChoice,
  MAX_PALETTE,
  MIN_PALETTE,
  MUSIC_PALETTE_HELP,
  normalizeHex,
  paletteChoiceUpdate,
  paletteOptions,
  type PaletteOptionView,
} from "@/lib/palette";
import { Palette } from "./conceptBits";

/**
 * Palette options side by side (contracts v1.9.0): "Recommended from the music" and "Your colours", each with
 * swatches, rationale and a clear selected state. Presentational: the caller decides what choosing does.
 * Research basis: docs/research/SYNTHESIS.md §6 (colour follows emotion; a stated mood may override it).
 * The recommendation is a research-based heuristic and is never labelled as AI-generated.
 */
export function PaletteOptions({
  options,
  selected,
  onChoose,
  disabled,
  pending = null,
  stacked = false,
}: {
  options: PaletteOptionView[];
  selected: PaletteSource;
  onChoose: (source: PaletteSource) => void;
  disabled?: boolean;
  pending?: PaletteSource | null;
  stacked?: boolean;
}) {
  return (
    <div
      role="radiogroup"
      aria-label="Colour palette"
      className={cn("grid gap-2", !stacked && options.length > 1 && "sm:grid-cols-2")}
      data-palette-options
    >
      {options.map((o) => {
        const isSel = o.source === selected;
        return (
          <button
            key={o.source}
            type="button"
            role="radio"
            aria-checked={isSel}
            disabled={disabled || pending !== null}
            onClick={() => onChoose(o.source)}
            data-palette-source={o.source}
            data-selected={isSel || undefined}
            className={cn(
              "relative flex min-w-0 flex-col gap-2 rounded-xl border p-3 text-left transition-colors focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed",
              isSel ? "border-accent bg-accent/5 shadow-[0_0_0_1px_rgb(212_255_58/0.35)]" : "border-line hover:border-line-strong",
              disabled && !isSel && "opacity-60",
            )}
          >
            <span className="flex items-start justify-between gap-2">
              <span className="min-w-0">
                <span className="block text-sm font-medium">
                  {o.label}
                  {o.source === "music_recommendation" ? (
                    <span title={MUSIC_PALETTE_HELP}>
                      <Info className="ml-1 inline h-3 w-3 align-[-1px] text-fg-subtle" aria-hidden />
                      <span className="sr-only">. {MUSIC_PALETTE_HELP}</span>
                    </span>
                  ) : null}
                </span>
                <span className="block text-[11px] text-fg-subtle">{o.subtitle}</span>
              </span>
              {isSel ? (
                <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-accent px-2 py-0.5 text-[10px] font-semibold text-accent-ink">
                  <Check className="h-3 w-3" aria-hidden />
                  In use
                </span>
              ) : (
                <span className="shrink-0 text-[11px] text-fg-subtle">{pending === o.source ? "Switching…" : "Use this"}</span>
              )}
            </span>
            <Palette colors={o.colors} />
            {o.rationale ? (
              <span className="text-xs whitespace-pre-line text-fg-muted [overflow-wrap:anywhere]">{o.rationale}</span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

/**
 * Concept-card palette: choosing an option PATCHes `palette_choice` right away. The server marks a rendered
 * video stale; the card's stale callout appears after `onChanged` refreshes the workspace.
 * Older APIs without `palette_options` fall back to the single active palette.
 */
export function ConceptPalette({
  concept,
  disabled,
  onChanged,
}: {
  concept: ConceptOut;
  disabled?: boolean;
  onChanged: (c: ConceptOut) => void;
}) {
  const toast = useToast();
  const [pending, setPending] = useState<PaletteSource | null>(null);
  const options = paletteOptions(concept);
  if (options.length === 0) return <Palette colors={concept.palette} />;

  const choose = async (source: PaletteSource) => {
    const body = paletteChoiceUpdate(concept, source);
    if (!body) return;
    setPending(source);
    try {
      const updated = await api.updateConcept(concept.id, body);
      toast.success("Palette changed", updated.stale_video ? "Re-render the video to apply it." : undefined);
      onChanged(updated);
    } catch (e) {
      toast.error("Couldn't change the palette", e instanceof ApiError ? e.message : undefined);
    } finally {
      setPending(null);
    }
  };

  return (
    <PaletteOptions
      options={options}
      selected={activeChoice(concept)}
      onChoose={(s) => void choose(s)}
      disabled={disabled}
      pending={pending}
    />
  );
}

/** Controlled editor for hand-picked colours (2–4; each with a colour picker and a hex text field). */
export function CustomColorsField({
  colors,
  onChange,
  error,
}: {
  colors: string[];
  onChange: (colors: string[]) => void;
  error?: string | null;
}) {
  const setAt = (i: number, v: string) => onChange(colors.map((c, j) => (j === i ? v : c)));
  return (
    <div className="space-y-2" data-custom-palette>
      <div className="flex flex-wrap items-center gap-3">
        {colors.map((c, i) => {
          const valid = normalizeHex(c);
          return (
            <div key={i} className="flex items-center gap-1.5">
              <input
                type="color"
                aria-label={`Colour ${i + 1} picker`}
                value={valid ?? "#000000"}
                onChange={(e) => setAt(i, e.target.value)}
                className="h-9 w-9 cursor-pointer rounded-lg border border-line bg-transparent p-0.5"
              />
              <input
                type="text"
                aria-label={`Colour ${i + 1} hex value`}
                aria-invalid={!valid}
                value={c}
                maxLength={7}
                spellCheck={false}
                autoComplete="off"
                onChange={(e) => setAt(i, e.target.value)}
                className={cn("field h-9 w-24 font-mono text-xs", !valid && "border-danger")}
              />
            </div>
          );
        })}
        <div className="flex gap-1">
          <Button
            size="icon"
            variant="ghost"
            aria-label="Add a colour"
            disabled={colors.length >= MAX_PALETTE}
            onClick={() => onChange([...colors, normalizeHex(colors[colors.length - 1] ?? "") ?? "#ffffff"])}
          >
            <Plus className="h-4 w-4" aria-hidden />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            aria-label="Remove the last colour"
            disabled={colors.length <= MIN_PALETTE}
            onClick={() => onChange(colors.slice(0, -1))}
          >
            <Minus className="h-4 w-4" aria-hidden />
          </Button>
        </div>
      </div>
      {error ? (
        <p className="text-xs text-danger" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
