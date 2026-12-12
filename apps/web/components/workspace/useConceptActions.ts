"use client";
import { useState } from "react";
import { api, ApiError } from "@/lib/api";
import type { Workspace } from "@/hooks/useCampaignWorkspace";
import type { JobOut } from "@/types/api";
import { useToast } from "@/components/ui/Toast";

/** Job-starting actions shared by the strategy and studio tabs. */
export function useConceptActions(ws: Workspace) {
  const toast = useToast();
  const [pending, setPending] = useState<string | null>(null);
  const campaignId = ws.data.campaign?.id ?? "";

  const start = async (key: string, fn: () => Promise<JobOut | JobOut[]>, ok: string, failTitle: string) => {
    setPending(key);
    try {
      const res = await fn();
      (Array.isArray(res) ? res : [res]).forEach(ws.trackJob);
      toast.info(ok);
      await ws.refresh();
    } catch (e) {
      toast.error(failTitle, e instanceof ApiError ? e.message : undefined);
    } finally {
      setPending(null);
    }
  };

  return {
    pending,
    regenerate: (conceptId: string) =>
      start(`regen:${conceptId}`, () => api.regenerateConcept(conceptId), "Regenerating concept…", "Couldn't regenerate"),
    render: (conceptId: string) =>
      start(`render:${conceptId}`, () => api.renderConcept(conceptId, {}), "Render queued", "Couldn't start the render"),
    renderAll: () =>
      start("renderAll", async () => (await api.renderAll(campaignId, {})).items, "Renders queued", "Couldn't start renders"),
    generate: (replace: boolean) =>
      start(
        "generate",
        () => api.generateConcepts(campaignId, { replace_existing: replace }),
        "Generating concepts…",
        "Couldn't generate concepts",
      ),
  };
}
