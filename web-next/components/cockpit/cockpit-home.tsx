"use client";

import { useEffect, useRef } from "react";
import type { CockpitInitialData } from "@/lib/server-data";
import { CockpitHeader } from "@/components/cockpit/cockpit-header";
import { CockpitPrimarySection } from "@/components/cockpit/cockpit-primary-section";
import { CockpitRuntimeSection } from "@/components/cockpit/cockpit-runtime-section";
import { useCockpitSectionProps } from "@/components/cockpit/cockpit-section-props";
import { CockpitProvider } from "./cockpit-provider";

export function CockpitHome({
  initialData,
  variant = "reference",
}: Readonly<{
  initialData: CockpitInitialData;
  variant?: "reference" | "home";
}>) {
  return (
    <CockpitProvider initialData={initialData} variant={variant}>
      <CockpitHomeContent />
    </CockpitProvider>
  );
}

function CockpitHomeContent() {
  const { primarySectionProps, runtimeSectionProps } = useCockpitSectionProps();
  const chatRoot = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const shell = chatRoot.current?.closest<HTMLElement>("[data-console-shell]");
    const viewport = window.visualViewport;
    if (!shell || !viewport) return;
    const updateHeight = () => {
      shell.style.setProperty("--cockpit-visible-height", `${viewport.height}px`);
    };
    updateHeight();
    viewport.addEventListener("resize", updateHeight);
    return () => {
      viewport.removeEventListener("resize", updateHeight);
      shell.style.removeProperty("--cockpit-visible-height");
    };
  }, []);

  return (
    <div ref={chatRoot} data-cockpit-mobile className="@container/cockpit space-y-6 pb-10">
      <div className="hidden lg:block"><CockpitHeader /></div>

      {/* SECTIONS */}
      <CockpitPrimarySection {...primarySectionProps} />
      <CockpitRuntimeSection {...runtimeSectionProps} />
    </div>
  );
}
