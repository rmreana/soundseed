"use client";
import { useState } from "react";
import { Tabs, TabPanel } from "@/components/ui/Tabs";
import { BlueprintPanel, ExtraGreatFeaturesModulePanel } from "@/components/extragreatfeatures/ExtraGreatFeaturesPanels";
import { EXTRAGREATFEATURES_MODULES, type ExtraGreatFeaturesKey } from "@/components/extragreatfeatures/modules";

type TabKey = ExtraGreatFeaturesKey | "blueprint";
const ID_BASE = "suite";

/** Suite: interface previews of planned modules. Frontend only — no API calls, storage or processing. */
export default function ExtraGreatFeaturesSuitePage() {
  const [tab, setTab] = useState<TabKey>("reference");
  return (
    <div className="animate-fade-up">
      <div>
        <p className="page-tag">Suite</p>
      </div>
      <h1 className="mt-6 text-5xl leading-[1.05] font-bold sm:text-7xl">
        Creation <span className="serif-accent">suite.</span>
      </h1>
      <p className="mt-4 max-w-2xl text-fg-muted">
        Reference, script, audio, sequence, effects and overlays — everything one video needs, in one place.
      </p>

      <div className="mt-10">
        <Tabs<TabKey>
          idBase={ID_BASE}
          label="Suite modules"
          value={tab}
          onChange={setTab}
          items={[
            ...EXTRAGREATFEATURES_MODULES.map((m) => ({ key: m.key as TabKey, label: m.label })),
            { key: "blueprint" as TabKey, label: "Final Assembly Blueprint" },
          ]}
        />
        {EXTRAGREATFEATURES_MODULES.map((m) => (
          <TabPanel key={m.key} idBase={ID_BASE} tabKey={m.key} active={tab === m.key}>
            <ExtraGreatFeaturesModulePanel module={m} />
          </TabPanel>
        ))}
        <TabPanel idBase={ID_BASE} tabKey="blueprint" active={tab === "blueprint"}>
          <BlueprintPanel />
        </TabPanel>
      </div>
    </div>
  );
}
