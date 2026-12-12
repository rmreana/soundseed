"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Disc3, Film, Music2, Plus, Trash2 } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import type { CampaignOut } from "@/types/api";
import { Button, buttonClasses } from "@/components/ui/Button";
import { SectionTitle } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Skeleton } from "@/components/ui/Skeleton";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SafeImage } from "@/components/ui/SafeImage";
import { useToast } from "@/components/ui/Toast";
import { StatusChip } from "@/components/campaign/StatusChip";
import { formatDate } from "@/lib/format";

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
      <SectionTitle
        eyebrow="Dashboard"
        title="Campaigns"
        description="Every song you've turned into a campaign. Stored locally."
        actions={
          <Link href="/campaigns/new" className={buttonClasses("primary")}>
            <Plus className="h-4 w-4" aria-hidden />
            New campaign
          </Link>
        }
      />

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
        <div role="status" className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          <span className="sr-only">Loading campaigns…</span>
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} className="h-72 rounded-[var(--radius-card)]" />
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
        <ul className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {items.map((c) => (
            <li
              key={c.id}
              className="group relative overflow-hidden rounded-[var(--radius-card)] border border-line bg-ink-1 transition-colors hover:border-line-strong"
            >
              <div className="relative aspect-[16/10] overflow-hidden bg-ink-2">
                <SafeImage
                  url={c.thumbnail_url}
                  alt=""
                  className="h-full w-full transition-transform duration-500 group-hover:scale-[1.03]"
                  fallback={
                    <div className="grid h-full w-full place-items-center bg-gradient-to-br from-ink-3 to-ink-1">
                      <Music2 className="h-10 w-10 text-fg-subtle" aria-hidden />
                    </div>
                  }
                />
                {/* Scrim keeps the status chip readable over bright video frames. */}
                <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-16 bg-gradient-to-b from-ink-0/80 to-transparent" />
                <div className="absolute top-3 left-3 rounded-full bg-ink-0/80 backdrop-blur">
                  <StatusChip status={c.status} />
                </div>
              </div>
              <div className="p-5">
                <h3 className="truncate text-lg font-semibold">
                  <Link
                    href={`/campaigns/${c.id}`}
                    className="after:absolute after:inset-0 focus-visible:outline-none after:focus-visible:rounded-[var(--radius-card)] after:focus-visible:outline-2 after:focus-visible:outline-accent"
                  >
                    {c.song_title}
                  </Link>
                </h3>
                <p className="truncate text-sm text-fg-muted">{c.artist_name}</p>
                <div className="mt-4 flex items-center justify-between text-xs text-fg-subtle">
                  <span className="inline-flex items-center gap-1.5">
                    <Film className="h-3.5 w-3.5" aria-hidden />
                    {c.video_count} {c.video_count === 1 ? "video" : "videos"}
                  </span>
                  <time dateTime={c.created_at}>{formatDate(c.created_at)}</time>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setToDelete(c)}
                aria-label={`Delete campaign ${c.song_title}`}
                className="absolute top-3 right-3 z-10 grid h-8 w-8 place-items-center rounded-lg bg-ink-0/70 text-fg-muted opacity-100 backdrop-blur transition hover:text-danger sm:opacity-0 sm:group-focus-within:opacity-100 sm:group-hover:opacity-100"
              >
                <Trash2 className="h-4 w-4" aria-hidden />
              </button>
            </li>
          ))}
        </ul>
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
