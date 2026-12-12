"use client";
import { useRef, useState } from "react";
import { Film, ImageIcon, ImagePlus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { MediaAssetOut } from "@/types/api";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { Card, SectionTitle } from "@/components/ui/Card";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Progress } from "@/components/ui/Progress";
import { SafeImage } from "@/components/ui/SafeImage";
import { useToast } from "@/components/ui/Toast";
import { useCapabilities } from "@/components/CapabilitiesProvider";
import { formatDateTime, formatTime } from "@/lib/format";
import { isJobActive } from "@/lib/status";
import { resolveMediaUrl } from "@/lib/urls";
import { ASSET_EXTENSIONS, checkAssetFile, DEFAULT_MAX_UPLOAD_MB, MAX_ASSETS } from "@/lib/validation";

function AssetPreview({ asset }: { asset: MediaAssetOut }) {
  const fallback = (
    <div className="grid h-full w-full place-items-center text-fg-subtle">
      {asset.kind === "VIDEO" ? <Film className="h-6 w-6" aria-hidden /> : <ImageIcon className="h-6 w-6" aria-hidden />}
    </div>
  );
  if (asset.kind === "IMAGE") {
    return <SafeImage url={asset.content_url} alt={`Visual ${asset.original_filename}`} className="h-full w-full" fallback={fallback} />;
  }
  const src = resolveMediaUrl(asset.content_url);
  if (!src) return fallback;
  return (
    <video
      src={src}
      muted
      playsInline
      loop
      preload="metadata"
      crossOrigin="anonymous"
      aria-label={`Clip ${asset.original_filename}`}
      className="h-full w-full object-cover"
      onMouseEnter={(e) => void e.currentTarget.play().catch(() => undefined)}
      onMouseLeave={(e) => e.currentTarget.pause()}
    />
  );
}

/** List / add / delete the campaign's own visuals (POST/GET /campaigns/{id}/assets, DELETE /assets/{id}). */
export function VisualsPanel({ ws }: { ws: Workspace }) {
  const { data } = ws;
  const toast = useToast();
  const { capabilities } = useCapabilities();
  const maxMb = capabilities?.limits.max_upload_size_mb ?? DEFAULT_MAX_UPLOAD_MB;
  const input = useRef<HTMLInputElement>(null);
  const [upload, setUpload] = useState<{ name: string; index: number; total: number; progress: number } | null>(null);
  const [toDelete, setToDelete] = useState<MediaAssetOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const campaignId = data.campaign?.id ?? "";
  const assets = data.assets;
  const remaining = Math.max(0, MAX_ASSETS - assets.length);
  const rendering = data.jobs.some((j) => j.type === "RENDER_VIDEO" && isJobActive(j));

  // How many current videos actually used each asset (from the videos' reported used_assets).
  const usage = new Map<string, number>();
  for (const v of data.videos) {
    for (const id of new Set(v.used_assets.map((u) => u.asset_id).filter((x): x is string => !!x))) {
      usage.set(id, (usage.get(id) ?? 0) + 1);
    }
  }

  const addFiles = async (list: FileList | null) => {
    const files = Array.from(list ?? []);
    if (input.current) input.current.value = "";
    if (!files.length || !campaignId) return;
    const accepted: File[] = [];
    const problems: string[] = [];
    for (const f of files) {
      const p = checkAssetFile(f, maxMb);
      if (p) problems.push(`${f.name}: ${p}`);
      else if (accepted.length >= remaining) problems.push(`${f.name}: a campaign can have at most ${MAX_ASSETS} visuals.`);
      else accepted.push(f);
    }
    let added = 0;
    for (let i = 0; i < accepted.length; i++) {
      const f = accepted[i]!;
      setUpload({ name: f.name, index: i, total: accepted.length, progress: 0 });
      try {
        await api.uploadAsset(campaignId, f, {
          onProgress: (p) => setUpload({ name: f.name, index: i, total: accepted.length, progress: p }),
        });
        added++;
      } catch (e) {
        problems.push(`${f.name}: ${e instanceof ApiError ? e.message : "upload failed"}`);
      }
    }
    setUpload(null);
    if (added) {
      toast.success(
        added === 1 ? "Visual added" : `${added} visuals added`,
        data.videos.length ? "Re-render a video to use it." : undefined,
      );
    }
    if (problems.length) toast.error("Some files were not added", problems.join(" · "));
    await ws.refresh();
  };

  const confirmDelete = async () => {
    if (!toDelete) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await api.deleteAsset(toDelete.id);
      toast.success("Visual removed");
      setToDelete(null);
      await ws.refresh();
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Couldn't remove the visual.");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      <SectionTitle
        eyebrow="Visuals"
        title="Your photos and clips"
        description={`Optional. Renders use these before anything generated locally. JPG, PNG, WebP, MP4 or MOV · up to ${maxMb} MB each · ${MAX_ASSETS} per campaign. Each file is checked and re-encoded by the API.`}
        actions={
          <>
            <Button variant="primary" onClick={() => input.current?.click()} loading={!!upload} disabled={remaining === 0}>
              <ImagePlus className="h-4 w-4" aria-hidden />
              Add visuals
            </Button>
            <input
              ref={input}
              type="file"
              multiple
              accept={[...ASSET_EXTENSIONS, "image/jpeg", "image/png", "image/webp", "video/mp4", "video/quicktime"].join(",")}
              className="sr-only"
              tabIndex={-1}
              aria-hidden
              onChange={(e) => void addFiles(e.target.files)}
            />
          </>
        }
      />

      {upload ? (
        <Card className="space-y-2 p-4" aria-live="polite">
          <p className="truncate text-sm">
            Uploading {upload.total > 1 ? `${upload.index + 1} of ${upload.total}: ` : ""}
            {upload.name}
          </p>
          <Progress value={upload.progress} label="Visual upload progress" />
        </Card>
      ) : null}

      {assets.length === 0 ? (
        <button
          type="button"
          onClick={() => input.current?.click()}
          className="flex w-full flex-col items-center rounded-[var(--radius-card)] border border-dashed border-line-strong px-6 py-12 text-center transition-colors hover:border-accent/50"
        >
          <span className="mb-4 grid h-12 w-12 place-items-center rounded-2xl bg-ink-2 text-accent">
            <ImagePlus className="h-6 w-6" aria-hidden />
          </span>
          <span className="text-lg font-semibold">No visuals yet</span>
          <span className="mt-2 max-w-md text-sm text-fg-muted">
            Without your own visuals, videos use abstract visuals generated on this machine. Add photos or clips of the
            artist to make them yours.
          </span>
        </button>
      ) : (
        <ul className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
          {assets.map((a) => {
            const used = usage.get(a.id) ?? 0;
            return (
              <li key={a.id}>
                <Card className="overflow-hidden">
                  <div className="aspect-[4/5] bg-ink-0">
                    <AssetPreview asset={a} />
                  </div>
                  <div className="space-y-2 p-3">
                    <p className="truncate text-sm font-medium" title={a.original_filename}>
                      {a.original_filename}
                    </p>
                    <p className="text-[11px] text-fg-subtle tabular-nums">
                      {a.kind === "VIDEO" ? "Clip" : "Image"} · {a.width}×{a.height}
                      {a.duration_s != null ? ` · ${formatTime(a.duration_s)}` : ""}
                    </p>
                    <div className="flex items-center justify-between gap-2">
                      {used ? (
                        <Badge tone="accent">
                          In {used} video{used === 1 ? "" : "s"}
                        </Badge>
                      ) : (
                        <span className="text-[11px] text-fg-subtle" title={`Added ${formatDateTime(a.created_at)}`}>
                          Not in a video yet
                        </span>
                      )}
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => setToDelete(a)}
                        disabled={rendering}
                        title={rendering ? "Wait for renders to finish" : undefined}
                        aria-label={`Remove ${a.original_filename}`}
                      >
                        <Trash2 className="h-3.5 w-3.5" aria-hidden />
                      </Button>
                    </div>
                  </div>
                </Card>
              </li>
            );
          })}
        </ul>
      )}
      {assets.length ? (
        <p className="text-xs text-fg-subtle">
          {assets.length}/{MAX_ASSETS} visuals. Videos already rendered keep the visuals they were made with; re-render
          to apply changes.
        </p>
      ) : null}

      <ConfirmDialog
        open={!!toDelete}
        title="Remove this visual?"
        confirmLabel="Remove visual"
        destructive
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          setToDelete(null);
          setDeleteError(null);
        }}
        onConfirm={() => void confirmDelete()}
      >
        It is deleted from this campaign. Videos already rendered are not changed. If a concept pins this visual to a
        scene, the API will refuse and say so.
      </ConfirmDialog>
    </div>
  );
}
