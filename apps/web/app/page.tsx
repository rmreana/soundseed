import Link from "next/link";
import { ArrowRight, AudioWaveform, Clapperboard, Lightbulb, Upload, ShieldCheck, HardDrive, Pencil } from "lucide-react";
import { buttonClasses } from "@/components/ui/Button";

const STEPS = [
  {
    icon: Upload,
    title: "Upload",
    body: "Drop in one finished track (MP3, WAV or M4A). It's validated and stored on your machine.",
  },
  {
    icon: AudioWaveform,
    title: "Analysis",
    body: "Tempo, energy curve, structure and mood are measured, and the strongest 5–30 second excerpts are proposed.",
  },
  {
    icon: Lightbulb,
    title: "Concepts",
    body: "Each excerpt is matched with an audience hypothesis and a short-form format: hook, storyboard, caption, hashtags.",
  },
  {
    icon: Clapperboard,
    title: "Videos",
    body: "Vertical 9:16 videos are rendered locally with FFmpeg and checked with a transparent heuristic review.",
  },
];

const PRINCIPLES = [
  {
    icon: HardDrive,
    title: "Local-first",
    body: "Your unreleased music stays on your computer. Nothing leaves it unless you configure a provider and opt in per campaign.",
  },
  {
    icon: ShieldCheck,
    title: "Honest labels",
    body: "Every concept and visual says how it was made — local template, your upload, stock, or AI — and scores are labeled as heuristics.",
  },
  {
    icon: Pencil,
    title: "You stay in control",
    body: "Adjust excerpts on the waveform, edit hooks, captions and on-screen text, then re-render only what changed.",
  },
];

/** Decorative waveform bars (deterministic, aria-hidden; not data). */
function HeroWave() {
  const bars = Array.from({ length: 72 }, (_, i) => {
    const v = Math.abs(Math.sin(i * 0.37) * 0.6 + Math.sin(i * 0.11) * 0.4);
    return 0.15 + v * 0.85;
  });
  return (
    <svg viewBox="0 0 720 120" className="h-24 w-full sm:h-32" aria-hidden preserveAspectRatio="none">
      {bars.map((v, i) => {
        const h = v * 110;
        const inRegion = i >= 30 && i < 46;
        return (
          <rect
            key={i}
            x={i * 10}
            y={(120 - h) / 2}
            width="5"
            height={h}
            rx="2.5"
            fill={inRegion ? "#d4ff3a" : "#3a3a46"}
          />
        );
      })}
      <rect x="296" y="0" width="164" height="120" rx="10" fill="rgb(212 255 58 / 0.07)" stroke="rgb(212 255 58 / 0.5)" />
    </svg>
  );
}

export default function LandingPage() {
  return (
    <div className="space-y-28">
      <section className="animate-fade-up pt-6 sm:pt-14">
        <p className="mb-6 inline-flex items-center gap-2 rounded-full border border-line bg-ink-1 px-3 py-1 text-xs text-fg-muted">
          <span className="h-1.5 w-1.5 rounded-full bg-accent" aria-hidden />
          Short-form video campaigns for artists and labels
        </p>
        <h1 className="max-w-4xl text-5xl leading-[0.95] font-bold sm:text-7xl lg:text-8xl">
          Turn one song into an <span className="text-accent">entire campaign.</span>
        </h1>
        <p className="mt-8 max-w-2xl text-lg text-fg-muted sm:text-xl">
          Soundseed listens to your track, finds the moments worth posting, and turns them into a set of distinct
          vertical videos — each with a hook, a storyboard, a caption and a clear reason to exist.
        </p>
        <div className="mt-10 flex flex-wrap gap-3">
          <Link href="/campaigns/new" className={buttonClasses("primary", "lg")}>
            Create a campaign
            <ArrowRight className="h-4 w-4" aria-hidden />
          </Link>
          <Link href="/campaigns" className={buttonClasses("outline", "lg")}>
            View campaigns
          </Link>
        </div>
        <div className="mt-16 rounded-[var(--radius-card)] border border-line bg-ink-1/60 p-6 sm:p-8">
          <HeroWave />
        </div>
      </section>

      <section aria-labelledby="how">
        <p className="mb-2 text-xs font-semibold tracking-[0.18em] text-fg-subtle uppercase">How it works</p>
        <h2 id="how" className="max-w-2xl text-3xl font-semibold sm:text-4xl">
          From one upload to a campaign you can test.
        </h2>
        <ol className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map((s, i) => (
            <li key={s.title} className="group relative rounded-[var(--radius-card)] border border-line bg-ink-1 p-6">
              <div className="mb-6 flex items-center justify-between">
                <span className="grid h-11 w-11 place-items-center rounded-2xl bg-ink-3 text-accent transition-colors group-hover:bg-accent group-hover:text-accent-ink">
                  <s.icon className="h-5 w-5" aria-hidden />
                </span>
                <span className="font-display text-sm text-fg-subtle">0{i + 1}</span>
              </div>
              <h3 className="text-xl font-semibold">{s.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{s.body}</p>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="principles" className="grid gap-10 lg:grid-cols-[1fr_2fr]">
        <div>
          <p className="mb-2 text-xs font-semibold tracking-[0.18em] text-fg-subtle uppercase">Built for trust</p>
          <h2 id="principles" className="text-3xl font-semibold sm:text-4xl">
            Creative help, without the hype.
          </h2>
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          {PRINCIPLES.map((p) => (
            <div key={p.title} className="rounded-[var(--radius-card)] border border-line bg-ink-1 p-6">
              <p.icon className="h-5 w-5 text-violet" aria-hidden />
              <h3 className="mt-4 text-lg font-semibold">{p.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{p.body}</p>
            </div>
          ))}
        </div>
      </section>

      <section className="rounded-[2rem] border border-accent/30 bg-gradient-to-br from-accent/15 via-ink-1 to-violet/10 p-10 text-center sm:p-16">
        <h2 className="text-3xl font-semibold sm:text-5xl">Your next release deserves more than one post.</h2>
        <Link href="/campaigns/new" className={buttonClasses("primary", "lg", "mt-8")}>
          Start with a song
          <ArrowRight className="h-4 w-4" aria-hidden />
        </Link>
      </section>
    </div>
  );
}
