import Link from "next/link";
import { AudioWaveform, Clapperboard, FileText, Folder, Hash, Sparkles, Upload } from "lucide-react";
import { buttonClasses } from "@/components/ui/Button";

const STEPS = [
  {
    title: "Upload a song",
    body: "Add the version you plan to release. Soundseed measures tempo, energy, structure, vocals and mood, and proposes the strongest 5–30 second excerpts.",
  },
  {
    title: "Choose your angle",
    body: "Review audience hypotheses and creative concepts — hook, storyboard, caption, hashtags. Edit any of them or regenerate one concept.",
  },
  {
    title: "Review your edits",
    body: "Preview the rendered 9:16 videos with the song synced in, check the heuristic review, re-render what changed and download.",
  },
];

const KIT = [
  { title: "Track analysis", body: "Tempo, energy curve, sections, vocal activity, mood and ranked excerpts you can adjust." },
  { title: "Creative concepts", body: "Audience hypotheses with hooks, storyboards and creative angles for each excerpt." },
  { title: "Short-form videos", body: "Vertical videos cut to the song for TikTok, Instagram Reels and YouTube Shorts." },
  { title: "Post copy", body: "A caption and hashtags with every concept, ready to copy." },
];

/** Decorative example waveform (deterministic, aria-hidden; not data). */
function ExampleWave() {
  const n = 120;
  const bars = Array.from({ length: n }, (_, i) => {
    const v = Math.abs(Math.sin(i * 0.53) * 0.55 + Math.sin(i * 0.17) * 0.35 + Math.sin(i * 1.7) * 0.1);
    return 0.12 + v * 0.88;
  });
  const hi = (i: number) => (i >= 22 && i < 42) || (i >= 78 && i < 95);
  return (
    <svg viewBox={`0 0 ${n * 5} 100`} className="h-20 w-full sm:h-24" aria-hidden preserveAspectRatio="none">
      <rect x={22 * 5 - 2} y="4" width={20 * 5 + 2} height="92" rx="4" fill="#44202f" />
      <rect x={78 * 5 - 2} y="4" width={17 * 5 + 2} height="92" rx="4" fill="#44202f" />
      {bars.map((v, i) => {
        const h = v * (hi(i) ? 86 : 52);
        return <rect key={i} x={i * 5} y={(100 - h) / 2} width="1.6" height={h} fill={hi(i) ? "#f472b6" : "#6b6b74"} />;
      })}
    </svg>
  );
}

export default function LandingPage() {
  return (
    <div className="space-y-28">
      <section className="animate-fade-up pt-4 text-center sm:pt-8">
        <p className="page-tag">
          <Sparkles className="h-3 w-3" aria-hidden />
          Music campaign studio
        </p>
        <h1 className="mt-8 text-6xl leading-[0.95] font-bold sm:text-8xl">One song.</h1>
        <p className="serif-accent mt-2 text-6xl leading-[1] sm:text-8xl">A whole campaign.</p>
        <p className="mx-auto mt-8 max-w-xl text-lg text-fg-muted">
          Turn a single track into audience ideas, creative concepts and ready-to-post videos for TikTok, Instagram
          Reels and YouTube Shorts.
        </p>
        <div className="mt-8 flex flex-wrap justify-center gap-3">
          <Link href="/campaigns/new" className={buttonClasses("primary", "lg")}>
            <Upload className="h-4 w-4" aria-hidden />
            Start with a single track
          </Link>
          <Link href="/campaigns" className={buttonClasses("outline", "lg")}>
            View projects
          </Link>
        </div>

        <div className="mt-16 overflow-hidden rounded-[var(--radius-card)] border border-line bg-ink-1 text-left">
          <div className="flex items-center justify-between border-b border-line px-5 py-3.5 text-sm">
            <span className="flex items-center gap-2 text-fg-muted">
              <Folder className="h-4 w-4" aria-hidden />
              Projects <span className="text-fg-subtle">/</span> <span className="text-fg">Neon Afterglow</span>
            </span>
            <span className="page-tag !py-0.5">Example campaign</span>
          </div>
          <div className="grid lg:grid-cols-[1.4fr_1fr]">
            <div className="border-line p-5 lg:border-r">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="grid h-10 w-10 place-items-center rounded-lg bg-maroon-2 text-violet">
                    <AudioWaveform className="h-4 w-4" aria-hidden />
                  </span>
                  <div>
                    <p className="font-semibold">soundseed-demo-track.wav</p>
                    <p className="text-sm text-fg-muted">1:16 · original demo track</p>
                  </div>
                </div>
                <span className="rounded-md border border-line bg-ink-3 px-2 py-0.5 font-mono text-[0.6875rem] text-fg-muted">
                  ANALYZED
                </span>
              </div>
              <div className="mt-4 rounded-lg border border-line bg-ink-0 px-3 pt-3 pb-2">
                <ExampleWave />
                <div className="mt-1 flex justify-between font-mono text-[0.6875rem] text-fg-subtle">
                  <span>0:00</span>
                  <span>0:19</span>
                  <span>0:38</span>
                  <span>0:57</span>
                  <span>1:16</span>
                </div>
              </div>
              <div className="mt-3 flex gap-2">
                <span className="rounded-md bg-maroon-2 px-2 py-1 font-mono text-[0.6875rem] text-violet">Excerpt · chorus</span>
                <span className="rounded-md bg-maroon-2 px-2 py-1 font-mono text-[0.6875rem] text-violet">Excerpt · build</span>
              </div>
            </div>
            <div className="p-5">
              <p className="eyebrow">Campaign kit</p>
              <ul className="mt-3 space-y-2.5">
                {[
                  { icon: FileText, t: "Creative strategy", d: "Audience hypotheses and creative angles" },
                  { icon: Clapperboard, t: "Short-form videos", d: "9:16 edits with the song synced in" },
                  { icon: Hash, t: "Captions & hashtags", d: "Post copy with every concept" },
                ].map((k) => (
                  <li key={k.t} className="flex items-center gap-3 rounded-lg border border-line px-3 py-2.5">
                    <span className="grid h-8 w-8 place-items-center rounded-md bg-maroon-2 text-violet">
                      <k.icon className="h-4 w-4" aria-hidden />
                    </span>
                    <span>
                      <span className="block text-sm font-semibold">{k.t}</span>
                      <span className="block text-xs text-fg-muted">{k.d}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      </section>

      <section id="how" aria-labelledby="how-title">
        <p className="eyebrow">How it works</p>
        <h2 id="how-title" className="mt-3 text-4xl font-bold sm:text-5xl">
          From upload to ready-to-post
        </h2>
        <p className="mt-3 text-fg-muted">Start with one track. Review each step before you download.</p>
        <ol className="mt-8 grid gap-4 md:grid-cols-3">
          {STEPS.map((s, i) => (
            <li key={s.title} className="rounded-[var(--radius-card)] border border-line bg-ink-1 p-6">
              <span className="num-chip">0{i + 1}</span>
              <h3 className="mt-4 text-xl font-semibold tracking-tight">{s.title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-fg-muted">{s.body}</p>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="kit-title" className="grid gap-10 border-t border-line pt-14 lg:grid-cols-2">
        <div>
          <p className="eyebrow">What you get</p>
          <h2 id="kit-title" className="mt-3 text-4xl font-bold sm:text-5xl">
            A campaign kit
          </h2>
          <p className="serif-accent mt-3 text-4xl sm:text-5xl">for your release.</p>
          <p className="mt-5 max-w-md text-fg-muted">
            For independent artists and label teams. Runs on your computer: your unreleased music stays local unless
            you turn on a provider for a campaign. Every concept and visual says how it was made.
          </p>
        </div>
        <ul className="divide-y divide-line overflow-hidden rounded-[var(--radius-card)] border border-line bg-ink-1">
          {KIT.map((k) => (
            <li key={k.title} className="px-6 py-5">
              <h3 className="font-semibold tracking-tight">{k.title}</h3>
              <p className="mt-1 text-sm text-fg-muted">{k.body}</p>
            </li>
          ))}
        </ul>
      </section>

      <section className="rounded-[var(--radius-card)] border border-maroon-line bg-maroon px-6 py-14 text-center">
        <h2 className="text-3xl font-bold sm:text-4xl">Ready to promote your next release?</h2>
        <p className="mt-3 text-fg-muted">Upload one song to find the moments worth sharing.</p>
        <Link href="/campaigns/new" className={buttonClasses("primary", "lg", "mt-7")}>
          <Upload className="h-4 w-4" aria-hidden />
          Upload
        </Link>
      </section>
    </div>
  );
}
