"use client";
import { useState } from "react";
import type { VisionSource } from "./vision-stream";

type Catalog = {
  live_profiles: Record<string, string>;
  models: {
    id: string;
    name: string;
    available: boolean;
    features: string[];
  }[];
};
type Profile = {
  analysis_location: string;
  local_engine: string;
  remote_transport: string;
};
type Pipeline = {
  contract_id: string;
  contract_version: number;
  revision: number;
  state: string;
  profile: Profile;
  active_profile?: Profile | null;
  capabilities: { analysis_locations: string[]; local_engines: string[] };
};
const base = "/api/vision/v1/",
  rider = "/api/v1/rider/";
const labels = {
  pl: [
    "Obraz i analiza",
    "Domyślnie",
    "Surowy · bez analizy",
    "Według źródła",
    "Odśwież",
    "Nie potwierdzono ustawień. Odśwież stan.",
    "Stan Pi nieznany",
  ],
  en: [
    "Video and analysis",
    "Default",
    "Raw · no analysis",
    "Source settings",
    "Refresh",
    "Unconfirmed settings. Refresh status.",
    "Pi status unknown",
  ],
  de: [
    "Bild und Analyse",
    "Standard",
    "Rohbild · ohne Analyse",
    "Laut Quelle",
    "Aktualisieren",
    "Einstellungen nicht bestätigt. Bitte aktualisieren.",
    "Pi-Status unbekannt",
  ],
};
async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    cache: "no-store",
    redirect: "error",
    signal: AbortSignal.timeout(10000),
    ...init,
  });
  if (!res.ok) throw new Error("vision_configuration");
  return res.json();
}
async function readPi() {
  const c = await json<{
    device_guard_version: number;
    session: string;
    device_id: string;
  }>(rider + "config");
  if (c.device_guard_version !== 1 || typeof c.session !== "string" || !c.session.trim() ||
      typeof c.device_id !== "string" || !c.device_id.trim())
    throw new Error("rider_not_selected");
  const headers = {
    "X-Rider-Session": c.session,
    "X-Rider-Device-Session": c.session,
    "Content-Type": "application/json",
  };
  const p = await json<Pipeline>(rider + "camera/pipeline", { headers });
  if (
    p.revision < 1 ||
    p.contract_id !== "rider.camera_pipeline" ||
    p.contract_version !== 1 ||
    !Number.isSafeInteger(p.revision) ||
    !p.profile ||
    !Array.isArray(p.capabilities?.local_engines) ||
    !Array.isArray(p.capabilities?.analysis_locations)
  )
    throw new Error("unsupported");
  return { headers, p };
}
type Pi = Awaited<ReturnType<typeof readPi>>;
function confirmPiProfile(
  next: Pipeline,
  previous: Pipeline,
  matches: (profile: Profile) => boolean,
) {
  const validRevision = matches(previous.profile)
    ? next.revision === previous.revision
    : next.revision > previous.revision;
  const validActive = next.active_profile
    ? matches(next.active_profile)
    : next.state === "stopped";
  if (
    next.contract_id !== "rider.camera_pipeline" ||
    next.contract_version !== 1 ||
    !Number.isSafeInteger(next.revision) ||
    !validRevision ||
    !next.profile ||
    !matches(next.profile) ||
    !validActive ||
    next.state === "failed"
  )
    throw new Error("unconfirmed");
}

async function configurePi(value: string, pi: Pi | undefined) {
  if (!pi) throw new Error("unconfirmed");
  const { headers, p } = pi;
  const local = value.startsWith("pi-");
  const analysis_location = local ? "local" : "venom",
    local_engine = local ? value.slice(3) : p.profile.local_engine;
  if (
    !p.capabilities.analysis_locations.includes(analysis_location) ||
    (local && !p.capabilities.local_engines.includes(local_engine))
  )
    throw new Error("unsupported");
  const matches = (a: Profile) =>
    a.analysis_location === analysis_location &&
    (!local || a.local_engine === local_engine);
  const next = matches(p.profile)
    ? await json<Pipeline>(rider + "camera/pipeline", { headers })
    : await json<Pipeline>(rider + "camera/pipeline", {
        method: "POST",
        headers,
        body: JSON.stringify({
          action: "configure",
          contract_version: 1,
          expected_revision: p.revision,
          request_id: Array.from(
            crypto.getRandomValues(new Uint32Array(4)),
          ).join("-"),
          profile: {
            analysis_location,
            local_engine,
            remote_transport: p.profile.remote_transport,
          },
        }),
      });
  confirmPiProfile(next, p, matches);
}

export async function applyVisionMode(
  source: VisionSource,
  value: string,
  pi?: Pi,
) {
  if (source === "rider") {
    await configurePi(value, pi);
    if (value.startsWith("pi-")) return;
  }
  await json(base + "live-profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source, profile: value }),
  });
}

function languageLabels(language: string) {
  if (language.startsWith("en")) return labels.en;
  if (language.startsWith("de")) return labels.de;
  return labels.pl;
}

function sourceLabel(source: VisionSource, location: string | undefined, unknown: string) {
  if (source !== "rider") return source;
  if (location === "local") return "Rider-Pi";
  if (location === "venom") return "Rider-Pi → Venom";
  return "Rider-Pi · " + unknown;
}

function defaultProfileLabel(profile: string | undefined, t: string[]) {
  if (profile === "raw") return t[2];
  if (profile === "provider") return t[3];
  return profile;
}

function currentLocation(error: boolean, open: boolean, profile?: Profile, owner?: string) {
  if (error) return undefined;
  return open ? profile?.analysis_location ?? owner : owner ?? profile?.analysis_location;
}

export function VisionMode({
  source,
  language,
  onChange,
  owner,
}: Readonly<{
  source: VisionSource;
  language?: string;
  onChange?: (local: boolean) => void;
  owner?: string;
}>) {
  const lang =
    language ||
    (typeof document === "undefined" ? "pl" : document.documentElement.lang);
  const t = languageLabels(lang);
  const [catalog, setCatalog] = useState<Catalog>(),
    [pi, setPi] = useState<Pi>();
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(false);
  const [open, setOpen] = useState(false);
  const isPi = source === "rider";
  async function update(value?: string) {
    if (busy) return;
    setBusy(true);
    setError(false);
    try {
      if (value) {
        await applyVisionMode(source, value, pi);
        onChange?.(value.startsWith("pi-"));

        try {
          localStorage.setItem("vision-mode", source + ":" + Date.now());
        } catch {
          /* optional */
        }
      }
      const state = isPi ? await readPi() : undefined;
      const data = await json<Catalog>(base + "status");
      setPi(state);
      setCatalog(data);
    } catch {
      setPi(undefined);
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  const p = pi?.p,
    location = currentLocation(error, open, p?.profile, owner);
  const selected =
    p?.profile.analysis_location === "local"
      ? "pi-" + p.profile.local_engine
      : (catalog?.live_profiles?.[source] ?? "inherit");
  const models =
    catalog?.models.filter(
      (m) => m.available && m.id !== "demo" && m.features.includes("objects"),
    ) ?? [];
  const fallback = catalog?.live_profiles?.default;
  return (
    <details
      onToggle={(event) => {
        setOpen(event.currentTarget.open);
        if (event.currentTarget.open) void update();
      }}
      data-vision-mode={source}
      style={{
        color: "#d4e8fa",
        background: "#0b1c2e",
        border: "1px solid #34516a",
        borderRadius: 8,
        padding: "6px 9px",
        fontSize: 13,
        maxWidth: "100%",
      }}
    >
      <summary style={{ cursor: "pointer" }}>
        {t[0]} ·{" "}
        {sourceLabel(source, location, t[6])}
      </summary>
      {open && (
        <>
          {catalog?.live_profiles && (!isPi || p) && (
            <select
              aria-label={t[0] + " · " + source}
              style={{
                display: "block",
                width: "100%",
                maxWidth: "100%",
                background: "#0b1c2e",
                color: "white",
                padding: 6,
              }}
              value={selected}
              disabled={busy}
              onChange={(event) => void update(event.target.value)}
            >
              {p?.capabilities.analysis_locations.includes("local") && (
                <optgroup label="Rider-Pi">
                  {p.capabilities.local_engines.map((engine) => (
                    <option key={engine} value={"pi-" + engine}>
                      Rider-Pi · {engine}
                    </option>
                  ))}
                </optgroup>
              )}
              {(!p || p.capabilities.analysis_locations.includes("venom")) && (
                <optgroup label="Venom">
                  <option value="inherit">
                    {t[1]} ·{" "}
                    {defaultProfileLabel(fallback, t)}
                  </option>
                  <option value="raw">{t[2]}</option>
                  <option value="provider">Venom · {t[3]}</option>
                  {models.map((m) => (
                    <option key={m.id} value={m.id}>
                      Venom · {m.name}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
          )}
          {error && <div role="alert">{t[5]}</div>}
          <button type="button" disabled={busy} onClick={() => void update()}>
            {busy ? "…" : t[4]}
          </button>
        </>
      )}
    </details>
  );
}
