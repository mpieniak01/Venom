import "server-only";

import { studioPilotConfigured } from "../../web-next/scripts/studio-pilot-config.mjs";
import { pilotLoader } from "./studio-pilot.generated";

export function isStudioPilotEnabled(): boolean {
  return studioPilotConfigured() && pilotLoader !== null;
}

export async function loadStudioPilot() {
  if (!isStudioPilotEnabled() || !pilotLoader) return null;
  try {
    return await pilotLoader();
  } catch {
    return null;
  }
}
