"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { isCampaignBusy, isJobActive } from "@/lib/status";
import type {
  AnalysisOut,
  CampaignOut,
  ConceptsOut,
  JobOut,
  MediaAssetOut,
  ReportOut,
  SegmentOut,
  TrackOut,
  VideoOut,
} from "@/types/api";
import { useInterval, POLL_INTERVAL_MS } from "./useJobPolling";

export interface WorkspaceData {
  campaign: CampaignOut | null;
  jobs: JobOut[];
  track: TrackOut | null;
  analysis: AnalysisOut | null;
  segments: SegmentOut[];
  concepts: ConceptsOut | null;
  videos: VideoOut[];
  assets: MediaAssetOut[];
  report: ReportOut | null;
  /** Set when the report endpoint answered 409 (no video attempted yet). */
  reportUnavailable: string | null;
}

const EMPTY: WorkspaceData = {
  campaign: null,
  jobs: [],
  track: null,
  analysis: null,
  segments: [],
  concepts: null,
  videos: [],
  assets: [],
  report: null,
  reportUnavailable: null,
};

/** Treat 404/409 as "does not exist yet" for optional resources. */
async function optional<T>(p: Promise<T>): Promise<T | null> {
  try {
    return await p;
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 409)) return null;
    throw e;
  }
}

/**
 * Loads everything the campaign workspace shows and keeps it in sync with REAL backend state:
 * polls the campaign + its jobs every second while anything is in progress (paused in hidden tabs),
 * and re-fetches the derived resources whenever a job finishes or the campaign status changes.
 * Nothing is advanced or simulated client-side.
 */
export function useCampaignWorkspace(id: string) {
  const [data, setData] = useState<WorkspaceData>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [pollError, setPollError] = useState<ApiError | null>(null);
  const lastSignature = useRef<string>("");

  const loadResources = useCallback(
    async (campaign: CampaignOut) => {
      const [track, analysis, segments, concepts, videos, assets] = await Promise.all([
        campaign.has_track ? optional(api.getTrack(id)) : Promise.resolve(null),
        optional(api.getAnalysis(id)),
        optional(api.listSegments(id)),
        optional(api.listConcepts(id)),
        optional(api.listVideos(id)),
        optional(api.listAssets(id)),
      ]);
      let report: ReportOut | null = null;
      let reportUnavailable: string | null = null;
      if (videos && videos.items.length > 0) {
        try {
          report = await api.getReport(id);
        } catch (e) {
          if (e instanceof ApiError && (e.status === 409 || e.status === 404)) reportUnavailable = e.message;
          else throw e;
        }
      } else {
        reportUnavailable = "The report is available after the first video has been attempted.";
      }
      setData((d) => ({
        ...d,
        track,
        analysis,
        segments: segments?.items ?? [],
        concepts,
        videos: videos?.items ?? [],
        assets: assets?.items ?? [],
        report,
        reportUnavailable,
      }));
    },
    [id],
  );

  /** Fetch campaign + jobs; refresh resources when anything meaningful changed. */
  const sync = useCallback(
    async (forceResources = false) => {
      const [campaign, jobs] = await Promise.all([api.getCampaign(id), api.listJobs(id)]);
      const signature = [
        campaign.status,
        campaign.updated_at,
        campaign.video_count,
        campaign.concept_count,
        ...jobs.items.map((j) => `${j.id}:${j.status}`),
      ].join("|");
      setData((d) => ({ ...d, campaign, jobs: jobs.items }));
      if (forceResources || signature !== lastSignature.current) {
        lastSignature.current = signature;
        await loadResources(campaign);
      }
    },
    [id, loadResources],
  );

  useEffect(() => {
    let cancelled = false;
    // sync() only sets state after awaiting the network, never synchronously.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    sync(true)
      .then(() => {
        if (!cancelled) setError(null);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) setNotFound(true);
        else setError(e instanceof ApiError ? e : null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sync]);

  const busy = useMemo(
    () => !!data.campaign && (isCampaignBusy(data.campaign.status) || data.jobs.some(isJobActive)),
    [data.campaign, data.jobs],
  );

  useInterval(
    async () => {
      try {
        await sync();
        setPollError(null);
      } catch (e) {
        if (e instanceof ApiError) setPollError(e);
      }
    },
    busy && !notFound,
    POLL_INTERVAL_MS,
  );

  /** Call after any mutation: re-syncs now (which also re-enables polling if a job was started). */
  const refresh = useCallback(async () => {
    try {
      await sync(true);
      setPollError(null);
    } catch (e) {
      if (e instanceof ApiError) setPollError(e);
    }
  }, [sync]);

  /** Insert a job returned by a mutation so the UI reflects it before the next poll. */
  const trackJob = useCallback((job: JobOut) => {
    setData((d) => ({ ...d, jobs: [job, ...d.jobs.filter((j) => j.id !== job.id)] }));
  }, []);

  const replaceSegment = useCallback((seg: SegmentOut) => {
    setData((d) => {
      const exists = d.segments.some((s) => s.id === seg.id);
      return {
        ...d,
        segments: exists ? d.segments.map((s) => (s.id === seg.id ? seg : s)) : [...d.segments, seg],
      };
    });
  }, []);

  return { data, loading, notFound, error, pollError, busy, refresh, trackJob, replaceSegment };
}

export type Workspace = ReturnType<typeof useCampaignWorkspace>;
