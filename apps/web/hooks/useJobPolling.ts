"use client";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { isJobTerminal } from "@/lib/status";
import type { JobOut } from "@/types/api";
import { usePageVisible } from "./usePageVisible";

export const POLL_INTERVAL_MS = 1000;

/**
 * Generic interval runner: calls `tick` every `intervalMs` while `enabled` and the tab is visible.
 * Ticks never overlap; the next one is scheduled after the previous resolves.
 */
export function useInterval(tick: () => Promise<void> | void, enabled: boolean, intervalMs = POLL_INTERVAL_MS) {
  const visible = usePageVisible();
  const tickRef = useRef(tick);
  useEffect(() => {
    tickRef.current = tick;
  }, [tick]);

  useEffect(() => {
    if (!enabled || !visible) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const loop = async () => {
      try {
        await tickRef.current();
      } finally {
        if (!stopped) timer = setTimeout(loop, intervalMs);
      }
    };
    timer = setTimeout(loop, intervalMs);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [enabled, visible, intervalMs]);
}

/**
 * Poll one job (GET /jobs/{id}) every second until it reaches a terminal state
 * (SUCCEEDED/FAILED/CANCELED). Pauses while the tab is hidden. Progress is whatever the backend reports.
 */
export function useJobPolling(jobId: string | null, onTerminal?: (job: JobOut) => void) {
  const [job, setJob] = useState<JobOut | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const onTerminalRef = useRef(onTerminal);
  useEffect(() => {
    onTerminalRef.current = onTerminal;
  }, [onTerminal]);

  const active = !!jobId && !(job && job.id === jobId && isJobTerminal(job));

  useInterval(
    async () => {
      if (!jobId) return;
      try {
        const j = await api.getJob(jobId);
        setJob(j);
        setError(null);
        if (isJobTerminal(j)) onTerminalRef.current?.(j);
      } catch (e) {
        if (e instanceof ApiError) setError(e);
      }
    },
    active,
  );

  return { job: job && job.id === jobId ? job : null, error };
}
