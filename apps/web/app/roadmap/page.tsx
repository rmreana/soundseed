import { Card } from "@/components/ui/Card";
import { cn } from "@/lib/cn";

const WEEKS = [
  {
    title: "Define your sound",
    body: "Write one sentence that describes your sound, the feeling it leaves, and who it’s for. Use that sentence to guide your visuals and copy.",
    outcome: "One artist statement",
  },
  {
    title: "Test two creative angles",
    body: "Make one chorus-led clip for late-night listeners and one studio clip for fans who like seeing how a song was made.",
    outcome: "Two short-form clips",
  },
  {
    title: "Build a release rhythm",
    body: "Schedule a teaser, a release-day post, and one follow-up. Reuse the strongest clip on a second platform.",
    outcome: "Three-post schedule",
  },
  {
    title: "Review and choose what to repeat",
    body: "Compare saves, rewatches, and profile visits. Note which hook drew people in and carry that idea into your next release.",
    outcome: "One lesson and a next experiment",
  },
];

const DIRECTION = [
  ["Sound", "Dream pop with a slow build and a chorus that opens up."],
  ["Audience", "Late-night playlist listeners and fans of intimate studio clips."],
  ["Creative direction", "Pair nighttime visuals with honest, unpolished footage from the studio."],
];

/** Static artist-development roadmap. Presentation only: no data is loaded or saved. */
export default function RoadmapPage() {
  return (
    <div className="animate-fade-up">
      <p className="eyebrow">Artist development</p>
      <h1 className="mt-4 text-5xl leading-[1.05] font-bold sm:text-6xl">
        Artist <span className="serif-accent">roadmap</span>
      </h1>
      <p className="mt-4 max-w-2xl text-fg-muted">
        Define what you want to be known for, then test that direction with your next release.
      </p>

      <div className="mt-10 grid gap-6 lg:grid-cols-[1fr_24rem] lg:items-start">
        <Card className="overflow-hidden">
          <h2 className="px-6 py-5 text-xl font-semibold">Your next four weeks</h2>
          <ol>
            {WEEKS.map((w, i) => (
              <li key={w.title} className={cn("flex gap-4 border-t border-line px-6 py-5", i === 0 && "bg-maroon")}>
                <div
                  className={cn(
                    "grid h-12 w-12 shrink-0 place-items-center rounded-lg border text-center font-mono",
                    i === 0 ? "border-maroon-line bg-maroon-2 text-violet" : "border-line bg-ink-2 text-fg",
                  )}
                >
                  <span>
                    <span className="block text-[0.5625rem] tracking-widest text-fg-subtle uppercase">Week</span>
                    <span className="block text-sm">0{i + 1}</span>
                  </span>
                </div>
                <div className="min-w-0">
                  <h3 className="flex flex-wrap items-center gap-2.5 font-semibold">
                    {w.title}
                    {i === 0 ? (
                      <span className="rounded-md border border-maroon-line bg-maroon-2 px-2 py-0.5 font-mono text-[0.625rem] font-normal tracking-widest text-violet uppercase">
                        Start here
                      </span>
                    ) : null}
                  </h3>
                  <p className="mt-1.5 text-sm text-fg-muted">{w.body}</p>
                  <p className="mt-1.5 text-sm text-violet">Outcome: {w.outcome}</p>
                </div>
              </li>
            ))}
          </ol>
        </Card>

        <div className="space-y-4">
          <Card className="p-6">
            <p className="eyebrow">Artist direction · suggestion</p>
            <h2 className="mt-3 text-2xl font-semibold">Dream pop after dark</h2>
            <dl className="mt-4 space-y-4">
              {DIRECTION.map(([k, v]) => (
                <div key={k}>
                  <dt className="text-sm font-semibold">{k}</dt>
                  <dd className="mt-1 text-sm text-fg-muted">{v}</dd>
                </div>
              ))}
            </dl>
          </Card>
          <div className="rounded-[var(--radius-card)] border border-maroon-line bg-maroon p-6">
            <h2 className="text-lg font-semibold">Want a clearer direction?</h2>
            <p className="mt-2 text-sm text-fg-muted">
              Explore sample audience insights and creative ideas for a release.
            </p>
            <button type="button" className="mt-3 text-left text-sm font-semibold text-violet hover:text-accent-strong">
              Find artists with a similar sound and see how they promote their releases.
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
