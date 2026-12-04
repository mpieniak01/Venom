import "server-only";

import { OPTIONAL_MODULE_COMPONENT_LOADERS } from "@/lib/generated/optional-module-components.generated.server";
import { getOptionalModuleComponent } from "@/lib/optional-module-components.server";
import { smartLifeModuleId, studioPilotConfigured } from "../scripts/studio-pilot-config.mjs";

export function isStudioPilotEnabled(): boolean {
  return studioPilotConfigured() && Boolean(OPTIONAL_MODULE_COMPONENT_LOADERS[smartLifeModuleId]);
}

export async function loadStudioPilot() {
  return isStudioPilotEnabled() ? getOptionalModuleComponent(smartLifeModuleId) : null;
}
