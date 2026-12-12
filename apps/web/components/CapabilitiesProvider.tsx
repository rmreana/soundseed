"use client";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, ApiError } from "@/lib/api";
import type { CapabilitiesOut } from "@/types/api";

interface CapabilitiesState {
  capabilities: CapabilitiesOut | null;
  loading: boolean;
  /** Network failure reaching the API (backend not running / wrong address). */
  unreachable: boolean;
  error: ApiError | null;
  reload: () => void;
}

const Ctx = createContext<CapabilitiesState | null>(null);

export function CapabilitiesProvider({ children }: { children: ReactNode }) {
  const [capabilities, setCapabilities] = useState<CapabilitiesOut | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .capabilities(ctrl.signal)
      .then((c) => {
        setCapabilities(c);
        setError(null);
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return;
        setError(e instanceof ApiError ? e : new ApiError({ status: 0, code: "error", message: "Unexpected error." }));
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [nonce]);

  const reload = useCallback(() => {
    setLoading(true);
    setNonce((n) => n + 1);
  }, []);

  return (
    <Ctx.Provider
      value={{ capabilities, loading, error, unreachable: !!error?.isNetwork, reload }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useCapabilities(): CapabilitiesState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useCapabilities must be used inside CapabilitiesProvider");
  return v;
}

/** True when at least one external (live) provider is configured and available. */
export function hasLiveProvider(c: CapabilitiesOut | null): boolean {
  return !!c?.providers.some((p) => p.mode === "live" && p.available);
}
