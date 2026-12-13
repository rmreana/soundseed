"use client";
/**
 * EXTRAGREATFEATURES controls — presentation only.
 *
 * A EXTRAGREATFEATURES feature is an interface preview of a planned capability. Everything in this folder keeps at most
 * temporary local UI state: nothing here calls the API, reads files, stores data or starts processing.
 * To make a module functional later, replace `ExtraGreatFeaturesAction` with a real button and lift the control state.
 */
import { useId, useState, type ReactNode } from "react";
import { ChevronDown, type LucideIcon } from "lucide-react";
import { buttonClasses, type ButtonVariant } from "@/components/ui/Button";
import { cn } from "@/lib/cn";

export const PREVIEW_TIP = "Interface preview. Functionality not yet implemented.";

export type Control =
  | { t: "text"; label: string; placeholder?: string; multiline?: boolean }
  | { t: "number"; label: string; placeholder?: string; unit?: string }
  | { t: "select"; label: string; options: string[] }
  | { t: "chips"; label?: string; options: string[]; multi?: boolean }
  | { t: "slider"; label: string; min: number; max: number; step?: number; initial: number; unit?: string }
  | { t: "toggle"; label: string }
  | { t: "color"; label: string }
  | { t: "readouts"; items: string[] }
  | { t: "swatches"; count: number }
  | { t: "placeholder"; icon: LucideIcon; title: string; hint?: string; shape?: "video" | "wide" | "tracks" | "wave" }
  | { t: "empty"; text: string };

export interface ExtraGreatFeaturesSection {
  title: string;
  controls: Control[];
}

/** An intentionally inactive action button: focusable and labelled, but with no handler at all. */
export function ExtraGreatFeaturesAction({
  children,
  variant = "outline",
  icon: Icon,
}: {
  children: ReactNode;
  variant?: ButtonVariant;
  icon?: LucideIcon;
}) {
  return (
    <span title={PREVIEW_TIP} className="inline-flex cursor-not-allowed">
      <button
        type="button"
        aria-disabled="true"
        className={buttonClasses(variant, "md", "pointer-events-none opacity-50 shadow-none")}
      >
        {Icon ? <Icon className="h-4 w-4" aria-hidden /> : null}
        {children}
        <span className="sr-only"> — {PREVIEW_TIP}</span>
      </button>
    </span>
  );
}

export function ActionBar({ actions, primary }: { actions: string[]; primary?: string }) {
  return (
    <div className="flex flex-wrap items-center gap-2 rounded-[var(--radius-card)] border border-line bg-ink-1 p-3">
      {actions.map((a) => (
        <ExtraGreatFeaturesAction key={a} variant={a === primary ? "primary" : "outline"}>
          {a}
        </ExtraGreatFeaturesAction>
      ))}
      <span className="ml-auto hidden text-xs text-fg-subtle sm:block">Interface preview — actions are inactive</span>
    </div>
  );
}

/** Collapsible settings category. */
export function SectionCard({
  title,
  defaultOpen = false,
  children,
}: {
  title: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  return (
    <section className="rounded-xl border border-line bg-ink-1">
      <h3>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
          className="flex w-full items-center justify-between gap-3 rounded-xl px-4 py-3 text-left text-sm font-semibold hover:text-violet"
        >
          {title}
          <ChevronDown
            aria-hidden
            className={cn("h-4 w-4 shrink-0 text-fg-subtle transition-transform", open && "rotate-180")}
          />
        </button>
      </h3>
      {open ? (
        <div id={id} className="space-y-4 border-t border-line px-4 py-4">
          {children}
        </div>
      ) : null}
    </section>
  );
}

const labelCls = "text-xs font-medium text-fg-muted";

function Chips({ label, options, multi }: { label?: string; options: string[]; multi?: boolean }) {
  const [on, setOn] = useState<string[]>([]);
  const toggle = (o: string) =>
    setOn((cur) => (cur.includes(o) ? cur.filter((x) => x !== o) : multi ? [...cur, o] : [o]));
  return (
    <div role="group" aria-label={label ?? "Options"}>
      {label ? <p className={labelCls}>{label}</p> : null}
      <div className={cn("flex flex-wrap gap-1.5", label && "mt-1.5")}>
        {options.map((o) => {
          const active = on.includes(o);
          return (
            <button
              key={o}
              type="button"
              aria-pressed={active}
              onClick={() => toggle(o)}
              className={cn(
                "rounded-lg border px-2.5 py-1.5 text-xs transition-colors",
                active
                  ? "border-maroon-line bg-maroon-2 text-violet"
                  : "border-line bg-ink-2 text-fg-muted hover:border-line-strong hover:text-fg",
              )}
            >
              {o}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function Slider({ c }: { c: Extract<Control, { t: "slider" }> }) {
  const [v, setV] = useState(c.initial);
  const id = useId();
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className={labelCls}>
          {c.label}
        </label>
        <span className="font-mono text-[0.6875rem] text-fg-subtle tabular-nums">
          {v}
          {c.unit ?? ""}
        </span>
      </div>
      <input
        id={id}
        type="range"
        min={c.min}
        max={c.max}
        step={c.step ?? 1}
        value={v}
        onChange={(e) => setV(Number(e.target.value))}
        className="mt-1.5 h-1.5 w-full cursor-pointer accent-[var(--color-accent)]"
      />
    </div>
  );
}

function Toggle({ label }: { label: string }) {
  const [on, setOn] = useState(false);
  return (
    <div className="flex items-center justify-between gap-3">
      <span className={labelCls}>{label}</span>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={label}
        onClick={() => setOn((o) => !o)}
        className={cn(
          "relative h-5 w-9 shrink-0 rounded-full border transition-colors",
          on ? "border-accent bg-accent" : "border-line-strong bg-ink-3",
        )}
      >
        <span
          aria-hidden
          className={cn(
            "absolute top-0.5 left-0.5 h-3.5 w-3.5 rounded-full transition-transform",
            on ? "translate-x-4 bg-accent-ink" : "bg-fg-muted",
          )}
        />
      </button>
    </div>
  );
}

function Labeled({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className={labelCls}>
        {label}
      </label>
      <div className="mt-1.5">{children(id)}</div>
    </div>
  );
}

function Placeholder({ c }: { c: Extract<Control, { t: "placeholder" }> }) {
  const Icon = c.icon;
  const shape = c.shape ?? "wide";
  return (
    <div
      className={cn(
        "relative flex flex-col items-center justify-center overflow-hidden rounded-xl border border-dashed border-line-strong bg-ink-2/40 px-4 text-center",
        shape === "video" ? "mx-auto aspect-[9/16] w-full max-w-52" : "min-h-32 py-6",
      )}
    >
      {shape === "tracks" ? (
        <div aria-hidden className="absolute inset-x-3 top-3 space-y-1.5 opacity-60">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-5 rounded border border-line bg-ink-2" />
          ))}
        </div>
      ) : null}
      {shape === "wave" ? <div aria-hidden className="absolute inset-x-4 top-1/2 h-px bg-line-strong" /> : null}
      <div className={cn("relative flex flex-col items-center", shape === "tracks" && "mt-20")}>
        <Icon className="h-5 w-5 text-fg-subtle" aria-hidden />
        <p className="mt-2 text-sm font-medium">{c.title}</p>
        {c.hint ? <p className="mt-0.5 max-w-xs text-xs text-fg-subtle">{c.hint}</p> : null}
      </div>
    </div>
  );
}

export function ControlView({ c }: { c: Control }) {
  switch (c.t) {
    case "text":
      return (
        <Labeled label={c.label}>
          {(id) =>
            c.multiline ? (
              <textarea id={id} className="field min-h-20 text-sm" placeholder={c.placeholder} />
            ) : (
              <input id={id} className="field text-sm" placeholder={c.placeholder} autoComplete="off" />
            )
          }
        </Labeled>
      );
    case "number":
      return (
        <Labeled label={c.unit ? `${c.label} (${c.unit})` : c.label}>
          {(id) => <input id={id} type="number" className="field text-sm" placeholder={c.placeholder ?? "—"} />}
        </Labeled>
      );
    case "select":
      return (
        <Labeled label={c.label}>
          {(id) => (
            <select id={id} className="field text-sm" defaultValue="">
              <option value="">Not set</option>
              {c.options.map((o) => (
                <option key={o}>{o}</option>
              ))}
            </select>
          )}
        </Labeled>
      );
    case "chips":
      return <Chips label={c.label} options={c.options} multi={c.multi} />;
    case "slider":
      return <Slider c={c} />;
    case "toggle":
      return <Toggle label={c.label} />;
    case "color":
      return (
        <Labeled label={c.label}>
          {(id) => (
            <input
              id={id}
              type="color"
              defaultValue="#f5f5f7"
              className="h-9 w-16 cursor-pointer rounded-lg border border-line bg-ink-1 p-1"
            />
          )}
        </Labeled>
      );
    case "readouts":
      return (
        <dl className="grid grid-cols-2 gap-2">
          {c.items.map((label) => (
            <div key={label} className="rounded-lg border border-line bg-ink-2/50 px-3 py-2">
              <dt className="text-[0.6875rem] text-fg-subtle">{label}</dt>
              <dd className="font-mono text-sm text-fg-muted" aria-label="No data">
                —
              </dd>
            </div>
          ))}
        </dl>
      );
    case "swatches":
      return (
        <div className="flex gap-2" aria-label="Empty palette">
          {Array.from({ length: c.count }, (_, i) => (
            <span key={i} className="h-9 w-9 rounded-lg border border-dashed border-line-strong bg-ink-2/40" />
          ))}
        </div>
      );
    case "placeholder":
      return <Placeholder c={c} />;
    case "empty":
      return <p className="rounded-lg border border-dashed border-line px-3 py-4 text-center text-xs text-fg-subtle">{c.text}</p>;
  }
}
