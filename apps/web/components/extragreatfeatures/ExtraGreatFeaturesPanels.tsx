"use client";
import {
  AudioWaveform,
  Blocks,
  FileText,
  Film,
  Layers,
  Lightbulb,
  ScanEye,
  SlidersHorizontal,
  Sparkles,
  Type,
  type LucideIcon,
} from "lucide-react";
import { useRef, useState } from "react";
import { api } from "@/lib/api";
import { ActionBar, ControlView, ResultCard, SectionCard } from "./controls";
import type { ExtraGreatFeaturesModule } from "./modules";

function PanelHeader({
  icon: Icon,
  tag,
  title,
  purpose,
}: {
  icon: LucideIcon;
  tag: string;
  title: string;
  purpose: string;
}) {
  return (
    <div className="mb-6 flex items-start gap-4">
      <div className="grid h-11 w-11 shrink-0 place-items-center rounded-xl border border-maroon-line bg-maroon-2 text-violet">
        <Icon className="h-5 w-5" aria-hidden />
      </div>
      <div className="min-w-0">
        <p className="eyebrow">{tag}</p>
        <h2 className="mt-1 text-2xl font-semibold sm:text-3xl">{title}</h2>
        <p className="mt-1 text-sm text-fg-muted">{purpose}</p>
      </div>
    </div>
  );
}

export type SuiteResults = Partial<Record<string, string>>;

/** Runs one action: one request, nothing sent when there is nothing to send. */
function useSuiteAction(moduleKey: string, onResult?: (text: string) => void) {
  const [running, setRunning] = useState<string | null>(null);
  const [result, setResult] = useState<{ action: string; text: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const run = async (action: string, fields: Record<string, string>, emptyNotice: string) => {
    if (running) return;
    setError(null);
    if (Object.keys(fields).length === 0) {
      setNotice(emptyNotice);
      return;
    }
    setNotice(null);
    setRunning(action);
    try {
      const out = await api.suiteRun({ module: moduleKey, action, fields });
      setResult({ action, text: out.text });
      onResult?.(out.text);
    } catch (e) {
      setError(e);
    } finally {
      setRunning(null);
    }
  };
  return { running, result, notice, error, run };
}

/** Values the user actually set in a panel form (empty fields and untouched sliders are left out). */
function collectFields(form: HTMLFormElement | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!form) return out;
  for (const [name, value] of new FormData(form).entries()) {
    if (typeof value === "string" && value.trim()) out[name] = value.trim();
  }
  return out;
}

/** One EXTRAGREATFEATURES module: workspace column, expandable settings, action bar and result. */
export function ExtraGreatFeaturesModulePanel({
  module: m,
  onResult,
}: {
  module: ExtraGreatFeaturesModule;
  onResult?: (text: string) => void;
}) {
  const form = useRef<HTMLFormElement>(null);
  const action = useSuiteAction(m.key, onResult);
  return (
    <form ref={form} onSubmit={(e) => e.preventDefault()} noValidate>
      <PanelHeader icon={m.icon} tag={`Module ${m.number}`} title={m.label} purpose={m.purpose} />
      <div className="grid gap-5 lg:grid-cols-[20rem_1fr]">
        <div className="space-y-4 rounded-[var(--radius-card)] border border-line bg-ink-1 p-4 lg:self-start">
          {m.workspace.map((c, i) => (
            <ControlView key={i} c={c} group={m.label} />
          ))}
        </div>
        <div className="grid gap-3 sm:grid-cols-2 sm:items-start">
          {m.sections.map((s, i) => (
            <SectionCard key={s.title} title={s.title} defaultOpen={i < m.openCount}>
              {s.controls.map((c, j) => (
                <ControlView key={j} c={c} group={s.title} />
              ))}
            </SectionCard>
          ))}
        </div>
      </div>
      <div className="mt-5">
        <ActionBar
          actions={m.actions}
          primary={m.primaryAction}
          running={action.running}
          onRun={(a) => void action.run(a, collectFields(form.current), "Fill in at least one field first.")}
        />
        <ResultCard result={action.result} notice={action.notice} error={action.error} />
      </div>
    </form>
  );
}

const BLUEPRINT: Array<{ title: string; icon: LucideIcon; from: string; key: string }> = [
  { title: "Reference Profile", icon: ScanEye, from: "Reference", key: "reference" },
  { title: "Creative Direction", icon: Lightbulb, from: "Script", key: "script" },
  { title: "Director's Script", icon: FileText, from: "Script", key: "script" },
  { title: "Audio & Beat Map", icon: AudioWaveform, from: "Audio", key: "audio" },
  { title: "Master Timeline", icon: Layers, from: "Sequence", key: "sequence" },
  { title: "Visual Effects Plan", icon: Sparkles, from: "FX", key: "fx" },
  { title: "Typography & Overlay Plan", icon: Type, from: "Overlays", key: "overlays" },
  { title: "Technical Production Settings", icon: SlidersHorizontal, from: "Script", key: "script" },
];

/** Combines the latest result of each module. Its actions send those results, not the raw fields. */
export function BlueprintPanel({ results }: { results: SuiteResults }) {
  const action = useSuiteAction("blueprint");
  const fields: Record<string, string> = {};
  for (const { from, key } of BLUEPRINT) {
    const text = results[key];
    if (text) fields[from] = text;
  }
  return (
    <div>
      <PanelHeader
        icon={Blocks}
        tag="Assembly"
        title="Final Assembly Blueprint"
        purpose="Where the six modules come together into one production blueprint."
      />
      <div className="grid gap-5 lg:grid-cols-[1fr_18rem]">
        <div className="grid gap-3 sm:grid-cols-2">
          {BLUEPRINT.map(({ title, icon: Icon, from, key }) => (
            <section key={title} className="rounded-xl border border-line bg-ink-1 p-4">
              <h3 className="flex items-center gap-2 text-sm font-semibold">
                <Icon className="h-4 w-4 text-violet" aria-hidden />
                {title}
              </h3>
              {results[key] ? (
                <p className="mt-3 line-clamp-6 text-xs whitespace-pre-wrap text-fg-muted">{results[key]}</p>
              ) : (
                <p className="mt-3 rounded-lg border border-dashed border-line px-3 py-5 text-center text-xs text-fg-subtle">
                  Add it in {from}
                </p>
              )}
            </section>
          ))}
        </div>
        <section className="rounded-xl border border-line bg-ink-1 p-4 lg:self-start">
          <h3 className="flex items-center gap-2 text-sm font-semibold">
            <Film className="h-4 w-4 text-violet" aria-hidden />
            Final Preview
          </h3>
          <div className="mt-3">
            <ControlView c={{ t: "placeholder", icon: Film, title: "No preview", hint: "Nothing assembled yet", shape: "video" }} />
          </div>
        </section>
      </div>
      <div className="mt-5">
        <ActionBar
          actions={["Assemble Blueprint", "Preview Blueprint", "Export Blueprint", "Generate Video"]}
          primary="Generate Video"
          running={action.running}
          onRun={(a) => void action.run(a, fields, "Run an action in at least one module first.")}
        />
        <ResultCard result={action.result} notice={action.notice} error={action.error} />
      </div>
    </div>
  );
}
