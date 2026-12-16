"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { useTranslation } from "@/lib/i18n";
import {
  DEFAULT_PERSONALITY,
  PERSONALITY_FIELDS,
  PERSONALITY_KEYS,
  isPersonalityKey,
  readPersonality,
  type PersonalityConfig,
} from "@/lib/personality-config";
import { writeRuntimeConfig } from "@/lib/runtime-config-write";

type ProfileDraft = { saved: PersonalityConfig; draft: PersonalityConfig };
type Notice = "saved" | "savedRestart" | "saveError" | "forbidden";

export function PersonalityPanel({ active, parameter }: Readonly<{ active: boolean; parameter: string | null }>) {
  const t = useTranslation();
  const [profile, setProfile] = useState<ProfileDraft | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const saveGeneration = useRef(0);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const generation = saveGeneration.current;
    async function load() {
      try {
        const response = await fetch("/api/v1/config/runtime", { signal: controller.signal, cache: "no-store" });
        const result = await response.json();
        if (!response.ok || result?.status !== "success") throw new Error("personality_config_unavailable");
        const saved = readPersonality(result.config);
        if (controller.signal.aborted || generation !== saveGeneration.current) return;
        setLoadFailed(false);
        setProfile(current => {
          const draft = { ...saved };
          if (current) {
            for (const key of PERSONALITY_KEYS) {
              if (current.draft[key] !== current.saved[key]) draft[key] = current.draft[key];
            }
          }
          return { saved, draft };
        });
      } catch {
        if (!controller.signal.aborted && generation === saveGeneration.current) setLoadFailed(true);
      }
    }
    void load();
    return () => controller.abort();
  }, [active, attempt]);

  const loaded = profile !== null;
  useEffect(() => {
    if (active && loaded && isPersonalityKey(parameter)) {
      document.getElementById("personality-" + parameter)?.focus();
    }
  }, [active, loaded, parameter]);

  if (loadFailed) return <div className="space-y-3">
    <p role="alert">{t("config.personality.loadError")}</p>
    <Button type="button" variant="secondary" onClick={() => { setLoadFailed(false); setAttempt(value => value + 1); }}>
      {t("config.personality.retry")}
    </Button>
  </div>;

  if (!profile) return <output className="block">{t("config.parameters.loading")}</output>;

  const { saved, draft } = profile;
  const changed = PERSONALITY_KEYS.filter(key => draft[key] !== saved[key]);
  const hasDefaults = PERSONALITY_KEYS.every(key => draft[key] === DEFAULT_PERSONALITY[key]);

  function updateDraft(next: PersonalityConfig) {
    setProfile(current => current && { ...current, draft: next });
    setNotice(null);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || changed.length === 0) return;
    setSaving(true);
    setNotice(null);
    try {
      const result = await writeRuntimeConfig(Object.fromEntries(changed.map(key => [key, draft[key]])));
      if (result.ok) {
        saveGeneration.current += 1;
        setLoadFailed(false);
        setProfile({ saved: draft, draft });
        setNotice(result.restartRequired.includes("backend") ? "savedRestart" : "saved");
      } else {
        setNotice(result.status === 403 ? "forbidden" : "saveError");
      }
    } catch {
      setNotice("saveError");
    } finally {
      setSaving(false);
    }
  }

  return <form className="glass-panel max-w-3xl space-y-5 rounded-2xl box-muted p-5 sm:p-6" onSubmit={save}>
    <h2 className="heading-h3">{t("config.personality.savedProfile")}</h2>
    <p className="text-sm text-theme-muted">{t("config.personality.applyHint")}</p>
    <fieldset disabled={saving} className="min-w-0 divide-y divide-theme">
      {PERSONALITY_KEYS.map(key => {
        const id = "personality-" + key;
        return <div key={key} className="grid gap-2 py-4 sm:grid-cols-[minmax(0,1fr)_12rem] sm:items-start">
          <div className="space-y-1">
            <label htmlFor={id} className="text-sm font-medium">{t("config.personality." + key)}</label>
            <p id={id + "-hint"} className="text-sm text-theme-muted">{t("config.personality.hints." + key)}</p>
          </div>
          <select
            id={id}
            aria-describedby={id + "-hint"}
            value={draft[key]}
            onChange={event => updateDraft({ ...draft, [key]: event.target.value })}
            className="w-full rounded-lg border border-theme bg-theme-overlay px-3 py-2 text-sm text-theme-primary"
          >
            {PERSONALITY_FIELDS[key].map(option => <option key={option} value={option}>
              {t(option === "off" && key === "AGENT_PERSONALITY_STYLE" ? "config.personality.styleOff" : "config.personality.options." + option)}
            </option>)}
          </select>
        </div>;
      })}
    </fieldset>
    <p className="text-sm text-theme-muted">
      {t("config.personality.taskPreferencesHint")}{" "}
      <Link href="/brain" className="text-theme-primary underline underline-offset-2">
        {t("config.personality.openMemory")}
      </Link>
    </p>
    {notice && <div className="console-box rounded-lg border border-theme p-3 text-sm">
      {notice === "saved" || notice === "savedRestart"
        ? <output>{t("config.personality." + notice)}</output>
        : <p role="alert">{t("config.personality." + notice)}</p>}
    </div>}
    <div className="flex flex-wrap items-center justify-between gap-3">
      <Button type="button" variant="ghost" disabled={saving || hasDefaults} onClick={() => updateDraft(DEFAULT_PERSONALITY)}>
        {t("config.personality.defaults")}
      </Button>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="secondary" disabled={saving || changed.length === 0} onClick={() => updateDraft(saved)}>
          {t("config.personality.discard")}
        </Button>
        <Button type="submit" disabled={saving || changed.length === 0}>
          {t("config.parameters.buttons." + (saving ? "saving" : "save"))}
        </Button>
      </div>
    </div>
  </form>;
}
