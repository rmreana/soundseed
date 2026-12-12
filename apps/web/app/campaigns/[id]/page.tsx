"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { notFound } from "next/navigation";
import { useState } from "react";
import { Activity, ArrowLeft, AudioWaveform, Clapperboard, FileText, Images, Lightbulb } from "lucide-react";
import { isEntityId } from "@/lib/urls";
import { useCampaignWorkspace } from "@/hooks/useCampaignWorkspace";
import { Tabs, TabPanel } from "@/components/ui/Tabs";
import { LoadingBlock, Skeleton } from "@/components/ui/Skeleton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { StatusChip } from "@/components/campaign/StatusChip";
import { ProcessingPanel } from "@/components/workspace/ProcessingPanel";
import { MusicPanel } from "@/components/workspace/MusicPanel";
import { StrategyPanel } from "@/components/workspace/StrategyPanel";
import { StudioPanel } from "@/components/workspace/StudioPanel";
import { ReportPanel } from "@/components/workspace/ReportPanel";
import { VisualsPanel } from "@/components/workspace/VisualsPanel";
import { PLATFORM_LABEL } from "@/lib/format";

type TabKey = "processing" | "music" | "strategy" | "visuals" | "studio" | "report";

export default function CampaignWorkspacePage() {
  const params = useParams<{ id: string }>();
  const raw = typeof params?.id === "string" ? params.id : "";
  if (!isEntityId(raw)) notFound();
  return <Workspace key={raw} id={raw} />;
}

function Workspace({ id }: { id: string }) {
  const ws = useCampaignWorkspace(id);
  const { data, loading, error, busy } = ws;
  // Until the user picks a tab, the default follows real state: videos exist → studio, else processing.
  const [tab, setTab] = useState<TabKey | null>(null);

  if (ws.notFound) notFound();

  if (loading && !data.campaign) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-10 w-2/3" />
        <Skeleton className="h-6 w-1/3" />
        <LoadingBlock label="Loading campaign…" />
      </div>
    );
  }
  if (!data.campaign) {
    return (
      <ErrorNotice
        error={error ?? "Couldn't load this campaign."}
        title="Couldn't load this campaign"
        action={
          <Button size="sm" variant="outline" onClick={() => void ws.refresh()}>
            Retry
          </Button>
        }
      />
    );
  }

  const c = data.campaign;
  const readyVideos = data.videos.filter((v) => v.status === "READY").length;
  const activeTab: TabKey = tab ?? (data.videos.length > 0 && !busy ? "studio" : "processing");
  const idBase = `ws-${id}`;

  return (
    <div className="animate-fade-up">
      <Link href="/campaigns" className="mb-6 inline-flex items-center gap-1.5 text-sm text-fg hover:text-violet">
        <ArrowLeft className="h-4 w-4 text-violet" aria-hidden />
        Back to Projects
      </Link>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <StatusChip status={c.status} />
            {c.target_platforms.map((p) => (
              <Badge key={p}>{PLATFORM_LABEL[p] ?? p}</Badge>
            ))}
            {c.external_providers_consent ? (
              <Badge tone="violet" title="This campaign allows sending content to configured external providers">
                External providers allowed
              </Badge>
            ) : (
              <Badge title="Nothing from this campaign is sent to external providers">Local only</Badge>
            )}
          </div>
          <h1 className="text-4xl font-bold break-words sm:text-6xl">{c.song_title}</h1>
          <p className="serif-accent mt-1 text-2xl sm:text-3xl">{c.artist_name}</p>
        </div>
      </div>
      {c.status_message ? (
        <p
          className={
            "mt-4 rounded-lg border px-4 py-3 text-sm " +
            (c.status === "FAILED" ? "border-danger/30 bg-danger-soft" : "border-warning/30 bg-warning/10")
          }
        >
          {c.status_message}
        </p>
      ) : null}
      {ws.pollError ? (
        <ErrorNotice className="mt-4" error={ws.pollError} title="Lost contact with the API — retrying" />
      ) : null}

      <div className="mt-8">
        <Tabs<TabKey>
          idBase={idBase}
          label="Campaign sections"
          value={activeTab}
          onChange={setTab}
          items={[
            {
              key: "processing",
              label: "Processing",
              icon: <Activity className="h-4 w-4" aria-hidden />,
              badge: busy ? <span className="h-1.5 w-1.5 animate-pulse-soft rounded-full bg-violet" aria-label="in progress" /> : undefined,
            },
            { key: "music", label: "Track analysis", icon: <AudioWaveform className="h-4 w-4" aria-hidden /> },
            {
              key: "strategy",
              label: "Strategy suggestions",
              icon: <Lightbulb className="h-4 w-4" aria-hidden />,
              badge: data.concepts?.concepts.length ? (
                <span className="text-xs text-fg-subtle">{data.concepts.concepts.length}</span>
              ) : undefined,
            },
            {
              key: "visuals",
              label: "Visuals",
              icon: <Images className="h-4 w-4" aria-hidden />,
              badge: data.assets.length ? <span className="text-xs text-fg-subtle">{data.assets.length}</span> : undefined,
            },
            {
              key: "studio",
              label: "Short-form videos",
              icon: <Clapperboard className="h-4 w-4" aria-hidden />,
              badge: readyVideos ? <span className="text-xs text-fg-subtle">{readyVideos}</span> : undefined,
            },
            { key: "report", label: "Report", icon: <FileText className="h-4 w-4" aria-hidden /> },
          ]}
        />
        <TabPanel idBase={idBase} tabKey="processing" active={activeTab === "processing"}>
          <ProcessingPanel ws={ws} onOpenTab={setTab} />
        </TabPanel>
        <TabPanel idBase={idBase} tabKey="music" active={activeTab === "music"}>
          <MusicPanel ws={ws} />
        </TabPanel>
        <TabPanel idBase={idBase} tabKey="strategy" active={activeTab === "strategy"}>
          <StrategyPanel ws={ws} />
        </TabPanel>
        <TabPanel idBase={idBase} tabKey="visuals" active={activeTab === "visuals"}>
          <VisualsPanel ws={ws} />
        </TabPanel>
        <TabPanel idBase={idBase} tabKey="studio" active={activeTab === "studio"}>
          <StudioPanel ws={ws} />
        </TabPanel>
        <TabPanel idBase={idBase} tabKey="report" active={activeTab === "report"}>
          <ReportPanel ws={ws} />
        </TabPanel>
      </div>
    </div>
  );
}
