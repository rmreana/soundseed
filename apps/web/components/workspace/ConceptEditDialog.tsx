"use client";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { ConceptOut, ConceptUpdate, PaletteSource } from "@/types/api";
import { LIMITS } from "@/types/api";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { useToast } from "@/components/ui/Toast";
import { badTextChars, parseHashtags } from "@/lib/validation";
import { activeChoice, normalizeHex, paletteOptions, palettePatch } from "@/lib/palette";
import { CustomColorsField, PaletteOptions } from "./PalettePicker";

interface FormState {
  title: string;
  opening_hook: string;
  caption: string;
  hashtags: string;
  sceneText: string[];
  /** Which stored palette option to use (v1.9.0). */
  paletteChoice: PaletteSource;
  /** Hand-picked colours; null while the user has not opened the custom editor. */
  customColors: string[] | null;
}

function initial(c: ConceptOut): FormState {
  return {
    title: c.title,
    opening_hook: c.opening_hook,
    caption: c.caption,
    hashtags: c.hashtags.join(" "),
    sceneText: c.scenes.map((s) => s.on_screen_text ?? ""),
    paletteChoice: activeChoice(c),
    customColors: null,
  };
}

export function ConceptEditDialog({
  concept,
  onClose,
  onSaved,
}: {
  concept: ConceptOut | null;
  onClose: () => void;
  onSaved: (c: ConceptOut) => void;
}) {
  return (
    <Dialog
      open={!!concept}
      onClose={onClose}
      title="Edit concept"
      description="Changes are re-validated by the API. Re-render afterwards to update the video."
      size="lg"
    >
      {concept ? <EditForm key={`${concept.id}-${concept.version}`} concept={concept} onClose={onClose} onSaved={onSaved} /> : null}
    </Dialog>
  );
}

function EditForm({ concept, onClose, onSaved }: { concept: ConceptOut; onClose: () => void; onSaved: (c: ConceptOut) => void }) {
  const toast = useToast();
  const [f, setF] = useState<FormState>(() => initial(concept));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [apiError, setApiError] = useState<unknown>(null);

  const validate = (): Record<string, string> => {
    const e: Record<string, string> = {};
    const t = f.title.trim();
    if (!t) e.title = "Title is required.";
    else if (t.length > LIMITS.SHORT_TEXT) e.title = `Max ${LIMITS.SHORT_TEXT} characters.`;
    else if (badTextChars(t, false)) e.title = badTextChars(t, false)!;
    const h = f.opening_hook.trim();
    if (!h) e.opening_hook = "Hook is required.";
    else if (h.length > LIMITS.OPENING_HOOK) e.opening_hook = `Max ${LIMITS.OPENING_HOOK} characters.`;
    else if (badTextChars(h, true)) e.opening_hook = badTextChars(h, true)!;
    const c = f.caption.trim();
    if (!c) e.caption = "Caption is required.";
    else if (c.length > LIMITS.MEDIUM_TEXT) e.caption = `Max ${LIMITS.MEDIUM_TEXT} characters.`;
    else if (badTextChars(c, true)) e.caption = badTextChars(c, true)!;
    const { tags, invalid } = parseHashtags(f.hashtags);
    if (invalid.length) e.hashtags = `Invalid: ${invalid.slice(0, 3).join(", ")}`;
    else if (tags.length < 1) e.hashtags = "Add at least one hashtag.";
    else if (tags.length > LIMITS.MAX_HASHTAGS) e.hashtags = `Max ${LIMITS.MAX_HASHTAGS} hashtags.`;
    f.sceneText.forEach((s, i) => {
      if (s.length > LIMITS.ON_SCREEN_TEXT) e[`scene${i}`] = `Max ${LIMITS.ON_SCREEN_TEXT} characters.`;
      else if (badTextChars(s, true)) e[`scene${i}`] = badTextChars(s, true)!;
    });
    const pal = palettePatch(concept, f);
    if ("error" in pal) e.palette = pal.error;
    return e;
  };

  const submit = async () => {
    const e = validate();
    setErrors(e);
    if (Object.keys(e).length) return;
    const body: ConceptUpdate = {};
    if (f.title.trim() !== concept.title) body.title = f.title.trim();
    if (f.opening_hook.trim() !== concept.opening_hook) body.opening_hook = f.opening_hook.trim();
    if (f.caption.trim() !== concept.caption) body.caption = f.caption.trim();
    const tags = parseHashtags(f.hashtags).tags;
    if (tags.join(" ") !== concept.hashtags.join(" ")) body.hashtags = tags;
    const scenesChanged = concept.scenes.some((s, i) => (s.on_screen_text ?? "") !== (f.sceneText[i] ?? ""));
    if (scenesChanged) {
      body.scenes = concept.scenes.map((s, i) => ({ ...s, on_screen_text: f.sceneText[i]?.length ? f.sceneText[i] : null }));
    }
    const pal = palettePatch(concept, f);
    if ("update" in pal) Object.assign(body, pal.update);
    if (Object.keys(body).length === 0) {
      onClose();
      return;
    }
    setSaving(true);
    setApiError(null);
    try {
      const updated = await api.updateConcept(concept.id, body);
      toast.success("Concept saved", updated.stale_video ? "Re-render the video to apply your changes." : undefined);
      onSaved(updated);
    } catch (err) {
      setApiError(err instanceof ApiError ? err : "Couldn't save.");
    } finally {
      setSaving(false);
    }
  };

  const set = (k: "title" | "opening_hook" | "caption" | "hashtags", v: string) => setF((s) => ({ ...s, [k]: v }));
  const options = paletteOptions(concept);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
      className="space-y-5"
      noValidate
    >
      <Field label="Title" error={errors.title} counter={{ value: f.title.length, max: LIMITS.SHORT_TEXT }}>
        {({ id, describedBy, invalid }) => (
          <input id={id} className="field" value={f.title} onChange={(e) => set("title", e.target.value)} aria-invalid={invalid} aria-describedby={describedBy} />
        )}
      </Field>
      <Field label="Opening hook" error={errors.opening_hook} counter={{ value: f.opening_hook.length, max: LIMITS.OPENING_HOOK }}>
        {({ id, describedBy, invalid }) => (
          <input id={id} className="field" value={f.opening_hook} onChange={(e) => set("opening_hook", e.target.value)} aria-invalid={invalid} aria-describedby={describedBy} />
        )}
      </Field>
      <Field label="Caption" error={errors.caption} counter={{ value: f.caption.length, max: LIMITS.MEDIUM_TEXT }}>
        {({ id, describedBy, invalid }) => (
          <textarea id={id} className="field min-h-24" value={f.caption} onChange={(e) => set("caption", e.target.value)} aria-invalid={invalid} aria-describedby={describedBy} />
        )}
      </Field>
      <Field label="Hashtags" hint="Separate with spaces or commas. The # is added for you." error={errors.hashtags}>
        {({ id, describedBy, invalid }) => (
          <input id={id} className="field" value={f.hashtags} onChange={(e) => set("hashtags", e.target.value)} aria-invalid={invalid} aria-describedby={describedBy} />
        )}
      </Field>
      <fieldset className="space-y-3" data-edit-palette>
        <legend className="text-sm font-medium">Colour palette</legend>
        {options.length > 0 ? (
          <PaletteOptions
            options={options}
            selected={f.paletteChoice}
            onChoose={(source) => setF((s) => ({ ...s, paletteChoice: source, customColors: null }))}
            disabled={f.customColors !== null}
          />
        ) : null}
        {f.customColors ? (
          <div className="space-y-2 rounded-xl border border-line p-3">
            <p className="text-xs text-fg-muted">
              Pick 2–4 colours. When you save, they become “Your colours” and are put in use.
            </p>
            <CustomColorsField
              colors={f.customColors}
              onChange={(cs) => setF((s) => ({ ...s, customColors: cs }))}
              error={errors.palette}
            />
            <Button size="sm" variant="ghost" onClick={() => setF((s) => ({ ...s, customColors: null }))}>
              Discard my colours
            </Button>
          </div>
        ) : (
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              setF((s) => ({
                ...s,
                customColors: (
                  options.find((o) => o.source === s.paletteChoice)?.colors ?? concept.palette
                ).map((c) => normalizeHex(c) ?? "#000000"),
              }))
            }
          >
            Pick your own colours
          </Button>
        )}
      </fieldset>
      <fieldset className="space-y-3">
        <legend className="text-sm font-medium">On-screen text per scene</legend>
        {concept.scenes.map((s, i) => (
          <Field
            key={s.index}
            label={`Scene ${i + 1}`}
            optional
            hint={s.description}
            error={errors[`scene${i}`]}
            counter={{ value: f.sceneText[i]?.length ?? 0, max: LIMITS.ON_SCREEN_TEXT }}
          >
            {({ id, describedBy, invalid }) => (
              <input
                id={id}
                className="field"
                value={f.sceneText[i] ?? ""}
                onChange={(e) =>
                  setF((st) => ({ ...st, sceneText: st.sceneText.map((x, j) => (j === i ? e.target.value : x)) }))
                }
                aria-invalid={invalid}
                aria-describedby={describedBy}
              />
            )}
          </Field>
        ))}
      </fieldset>
      {apiError ? <ErrorNotice error={apiError} title="The API rejected the changes" /> : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button variant="ghost" onClick={onClose} disabled={saving}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={saving}>
          Save changes
        </Button>
      </div>
    </form>
  );
}
