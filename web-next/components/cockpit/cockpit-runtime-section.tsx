"use client";

import type { ComponentProps } from "react";
import { CockpitRuntime } from "@/components/cockpit/cockpit-runtime";
import { CockpitRequestDetailDrawer } from "@/components/cockpit/cockpit-request-detail-drawer";
import { CockpitTuningDrawer } from "@/components/cockpit/cockpit-tuning-drawer";

type CockpitRuntimeProps = ComponentProps<typeof CockpitRuntime>;
type CockpitRequestDetailProps = ComponentProps<typeof CockpitRequestDetailDrawer>;
type CockpitTuningDrawerProps = ComponentProps<typeof CockpitTuningDrawer>;

type CockpitRuntimeSectionProps = {
  readonly runtimeProps: CockpitRuntimeProps;
  readonly requestDetailProps: CockpitRequestDetailProps;
  readonly tuningDrawerProps: CockpitTuningDrawerProps;
};

export function CockpitRuntimeSection({
  runtimeProps,
  requestDetailProps,
  tuningDrawerProps,
}: CockpitRuntimeSectionProps) {
  return (
    <>
      <div className="hidden lg:block"><CockpitRuntime {...runtimeProps} /></div>
      <CockpitRequestDetailDrawer {...requestDetailProps} />
      <CockpitTuningDrawer {...tuningDrawerProps} />
    </>
  );
}
