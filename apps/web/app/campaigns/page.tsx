"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { AudioWaveform, Disc3, Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { CampaignOut } from "@/types/api";
import { Button, buttonClasses } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Skeleton } from "@/components/ui/Skeleton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SafeImage } from "@/components/ui/SafeImage";
import { useToast } from "@/components/ui/Toast";
import { StatusChip } from "@/components/campaign/StatusChip";
import { formatDate } from "@/lib/format";

const PLATFORM_SHORT: Record<string, string> = { TIKTOK: "TikTok", INSTAGRAM_REELS: "Reels", YOUTUBE_SHORTS: "Shorts" };

export default function CampaignsPage() {
  const [items, setItems] = useState<CampaignOut[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [toDelete, setToDelete] = useState<CampaignOut | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const toast = useToast();

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await api.listCampaigns(signal);
      setItems(res.items);
      setError(null);
    } catch (e) {
      if (signal?.aborted) return;
      setError(e instanceof ApiError ? e : null);
    }
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .listCampaigns(ctrl.signal)
      .then((res) => {
        setItems(res.items);
        setError(null);
      })
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(e instanceof ApiError ? e : null);
      });
    return () => ctrl.abort();
  }, []);

  const confirmDelete = async () => {
    if (!toDelete) return;
    setDeleting(true);
    setDeleteError(null);
    try {
      await api.deleteCampaign(toDelete.id);
      setItems((xs) => xs?.filter((x) => x.id !== toDelete.id) ?? null);
      toast.success("Campaign deleted", `“${toDelete.song_title}” and its files were removed.`);
      setToDelete(null);
    } catch (e) {
      setDeleteError(e instanceof ApiError ? e.message : "Couldn't delete the campaign.");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="animate-fade-up">
      <p className="page-tag">Projects</p>
      <h1 className="serif-accent mt-6 text-6xl leading-none sm:text-7xl">Workspace</h1>
      <p className="mt-4 text-fg-muted">Pick up where you left off or start a new campaign from a track. Stored locally.</p>

      <div className="mt-10 mb-4 flex items-center justify-between gap-4">
        <p className="flex items-baseline gap-3">
          <span className="font-semibold">All projects</span>
          {items ? (
            <span className="font-mono text-sm tracking-wider text-fg-muted">
              {String(items.length).padStart(2, "0")} {items.length === 1 ? "PROJECT" : "PROJECTS"}
            </span>
          ) : null}
        </p>
        <Link href="/campaigns/new" className={buttonClasses("primary")}>
          <Plus className="h-4 w-4" aria-hidden />
          New project
        </Link>
      </div>

      {error ? (
        <ErrorNotice
          error={error}
          title="Couldn't load campaigns"
          action={
            <Button size="sm" variant="outline" onClick={() => void load()}>
              Retry
            </Button>
          }
        />
      ) : items === null ? (
        <div role="status" className="space-y-2">
          <span className="sr-only">Loading campaigns…</span>
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-16 rounded-lg" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <EmptyState
          icon={Disc3}
          title="No campaigns yet"
          action={
            <Link href="/campaigns/new" className={buttonClasses("primary")}>
              <Plus className="h-4 w-4" aria-hidden />
              Create your first campaign
            </Link>
          }
        >
          Upload a song and Soundseed will analyze it, propose creative concepts and render vertical videos.
        </EmptyState>
      ) : (
        <div className="overflow-hidden rounded-[var(--radius-card)] border border-line bg-ink-1">
          <div
            aria-hidden
            className="hidden grid-cols-[2.2fr_1.6fr_1fr_0.8fr_1fr_2.5rem] gap-4 border-b border-line bg-ink-2 px-6 py-3 font-mono text-[0.6875rem] tracking-wider text-fg-muted uppercase md:grid"
          >
            <span>Project</span>
            <span>Platforms</span>
            <span>Status</span>
            <span>Videos</span>
            <span>Updated</span>
            <span />
          </div>
          <ul className="divide-y divide-line">
            {items.map((c) => (
              <li
                key={c.id}
                className="group relative grid grid-cols-[1fr_2.5rem] items-center gap-x-4 gap-y-2 px-4 py-4 transition-colors hover:bg-ink-2 sm:px-6 md:grid-cols-[2.2fr_1.6fr_1fr_0.8fr_1fr_2.5rem]"
              >
                <div className="flex min-w-0 items-center gap-3">
                  <span className="relative grid h-10 w-10 shrink-0 place-items-center overflow-hidden rounded-lg bg-maroon-2 text-violet">
                    <SafeImage
                      url={c.thumbnail_url}
                      alt=""
                      className="h-full w-full"
                      fallback={<AudioWaveform className="h-4 w-4" aria-hidden />}
                    />
                  </span>
                  <div className="min-w-0">
                    <h3 className="truncate font-semibold tracking-tight">
                      <Link
                        href={`/campaigns/${c.id}`}
                        className="after:absolute after:inset-0 focus-visible:outline-none after:focus-visible:outline-2 after:focus-visible:outline-accent"
                      >
                        {c.song_title}
                      </Link>
                    </h3>
                    <p className="truncate text-sm text-fg-muted">{c.artist_name}</p>
                  </div>
                </div>
                <p className="col-span-2 text-sm text-fg-muted md:col-span-1 md:text-fg">
                  {c.target_platforms.length
                    ? c.target_platforms.map((p) => PLATFORM_SHORT[p] ?? p).join(" · ")
                    : "—"}
                </p>
                <div className="col-span-2 flex flex-wrap items-center gap-3 md:contents">
                  <span>
                    <StatusChip status={c.status} />
                  </span>
                  <span className="text-sm text-fg-muted md:text-fg">
                    {c.video_count ? `${c.video_count} ${c.video_count === 1 ? "video" : "videos"}` : "—"}
                  </span>
                  <time dateTime={c.updated_at} className="text-sm text-fg-muted md:text-fg">
                    {formatDate(c.updated_at)}
                  </time>
                </div>
                <button
                  type="button"
                  onClick={() => setToDelete(c)}
                  aria-label={`Delete campaign ${c.song_title}`}
                  className="relative z-10 col-start-2 row-start-1 grid h-8 w-8 place-items-center justify-self-end rounded-lg text-fg-subtle transition hover:bg-ink-3 hover:text-danger md:col-start-auto md:row-start-auto"
                >
                  <Trash2 className="h-4 w-4" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <ConfirmDialog
        open={!!toDelete}
        title="Delete this campaign?"
        confirmLabel="Delete campaign"
        destructive
        busy={deleting}
        error={deleteError}
        onCancel={() => {
          setToDelete(null);
          setDeleteError(null);
        }}
        onConfirm={confirmDelete}
      >
        <p>
          “{toDelete?.song_title}” by {toDelete?.artist_name} will be permanently deleted, including its track,
          analysis, concepts and rendered videos. This can&apos;t be undone.
        </p>
      </ConfirmDialog>
    </div>
  );
}
