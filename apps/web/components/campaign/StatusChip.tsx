import { Badge } from "@/components/ui/Badge";
import { CAMPAIGN_STATUS_LABEL, campaignTone } from "@/lib/status";
import type { CampaignStatus } from "@/types/api";

export function StatusChip({ status }: { status: CampaignStatus }) {
  const tone = campaignTone(status);
  return (
    <Badge tone={tone} dot={tone === "active"}>
      {CAMPAIGN_STATUS_LABEL[status] ?? status}
    </Badge>
  );
}
