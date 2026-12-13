"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState, type DragEvent, type FormEvent } from "react";
import { ArrowLeft, CheckCircle2, FileAudio, ImagePlus, Info, Loader2, Upload, X } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { useCapabilities, hasLiveProvider } from "@/components/CapabilitiesProvider";
import { Button, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Field } from "@/components/ui/Field";
import { Progress } from "@/components/ui/Progress";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { useToast } from "@/components/ui/Toast";
import { cn } from "@/lib/cn";
import { formatBytes, formatTime, PLATFORM_LABEL } from "@/lib/format";
import {
  ASSET_EXTENSIONS,
  AUDIO_EXTENSIONS,
  checkAssetFile,
  checkAudioFile,
  DEFAULT_MAX_UPLOAD_MB,
  MAX_ASSETS,
  toCampaignCreate,
  validateCampaignForm,
  type CampaignFormValues,
  type FormErrors,
} from "@/lib/validation";
import { LIMITS, PLATFORMS, type Platform } from "@/types/api";
import { languageHint } from "@/lib/language";

const LANGUAGES: Array<[string, string]> = [
  ["", "Not specified"],
  ["en", "English"],
  ["es", "Spanish"],
  ["pt", "Portuguese"],
  ["fr", "French"],
  ["de", "German"],
  ["it", "Italian"],
  ["nl", "Dutch"],
  ["sv", "Swedish"],
  ["pl", "Polish"],
  ["ro", "Romanian"],
  ["tr", "Turkish"],
  ["ar", "Arabic"],
  ["hi", "Hindi"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
  ["zh", "Chinese"],
];

const OBJECTIVES = [
  "Grow awareness for a new release",
  "Drive pre-saves before release",
  "Push streams of the chorus",
  "Introduce the artist to new listeners",
];

// Display-only for now: the selection is kept in local state and is not sent to the API.
const STYLES = ["Cinematic", "Lo-fi", "Performance", "Lyric-led", "Abstract"] as const;
type Style = (typeof STYLES)[number];

type SubmitPhase =
  | { kind: "idle" }
  | { kind: "creating" }
  | { kind: "track"; progress: number }
  | { kind: "assets"; index: number; total: number; progress: number }
  | { kind: "starting" }
  | { kind: "error"; error: unknown; campaignId: string | null };

const INITIAL: CampaignFormValues = {
  song_title: "",
  artist_name: "",
  genre: "",
  language: "",
  objective: "",
  target_platforms: ["TIKTOK"],
  audience_notes: "",
  creative_preferences: "",
  lyrics: "",
  desired_video_count: 3,
  external_providers_consent: false,
};

export default function NewCampaignPage() {
  const router = useRouter();
  const toast = useToast();
  const { capabilities, unreachable } = useCapabilities();
  const maxMb = capabilities?.limits.max_upload_size_mb ?? DEFAULT_MAX_UPLOAD_MB;
  const maxDuration = capabilities?.limits.max_audio_duration_seconds ?? null;
  const maxVideos = Math.min(5, capabilities?.limits.max_campaign_videos ?? 5);
  const consentAllowed = hasLiveProvider(capabilities);

  const [values, setValues] = useState<CampaignFormValues>(INITIAL);
  const [errors, setErrors] = useState<FormErrors>({});
  const [track, setTrack] = useState<File | null>(null);
  const [trackUrl, setTrackUrl] = useState<string | null>(null);
  const [trackDuration, setTrackDuration] = useState<number | null>(null);
  const [assets, setAssets] = useState<File[]>([]);
  const [assetError, setAssetError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [phase, setPhase] = useState<SubmitPhase>({ kind: "idle" });
  const [style, setStyle] = useState<Style>("Cinematic");
  const fileInput = useRef<HTMLInputElement>(null);
  const assetInput = useRef<HTMLInputElement>(null);

  const busy = phase.kind !== "idle" && phase.kind !== "error";

  // Revoke local blob preview URLs.
  useEffect(() => {
    return () => {
      if (trackUrl) URL.revokeObjectURL(trackUrl);
    };
  }, [trackUrl]);

  const set = <K extends keyof CampaignFormValues>(k: K, v: CampaignFormValues[K]) => {
    setValues((s) => ({ ...s, [k]: v }));
    if (errors[k]) setErrors((e) => ({ ...e, [k]: undefined }));
  };

  const pickTrack = (file: File | undefined) => {
    if (!file) return;
    const problem = checkAudioFile(file, maxMb);
    if (problem) {
      setErrors((e) => ({ ...e, track: problem }));
      return;
    }
    setErrors((e) => ({ ...e, track: undefined }));
    setTrack(file);
    setTrackDuration(null);
    setTrackUrl(URL.createObjectURL(file));
    if (!values.song_title) {
      const base = file.name.replace(/\.[^.]+$/, "").replace(/[_]+/g, " ").trim().slice(0, LIMITS.SHORT_TEXT);
      if (base) set("song_title", base);
    }
  };

  const addAssets = (files: FileList | null) => {
    if (!files) return;
    const next = [...assets];
    const problems: string[] = [];
    for (const f of Array.from(files)) {
      if (next.length >= MAX_ASSETS) {
        problems.push(`Up to ${MAX_ASSETS} files.`);
        break;
      }
      const p = checkAssetFile(f, maxMb);
      if (p) problems.push(`${f.name}: ${p}`);
      else next.push(f);
    }
    setAssets(next);
    setAssetError(problems.length ? problems.join(" ") : null);
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    pickTrack(e.dataTransfer.files?.[0]);
  };

  const durationError =
    maxDuration != null && trackDuration != null && trackDuration > maxDuration
      ? `This track is ${formatTime(trackDuration)} long; the limit is ${formatTime(maxDuration)}.`
      : null;

  const togglePlatform = (p: Platform) => {
    const has = values.target_platforms.includes(p);
    set("target_platforms", has ? values.target_platforms.filter((x) => x !== p) : [...values.target_platforms, p]);
  };

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const errs = validateCampaignForm(values, { maxVideos, consentAllowed });
    if (!track) errs.track = "Add the song you want to promote.";
    else if (durationError) errs.track = durationError;
    setErrors(errs);
    if (Object.values(errs).some(Boolean)) {
      toast.error("Please fix the highlighted fields.");
      const first = document.querySelector<HTMLElement>("[aria-invalid='true'], [data-invalid='true']");
      first?.focus();
      return;
    }
    if (!track) return;

    // After a partial failure (e.g. the track was rejected) the campaign already exists: reuse it instead of
    // creating a duplicate. Its fields are updated with the current form values.
    let campaignId: string | null = phase.kind === "error" ? phase.campaignId : null;
    try {
      setPhase({ kind: "creating" });
      const campaign = campaignId
        ? await api.updateCampaign(campaignId, toCampaignCreate(values))
        : await api.createCampaign(toCampaignCreate(values));
      campaignId = campaign.id;

      setPhase({ kind: "track", progress: 0 });
      try {
        await api.uploadTrack(campaign.id, track, {
          onProgress: (p) => setPhase({ kind: "track", progress: p }),
        });
      } catch (err) {
        // Point at the song field: the user needs to pick a different file.
        if (err instanceof ApiError && err.status !== 0) {
          setErrors((e) => ({ ...e, track: err.message }));
          setTrack(null);
          setTrackUrl(null);
        }
        throw err;
      }

      const failedAssets: string[] = [];
      for (let i = 0; i < assets.length; i++) {
        const a = assets[i]!;
        setPhase({ kind: "assets", index: i, total: assets.length, progress: 0 });
        try {
          await api.uploadAsset(campaign.id, a, {
            onProgress: (p) => setPhase({ kind: "assets", index: i, total: assets.length, progress: p }),
          });
        } catch (err) {
          failedAssets.push(`${a.name}: ${err instanceof ApiError ? err.message : "upload failed"}`);
        }
      }
      if (failedAssets.length) toast.error("Some visuals were not accepted", failedAssets.join(" · "));

      setPhase({ kind: "starting" });
      await api.runPipeline(campaign.id, {});
      toast.success("Campaign started", "Analysis is running on your machine.");
      router.push(`/campaigns/${campaign.id}`);
    } catch (err) {
      setPhase({ kind: "error", error: err, campaignId });
    }
  };

  const phaseLabel = useMemo(() => {
    switch (phase.kind) {
      case "creating":
        return "Creating campaign…";
      case "track":
        return `Uploading track… ${Math.round(phase.progress * 100)}%`;
      case "assets":
        return `Uploading visual ${phase.index + 1} of ${phase.total}… ${Math.round(phase.progress * 100)}%`;
      case "starting":
        return "Starting the pipeline…";
      default:
        return null;
    }
  }, [phase]);

  return (
    <div className="animate-fade-up">
      <Link href="/campaigns" className="mb-6 inline-flex items-center gap-1.5 text-sm text-fg hover:text-violet">
        <ArrowLeft className="h-4 w-4 text-violet" aria-hidden />
        Back to Projects
      </Link>
      <div>
        <p className="page-tag">Upload</p>
      </div>
      <h1 className="mt-6 text-5xl leading-[1.05] font-bold sm:text-7xl">
        Start with <span className="serif-accent">one song.</span>
      </h1>
      <p className="mt-4 max-w-2xl text-fg-muted">
        Soundseed finds the track&apos;s strongest moments and builds a campaign around them. Everything except the
        song can be left blank.
      </p>

      <form onSubmit={onSubmit} noValidate className="mt-10 space-y-8">
        <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
          {/* Track */}
          <Card className="p-6 sm:p-8">
            <h2 className="text-xl font-semibold">The song</h2>
            <p className="mt-1 text-sm text-fg-muted">
              MP3, WAV or M4A · up to {maxMb} MB
              {maxDuration ? ` · up to ${formatTime(maxDuration)}` : ""}. The file is checked by content on upload.
            </p>
            <div className="mt-5">
              {!track ? (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragging(true);
                  }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={onDrop}
                  className={cn(
                    "flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-14 text-center transition-colors",
                    dragging ? "border-accent bg-accent-soft" : "border-maroon-line bg-maroon",
                    errors.track && "border-danger",
                  )}
                >
                  <div className="mb-4 grid h-14 w-14 place-items-center rounded-xl border border-maroon-line bg-maroon-2 text-violet">
                    <Upload className="h-6 w-6" aria-hidden />
                  </div>
                  <p className="text-xl font-semibold tracking-tight">Drag your track here</p>
                  <p className="mt-1 text-sm text-fg-muted">or</p>
                  <Button
                    className="mt-3"
                    variant="primary"
                    onClick={() => fileInput.current?.click()}
                    data-invalid={errors.track ? "true" : undefined}
                    aria-describedby={errors.track ? "track-error" : undefined}
                  >
                    <Upload className="h-4 w-4" aria-hidden />
                    Choose audio file
                  </Button>
                  <div className="mt-4 flex gap-2" aria-hidden>
                    {["WAV", "MP3", "M4A"].map((f) => (
                      <span key={f} className="rounded-md border border-line bg-ink-2 px-2 py-0.5 font-mono text-[0.6875rem] text-fg-muted">
                        {f}
                      </span>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="flex flex-col gap-4 rounded-2xl border border-line bg-ink-2 p-4 sm:flex-row sm:items-center">
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    <div className="grid h-11 w-11 shrink-0 place-items-center rounded-xl bg-accent text-accent-ink">
                      <FileAudio className="h-5 w-5" aria-hidden />
                    </div>
                    <div className="min-w-0">
                      <p className="truncate font-medium">{track.name}</p>
                      <p className="text-xs text-fg-subtle">
                        {formatBytes(track.size)}
                        {trackDuration != null ? ` · ${formatTime(trackDuration)}` : ""}
                      </p>
                    </div>
                  </div>
                  {trackUrl ? (
                    <audio
                      controls
                      src={trackUrl}
                      preload="metadata"
                      aria-label="Local preview of the selected track"
                      onLoadedMetadata={(e) => {
                        const d = e.currentTarget.duration;
                        if (Number.isFinite(d)) setTrackDuration(d);
                      }}
                      className="h-10 w-full sm:w-72"
                    />
                  ) : null}
                  <Button
                    variant="ghost"
                    size="icon"
                    aria-label="Remove selected track"
                    disabled={busy}
                    onClick={() => {
                      setTrack(null);
                      setTrackUrl(null);
                      setTrackDuration(null);
                      if (fileInput.current) fileInput.current.value = "";
                    }}
                  >
                    <X className="h-4 w-4" aria-hidden />
                  </Button>
                </div>
              )}
              <input
                ref={fileInput}
                type="file"
                accept={[...AUDIO_EXTENSIONS, "audio/mpeg", "audio/wav", "audio/mp4", "audio/x-m4a"].join(",")}
                className="sr-only"
                tabIndex={-1}
                aria-hidden
                onChange={(e) => pickTrack(e.target.files?.[0])}
              />
              {errors.track || durationError ? (
                <p id="track-error" className="mt-2 text-sm text-danger" role="alert">
                  {errors.track ?? durationError}
                </p>
              ) : null}
            </div>

            <div className="mt-6 grid gap-5 sm:grid-cols-2">
              <Field label="Song title" error={errors.song_title}>
                {({ id, describedBy, invalid }) => (
                  <input
                    id={id}
                    className="field"
                    value={values.song_title}
                    maxLength={LIMITS.SHORT_TEXT}
                    onChange={(e) => set("song_title", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                    required
                    autoComplete="off"
                  />
                )}
              </Field>
              <Field label="Artist" error={errors.artist_name}>
                {({ id, describedBy, invalid }) => (
                  <input
                    id={id}
                    className="field"
                    value={values.artist_name}
                    maxLength={LIMITS.SHORT_TEXT}
                    onChange={(e) => set("artist_name", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                    required
                    autoComplete="off"
                  />
                )}
              </Field>
              <Field label="Genre" optional error={errors.genre}>
                {({ id, describedBy, invalid }) => (
                  <input
                    id={id}
                    className="field"
                    placeholder="e.g. alt-pop, drill, afrobeats"
                    value={values.genre}
                    maxLength={LIMITS.SHORT_TEXT}
                    onChange={(e) => set("genre", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                    autoComplete="off"
                  />
                )}
              </Field>
              <Field label="Language" optional error={errors.language} hint={languageHint(values.language)}>
                {({ id, describedBy, invalid }) => (
                  <select
                    id={id}
                    className="field"
                    value={values.language}
                    onChange={(e) => set("language", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                  >
                    {LANGUAGES.map(([code, name]) => (
                      <option key={code} value={code}>
                        {name}
                      </option>
                    ))}
                  </select>
                )}
              </Field>
            </div>
            <Field
              className="mt-5"
              label="Lyrics"
              optional
              hint="Used to find themes and on-screen phrases. Never sent anywhere without your consent below."
              error={errors.lyrics}
              counter={{ value: values.lyrics.length, max: LIMITS.MAX_LYRICS_CHARS }}
            >
              {({ id, describedBy, invalid }) => (
                <textarea
                  id={id}
                  className="field min-h-32 font-mono text-sm"
                  value={values.lyrics}
                  onChange={(e) => set("lyrics", e.target.value)}
                  aria-invalid={invalid}
                  aria-describedby={describedBy}
                />
              )}
            </Field>
          </Card>
          <aside className="rounded-[var(--radius-card)] border border-line bg-ink-1 p-6 lg:self-start">
            <p className="eyebrow">Workflow</p>
            <h2 className="mt-2 text-2xl font-semibold">What happens next</h2>
            <ol className="mt-4 space-y-2.5">
              {[
                ["Track analysis", "Tempo, energy, sections, vocals and mood; ranked excerpts."],
                ["Strategy suggestions", "Audience hypotheses and creative concepts with hooks and captions."],
                ["Short-form videos", "9:16 videos rendered with the song synced in, ready to download."],
              ].map(([t, d], k) => (
                <li key={t} className="rounded-lg border border-line px-3.5 py-3">
                  <p className="flex items-baseline gap-2.5">
                    <span className="font-mono text-[0.6875rem] text-violet">0{k + 1}</span>
                    <span className="font-semibold">{t}</span>
                  </p>
                  <p className="mt-1 pl-7 text-sm text-fg-muted">{d}</p>
                </li>
              ))}
            </ol>
            <p className="mt-4 rounded-lg border border-line px-3.5 py-3 text-sm text-fg-muted">
              <span className="eyebrow mr-2">Upload tip</span>
              Use the version you intend to promote so edits sync with the released track.
            </p>
          </aside>
        </div>

        {/* Campaign */}
        <Card className="p-6 sm:p-8">
          <h2 className="text-xl font-semibold">The campaign</h2>
          <div className="mt-5 space-y-5">
            <Field
              label="Objective"
              optional
              error={errors.objective}
              counter={{ value: values.objective.length, max: LIMITS.MEDIUM_TEXT }}
            >
              {({ id, describedBy, invalid }) => (
                <>
                  <input
                    id={id}
                    className="field"
                    list="objective-suggestions"
                    placeholder="What should these videos achieve?"
                    value={values.objective}
                    onChange={(e) => set("objective", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                    autoComplete="off"
                  />
                  <datalist id="objective-suggestions">
                    {OBJECTIVES.map((o) => (
                      <option key={o} value={o} />
                    ))}
                  </datalist>
                </>
              )}
            </Field>

            <fieldset>
              <legend className="text-sm font-medium">Target platforms</legend>
              <div className="mt-2 flex flex-wrap gap-2">
                {PLATFORMS.map((p) => {
                  const on = values.target_platforms.includes(p);
                  return (
                    <label
                      key={p}
                      className={cn(
                        "flex cursor-pointer items-center gap-2 rounded-xl border px-4 py-2.5 text-sm transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent",
                        on ? "border-accent/50 bg-accent-soft text-fg" : "border-line bg-ink-1 text-fg-muted",
                      )}
                    >
                      <input
                        type="checkbox"
                        className="sr-only"
                        checked={on}
                        onChange={() => togglePlatform(p)}
                        data-invalid={errors.target_platforms ? "true" : undefined}
                      />
                      <span
                        aria-hidden
                        className={cn(
                          "grid h-4 w-4 place-items-center rounded border",
                          on ? "border-accent bg-accent text-accent-ink" : "border-line-strong",
                        )}
                      >
                        {on ? <CheckCircle2 className="h-3 w-3" /> : null}
                      </span>
                      {PLATFORM_LABEL[p]}
                    </label>
                  );
                })}
              </div>
              {errors.target_platforms ? (
                <p className="mt-1.5 text-xs text-danger">{errors.target_platforms}</p>
              ) : null}
            </fieldset>

            <fieldset>
              <legend className="text-sm font-medium">How many videos?</legend>
              <div className="mt-2 inline-flex rounded-xl border border-line bg-ink-1 p-1" role="radiogroup">
                {Array.from({ length: maxVideos }, (_, i) => i + 1).map((n) => (
                  <label
                    key={n}
                    className={cn(
                      "grid h-10 w-12 cursor-pointer place-items-center rounded-lg text-sm font-medium transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent",
                      values.desired_video_count === n ? "bg-accent text-accent-ink" : "text-fg-muted hover:text-fg",
                    )}
                  >
                    <input
                      type="radio"
                      name="video-count"
                      className="sr-only"
                      value={n}
                      checked={values.desired_video_count === n}
                      onChange={() => set("desired_video_count", n)}
                    />
                    {n}
                  </label>
                ))}
              </div>
              {errors.desired_video_count ? (
                <p className="mt-1.5 text-xs text-danger">{errors.desired_video_count}</p>
              ) : null}
            </fieldset>

            <fieldset>
              <legend className="text-sm font-medium">Style</legend>
              <div className="mt-2 flex flex-wrap gap-2" role="radiogroup">
                {STYLES.map((s) => (
                  <label
                    key={s}
                    className={cn(
                      "cursor-pointer rounded-xl border px-4 py-2.5 text-sm transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent",
                      style === s ? "border-accent/50 bg-accent-soft text-fg" : "border-line bg-ink-1 text-fg-muted hover:text-fg",
                    )}
                  >
                    <input
                      type="radio"
                      name="campaign-style"
                      className="sr-only"
                      value={s}
                      checked={style === s}
                      onChange={() => setStyle(s)}
                    />
                    {s}
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="grid gap-5 sm:grid-cols-2">
              <Field
                label="Audience notes"
                optional
                hint="Who do you imagine listening?"
                error={errors.audience_notes}
                counter={{ value: values.audience_notes.length, max: LIMITS.MEDIUM_TEXT }}
              >
                {({ id, describedBy, invalid }) => (
                  <textarea
                    id={id}
                    className="field min-h-24"
                    value={values.audience_notes}
                    onChange={(e) => set("audience_notes", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                  />
                )}
              </Field>
              <Field
                label="Creative preferences"
                optional
                hint="Moods, colors, things to avoid."
                error={errors.creative_preferences}
                counter={{ value: values.creative_preferences.length, max: LIMITS.MEDIUM_TEXT }}
              >
                {({ id, describedBy, invalid }) => (
                  <textarea
                    id={id}
                    className="field min-h-24"
                    value={values.creative_preferences}
                    onChange={(e) => set("creative_preferences", e.target.value)}
                    aria-invalid={invalid}
                    aria-describedby={describedBy}
                  />
                )}
              </Field>
            </div>
          </div>
        </Card>

        {/* Visuals */}
        <Card className="p-6 sm:p-8">
          <h2 className="text-xl font-semibold">
            Your visuals <span className="text-sm font-normal text-fg-subtle">optional</span>
          </h2>
          <p className="mt-1 text-sm text-fg-muted">
            Photos or clips the videos can use (JPG, PNG, WebP, MP4, MOV · up to {MAX_ASSETS}). Without them, Soundseed
            generates abstract visuals locally.
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            {assets.map((a, i) => (
              <span
                key={`${a.name}-${i}`}
                className="inline-flex max-w-full items-center gap-2 rounded-lg border border-line bg-ink-2 py-1.5 pr-1.5 pl-3 text-sm"
              >
                <span className="truncate">{a.name}</span>
                <span className="text-xs text-fg-subtle">{formatBytes(a.size)}</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setAssets((xs) => xs.filter((_, j) => j !== i))}
                  aria-label={`Remove ${a.name}`}
                  className="rounded p-1 text-fg-subtle hover:text-fg"
                >
                  <X className="h-3.5 w-3.5" aria-hidden />
                </button>
              </span>
            ))}
            <Button variant="outline" size="sm" onClick={() => assetInput.current?.click()} disabled={busy}>
              <ImagePlus className="h-4 w-4" aria-hidden />
              Add visuals
            </Button>
            <input
              ref={assetInput}
              type="file"
              multiple
              accept={[...ASSET_EXTENSIONS, "image/jpeg", "image/png", "image/webp", "video/mp4", "video/quicktime"].join(",")}
              className="sr-only"
              tabIndex={-1}
              aria-hidden
              onChange={(e) => {
                addAssets(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {assetError ? <p className="mt-2 text-sm text-danger">{assetError}</p> : null}
        </Card>

        {/* Consent */}
        <Card className="p-6 sm:p-8">
          <label
            className={cn(
              "flex gap-4",
              consentAllowed ? "cursor-pointer" : "cursor-not-allowed opacity-70",
            )}
          >
            <input
              type="checkbox"
              className="mt-1 h-5 w-5 shrink-0 accent-[var(--color-accent)]"
              checked={values.external_providers_consent}
              disabled={!consentAllowed || busy}
              onChange={(e) => set("external_providers_consent", e.target.checked)}
              aria-describedby="consent-help"
            />
            <span>
              <span className="block font-medium">
                Allow sending this campaign&apos;s content to external AI / stock providers
              </span>
              <span id="consent-help" className="mt-1 block text-sm text-fg-muted">
                {consentAllowed ? (
                  <>
                    Song details, lyrics and concept text may be sent to the configured providers to generate
                    concepts or find stock visuals. Audio files are not sent. Leave unchecked to keep everything on
                    this machine.
                  </>
                ) : (
                  <>
                    <Info className="mr-1 inline h-3.5 w-3.5 align-[-2px]" aria-hidden />
                    No live provider is configured on this machine
                    {unreachable ? " (the API is not reachable)" : ""}, so everything runs locally with templates and
                    procedural visuals. Nothing leaves your computer.
                  </>
                )}
              </span>
            </span>
          </label>
        </Card>

        {phase.kind === "error" ? (
          <ErrorNotice
            error={phase.error}
            title={
              phase.campaignId
                ? "The campaign was created, but a step failed. Fix it and try again — the same campaign is reused."
                : "Couldn't create the campaign"
            }
            action={
              phase.campaignId ? (
                <Link href={`/campaigns/${phase.campaignId}`} className={buttonClasses("outline", "sm")}>
                  Open the campaign
                </Link>
              ) : null
            }
          />
        ) : null}

        <div className="sticky bottom-4 z-10 flex flex-col gap-3 rounded-2xl border border-line bg-ink-1/90 p-4 backdrop-blur sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0 flex-1" aria-live="polite">
            {phaseLabel ? (
              <div className="space-y-2">
                <p className="flex items-center gap-2 text-sm">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden />
                  {phaseLabel}
                </p>
                {phase.kind === "track" || phase.kind === "assets" ? (
                  <Progress value={phase.progress} label="Upload progress" />
                ) : null}
              </div>
            ) : (
              <p className="text-sm text-fg-subtle">
                Analysis, concepts and videos start right after the upload.
              </p>
            )}
          </div>
          <Button type="submit" variant="primary" size="lg" loading={busy}>
            {phase.kind === "error" && phase.campaignId ? "Try again" : "Create campaign"}
          </Button>
        </div>
      </form>
    </div>
  );
}
