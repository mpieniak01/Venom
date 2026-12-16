import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER, PHASE_PRODUCTION_BUILD } from "next/constants";
import { nextDistDir, prepareNextTsconfig } from "./scripts/build-paths.mjs";
import { localAdminApiOrigin, trustedLanDevOrigins } from "./scripts/transport-config.mjs";

const TURBOPACK_ROOT = __dirname;
const WATCH_POLL_INTERVAL_MS = Number(process.env.NEXT_WATCH_POLL_INTERVAL_MS || "1000");
const distDir = nextDistDir();

const nextConfig: NextConfig = {
  transpilePackages: ["humanforge"],
  distDir,
  allowedDevOrigins: trustedLanDevOrigins(),
  env: {
    NEXT_PUBLIC_TRANSPORT_PROFILE: process.env.VENOM_OPERATOR_ACCESS || "secure",
    NEXT_PUBLIC_LOCAL_ADMIN_API_ORIGIN: localAdminApiOrigin(),
  },
  // Ułatwia deployment produkcyjny (docker / serverless)
  output: "standalone",
  // Tracing i watcher dev muszą pracować na tym samym workspace root,
  // inaczej Next 16 ignoruje turbopack.root i wraca do szerszego zakresu repo.
  outputFileTracingRoot: TURBOPACK_ROOT,
  experimental: {
    optimizePackageImports: ["lucide-react", "framer-motion", "chart.js", "mermaid"],
  },
  // Dev watcher musi być ograniczony do samego workspace frontendu.
  turbopack: {
    root: TURBOPACK_ROOT,
  },
  watchOptions: Number.isFinite(WATCH_POLL_INTERVAL_MS) && WATCH_POLL_INTERVAL_MS > 0
    ? { pollIntervalMs: WATCH_POLL_INTERVAL_MS }
    : undefined,
  // API and WS use the streaming Node entry (scripts/serve-with-proxy.mjs).
};

export default function configureNext(phase: string): NextConfig {
  if (phase === PHASE_DEVELOPMENT_SERVER || phase === PHASE_PRODUCTION_BUILD) {
    return {
      ...nextConfig,
      typescript: { tsconfigPath: prepareNextTsconfig(__dirname, distDir) },
    };
  }
  return nextConfig;
}
