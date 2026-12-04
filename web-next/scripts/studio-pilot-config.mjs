export const smartLifeModuleId = "smart_home";
export const smartLifeModuleDirectory = "venom-module-smart-life";

export function studioPilotConfigured(env = process.env) {
  const enabled = /^(1|true|yes|on)$/i.test((env.NEXT_PUBLIC_FEATURE_SMART_HOME ?? "").trim());
  const manifests = (env.API_OPTIONAL_MODULES ?? "").split(",");
  return enabled && manifests.some((entry) => {
    const manifest = entry.trim().replace(/^manifest:/, "").replaceAll("\\", "/");
    return manifest === `${smartLifeModuleDirectory}/module.json`
      || manifest.endsWith(`/${smartLifeModuleDirectory}/module.json`);
  });
}
