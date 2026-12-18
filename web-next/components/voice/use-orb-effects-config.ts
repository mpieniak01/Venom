"use client";

import { useMemo } from "react";

export type OrbEffectsConfig = {
  glassCore?: boolean;
  // 2D CSS effects (from PR 206B)
  ripple: boolean;
  blob: boolean;
  glow: boolean;
  transitions: boolean;
  frequencyRing: boolean;
  coreTexture: boolean;
  particles: boolean;
  stateLabel: boolean;
  // PR 208B — live system metrics bars radiating from orb center
  orbMetricsBars: boolean;
  // PR 248A — interactive hover/click low-GPU effects
  parallaxTilt: boolean;
  interactiveGlow: boolean;
  clickShockwave: boolean;
};

const ALL_OFF: OrbEffectsConfig = {
  glassCore: false,
  ripple: false,
  blob: false,
  glow: false,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: false,
  stateLabel: false,
  orbMetricsBars: false,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

const MINIMAL_PROFILE: OrbEffectsConfig = {
  glassCore: false,
  ripple: false,
  blob: false,
  glow: true,
  transitions: false,
  frequencyRing: false,
  coreTexture: false,
  particles: false,
  stateLabel: true,
  orbMetricsBars: false,
  parallaxTilt: false,
  interactiveGlow: false,
  clickShockwave: false,
};

// Next.js replaces NEXT_PUBLIC_* vars at build time only when referenced by
// their full literal name — dynamic process.env[key] is not replaced in the
// browser bundle. Each flag is therefore read with a static reference.
function isOff(v: string | undefined): boolean {
  return v === "false" || v === "0";
}

export function useOrbEffectsConfig(): OrbEffectsConfig {
  return useMemo(() => {
    if (process.env.NEXT_PUBLIC_ORB_EFFECTS === "off") return ALL_OFF;
    const baseConfig: OrbEffectsConfig = {
      glassCore:           !isOff(process.env.NEXT_PUBLIC_ORB_GLASS_CORE),
      ripple:              !isOff(process.env.NEXT_PUBLIC_ORB_RIPPLE),
      blob:                !isOff(process.env.NEXT_PUBLIC_ORB_BLOB),
      glow:                !isOff(process.env.NEXT_PUBLIC_ORB_GLOW),
      transitions:         !isOff(process.env.NEXT_PUBLIC_ORB_TRANSITIONS),
      frequencyRing:       !isOff(process.env.NEXT_PUBLIC_ORB_FREQUENCY_RING),
      coreTexture:         !isOff(process.env.NEXT_PUBLIC_ORB_CORE_TEXTURE),
      particles:           !isOff(process.env.NEXT_PUBLIC_ORB_PARTICLES),
      stateLabel:          !isOff(process.env.NEXT_PUBLIC_ORB_STATE_LABEL),
      // PR 208B — metrics bars default to false (opt-in)
      orbMetricsBars:      process.env.NEXT_PUBLIC_ORB_METRICS_BARS === "true",
      // PR 248A — interactive effects
      parallaxTilt:        !isOff(process.env.NEXT_PUBLIC_ORB_PARALLAX_TILT),
      interactiveGlow:     !isOff(process.env.NEXT_PUBLIC_ORB_INTERACTIVE_GLOW),
      clickShockwave:      !isOff(process.env.NEXT_PUBLIC_ORB_CLICK_SHOCKWAVE),
    };
    const profile = (process.env.NEXT_PUBLIC_ORB_EFFECT_PROFILE ?? "balanced").toLowerCase();
    if (profile === "minimal") {
      return {
        ...baseConfig,
        ...MINIMAL_PROFILE,
      };
    }
    if (profile === "full") {
      return baseConfig;
    }
    // balanced (default) keeps current per-flag behavior.
    return baseConfig;
  }, []);
}
