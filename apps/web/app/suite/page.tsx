"use client";
import { useState } from "react";
import { Tabs, TabPanel } from "@/components/ui/Tabs";
import {
  BlueprintPanel,
  ExtraGreatFeaturesModulePanel,
  type SuiteResults,
} from "@/components/extragreatfeatures/ExtraGreatFeaturesPanels";
import { EXTRAGREATFEATURES_MODULES, type ExtraGreatFeaturesKey } from "@/components/extragreatfeatures/modules";

type TabKey = ExtraGreatFeaturesKey | "blueprint";
const ID_BASE = "suite";

/** Suite: six modules plus a blueprint. Each action button makes one text request to the suite endpoint. */
export default function ExtraGreatFeaturesSuitePage() {
  const [tab, setTab] = useState<TabKey>("reference");
  // Latest result per module, kept for this visit only; the blueprint combines them.
  const [results, setResults] = useState<SuiteResults>({});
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
            <ExtraGreatFeaturesModulePanel module={m} onResult={(text) => setResults((r) => ({ ...r, [m.key]: text }))} />
          </TabPanel>
        ))}
        <TabPanel idBase={ID_BASE} tabKey="blueprint" active={tab === "blueprint"}>
          <BlueprintPanel results={results} />
        </TabPanel>
      </div>
    </div>
  );
}
