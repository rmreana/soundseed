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
import { ActionBar, ControlView, SectionCard } from "./controls";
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

/** One EXTRAGREATFEATURES module: workspace column, expandable settings, inactive action bar. */
export function ExtraGreatFeaturesModulePanel({ module: m }: { module: ExtraGreatFeaturesModule }) {
  return (
    <div>
      <PanelHeader icon={m.icon} tag={`Module ${m.number}`} title={m.label} purpose={m.purpose} />
      <div className="grid gap-5 lg:grid-cols-[20rem_1fr]">
        <div className="space-y-4 rounded-[var(--radius-card)] border border-line bg-ink-1 p-4 lg:self-start">
          {m.workspace.map((c, i) => (
            <ControlView key={i} c={c} />
          ))}
        </div>
        <div className="grid gap-3 sm:grid-cols-2 sm:items-start">
          {m.sections.map((s, i) => (
            <SectionCard key={s.title} title={s.title} defaultOpen={i < m.openCount}>
              {s.controls.map((c, j) => (
                <ControlView key={j} c={c} />
              ))}
            </SectionCard>
          ))}
        </div>
      </div>
      <div className="mt-5">
        <ActionBar actions={m.actions} primary={m.primaryAction} />
      </div>
    </div>
  );
}

const BLUEPRINT: Array<{ title: string; icon: LucideIcon; from: string }> = [
  { title: "Reference Profile", icon: ScanEye, from: "Reference" },
  { title: "Creative Direction", icon: Lightbulb, from: "Script" },
  { title: "Director's Script", icon: FileText, from: "Script" },
  { title: "Audio & Beat Map", icon: AudioWaveform, from: "Audio" },
  { title: "Master Timeline", icon: Layers, from: "Sequence" },
  { title: "Visual Effects Plan", icon: Sparkles, from: "FX" },
  { title: "Typography & Overlay Plan", icon: Type, from: "Overlays" },
  { title: "Technical Production Settings", icon: SlidersHorizontal, from: "Script" },
];

/** UI-only overview of how the six modules will combine. Nothing is assembled, exported or generated. */
export function BlueprintPanel() {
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
          {BLUEPRINT.map(({ title, icon: Icon, from }) => (
            <section key={title} className="rounded-xl border border-line bg-ink-1 p-4">
              <h3 className="flex items-center gap-2 text-sm font-semibold">
                <Icon className="h-4 w-4 text-violet" aria-hidden />
                {title}
              </h3>
              <p className="mt-3 rounded-lg border border-dashed border-line px-3 py-5 text-center text-xs text-fg-subtle">
                Empty — comes from {from}
              </p>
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
        />
      </div>
    </div>
  );
}
