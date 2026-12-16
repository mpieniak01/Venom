"use client";

import { publishAvatar, watchAvatar, type SharedAvatar } from "@/lib/avatar/conversation-profile";
import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { AudioLines, ChevronDown, Crosshair, Save, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useLanguage } from "@/lib/i18n";
import { horizontalAvatarEffect, restoredAvatarEffect, type AvatarEffect, type AvatarEffectSettings } from "@/lib/avatar/effect-presets";
import { useAvatarAppearanceTextures } from "./avatar-appearance-textures";
import { AvatarComparisonControls, type AvatarComparison } from "./avatar-comparison";
import { AvatarEffectLibrary, avatarEffectLabel, useAvatarEffects } from "./avatar-effects";
import { AvatarFaceControls } from "./avatar-face-controls";
import { AvatarLibraryControls, avatarLibraryModelLabel, useAvatarLibrary } from "./avatar-library";
import type { AvatarModelSource } from "./avatar-model";
import { AvatarStage, type AvatarStageHandle } from "./avatar-stage";
import { AvatarSkin } from "./avatar-skin";
import { AvatarSpeechComparison, useAvatarSpeech } from "./avatar-speech";
import { useAvatarOperation } from "./use-avatar-operation";
import {
  avatarAppearance, readConversationAvatarProfile,
  type AvatarAppearance, type AvatarFaceAppearance, type AvatarFaceRegion, type AvatarLibraryEntry,
  type ConversationAvatarProfile,
} from "@/lib/avatar/model-library";
import {
  animateAvatarFace, avatarEffectMode, avatarLayers, avatarStageEffects, avatarStates, initialAvatarPose, updateAvatarPose,
  type AvatarBrowserApi, type AvatarFaceSupport, type AvatarFront, type AvatarPose, type AvatarState,
} from "./avatar-state";

const stateNames = Object.keys(avatarStates) as (keyof typeof avatarStates)[];
const rangeClass = "w-full accent-[color:var(--primary)]";
const selectClass = "w-full rounded-xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-2 text-sm";

function AvatarSlider({ label, value, onChange }: Readonly<{
  label: string;
  value: number;
  onChange: (value: number) => void;
}>) {
  const id = useId();
  return (
    <div className="block space-y-1 text-sm">
      <div className="flex justify-between gap-2">
        <label htmlFor={id}>{label}</label>
        <span aria-hidden="true" className="tabular-nums text-[color:var(--text-secondary)]">{Math.round(value * 100)}%</span>
      </div>
      <input id={id} type="range" min={0} max={100} value={Math.round(value * 100)} className={rangeClass}
        onChange={(event) => onChange(event.currentTarget.valueAsNumber / 100)} />
    </div>
  );
}

function useAvatarPose(profile?: ConversationAvatarProfile) {
  const [pose, setPose] = useState({ ...initialAvatarPose, jaw: profile?.jaw ?? null, blink: profile?.blink ?? null });
  useEffect(() => {
    const owner: AvatarBrowserApi = { update: (patch) => setPose((current) => updateAvatarPose(current, patch)) };
    const host = window as Window & { venomAvatar?: AvatarBrowserApi };
    const previous = host.venomAvatar;
    const onAvatarEvent = (event: Event) => owner.update((event as CustomEvent).detail);
    host.venomAvatar = owner;
    window.addEventListener("venom:avatar", onAvatarEvent);
    return () => {
      window.removeEventListener("venom:avatar", onAvatarEvent);
      if (host.venomAvatar !== owner) return;
      if (previous) host.venomAvatar = previous;
      else delete host.venomAvatar;
    };
  }, []);
  return { pose, setPose };
}

function useAvatarFront(model?: AvatarLibraryEntry, profile?: ConversationAvatarProfile) {
  const [orientation, setOrientation] = useState<{ id: string; front: AvatarFront } | null>(
    profile ? { id: profile.modelId, front: profile.front ?? (model?.source === "built-in" ? "+X" : "+Z") } : null,
  );
  const defaultFront = model?.source === "built-in" || model?.format === "fbx" ? "+X" : "+Z";
  const front = orientation && orientation.id === model?.id ? orientation.front : defaultFront;
  return { front, setOrientation };
}

function sourceStatus(hasChanged: boolean, hasOrigin: boolean) {
  if (hasChanged) return "avatar.effectSourceUnsaved";
  return hasOrigin ? "avatar.effectSourceSaved" : "avatar.effectSourceAutomatic";
}

function AvatarSettingsSection({ title, open, children }: Readonly<{
  title: string;
  open?: boolean;
  children: ReactNode;
}>) {
  return (
    <details open={open} className="[&[open]>summary>svg]:rotate-180">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 rounded-lg py-3.5 font-semibold
        focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[color:var(--primary)]
        [&::-webkit-details-marker]:hidden">
        {title}
        <ChevronDown className="size-4 shrink-0 text-[color:var(--text-secondary)]" aria-hidden="true" />
      </summary>
      <div className="space-y-3 pb-4">{children}</div>
    </details>
  );
}

function AvatarPoseControls({ pose, setPose, state, sample }: Readonly<{
  pose: AvatarPose;
  setPose: ReturnType<typeof useAvatarPose>["setPose"];
  state: AvatarState;
  sample: ReturnType<typeof useAvatarSpeech>;
}>) {
  const { t } = useLanguage();
  const { speech, speak, stopSpeech } = sample;
  const speaking = speech?.source === "browser" && speech.status !== "error";
  return (
    <AvatarSettingsSection title={t("avatar.face")}>
      <div className="flex justify-end">
        <Button variant="secondary" size="sm" disabled={pose.jaw === null && pose.blink === null}
          onClick={() => setPose((current) => ({ ...current, jaw: null, blink: null }))}>
          {t("avatar.auto")}
        </Button>
      </div>
      <AvatarSlider label={t("avatar.jaw")} value={pose.jaw ?? 0}
        onChange={(jaw) => setPose((current) => ({ ...current, jaw }))} />
      <AvatarSlider label={t("avatar.blink")} value={animateAvatarFace({ ...pose, state }, 0, true).blink}
        onChange={(blink) => setPose((current) => ({ ...current, blink }))} />
      <Button className="w-full" variant="secondary" size="sm" onClick={speaking ? stopSpeech : speak}>
        {speaking ? <Square className="size-4" aria-hidden="true" /> : <AudioLines className="size-4" aria-hidden="true" />}
        {t(speaking ? "avatar.stopSpeech" : "avatar.testSpeech")}
      </Button>
      {speech?.source === "browser" && speech.status === "error" && <output className="text-sm">{t("avatar.speechError")}</output>}
    </AvatarSettingsSection>
  );
}

export function AvatarEffectSettingsControls({
  overlayEffectId, overlay, overlayStrength, showEffect, effects, settings, overlayDisabled, settingsDisabled,
  appearance, onAppearanceChange,
  onOverlayChange, onOverlayStrengthChange, onSettingsChange,
}: Readonly<{
  appearance: AvatarAppearance;
  onAppearanceChange: (value: AvatarAppearance) => void;
  overlayEffectId?: string;
  overlay: boolean;
  overlayStrength: number;
  showEffect: boolean;
  effects: ReturnType<typeof useAvatarEffects>["effects"];
  settings: AvatarEffectSettings;
  overlayDisabled: boolean;
  settingsDisabled: boolean;
  onOverlayChange: (id: string) => void;
  onOverlayStrengthChange: (strength: number) => void;
  onSettingsChange: (patch: Partial<AvatarEffectSettings>) => void;
}>) {
  const { t } = useLanguage();
  if (!overlayEffectId && !showEffect) return null;
  const mode = avatarEffectMode(appearance);
  function chooseEffect(id: string) {
    if (!id) {
      // Old neural profiles implicitly enabled the effect, so record an explicit mode.
      const effectMode = mode === "legacy" && appearance.mode === "neural" ? "full" : mode;
      onAppearanceChange({ ...appearance, effectMode, overlay: false });
    }
    onOverlayChange(id);
  }
  return (
    <AvatarSettingsSection title={t("avatar.effectSettings")}>
      {overlayEffectId && (
        <fieldset disabled={overlayDisabled} className="space-y-3 disabled:opacity-60">
          <label className="block space-y-1 text-sm font-medium">
            <span>{t("avatar.overlay")}</span>
            <select className={selectClass} value={showEffect ? overlayEffectId : ""}
              onChange={(event) => chooseEffect(event.currentTarget.value)}>
              <option value="">{t("avatar.noOverlay")}</option>
              {effects.map((entry) => (
                <option key={entry.id} value={entry.id}>{avatarEffectLabel(entry, t)}</option>
              ))}
            </select>
          </label>
          <label className="block space-y-1 text-sm font-medium">
            <span>{t("avatar.effectMode")}</span>
            <select className={selectClass} value={mode}
              onChange={(event) => onAppearanceChange({
                ...appearance, effectMode: event.currentTarget.value === "full" ? "full" : "overlay", overlay: showEffect,
              })}>
              {mode === "legacy" && <option value="legacy" disabled>
                {t(appearance.mode === "neural" ? "avatar.legacyFull" : "avatar.legacyOverlay")}
              </option>}
              <option value="overlay">{t("avatar.effectOverlay")}</option>
              <option value="full">{t("avatar.effectFull")}</option>
            </select>
          </label>
          {overlay && <AvatarSlider label={t("avatar.overlayStrength")} value={overlayStrength}
            onChange={onOverlayStrengthChange} />}
        </fieldset>
      )}
      {showEffect && <fieldset disabled={settingsDisabled} className="space-y-3 disabled:opacity-50">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="flex items-center gap-2 text-sm">
            <input type="color" value={settings.tint ?? "#54c5c6"}
              className="size-8 cursor-pointer rounded-lg border border-white/25 bg-transparent p-0.5"
              onChange={(event) => onSettingsChange({ tint: event.currentTarget.value })} />
            {t("avatar.effectTint")}
          </label>
          <Button size="sm" variant={settings.tint ? "secondary" : "primary"} aria-pressed={!settings.tint}
            onClick={() => onSettingsChange({ tint: undefined })}>{t("avatar.tintAuto")}</Button>
        </div>
        <label className="block space-y-1 text-sm">
          <span>{t("avatar.effectDirection")}</span>
          <select className={selectClass} value={settings.direction}
            onChange={(event) => onSettingsChange({ direction: event.currentTarget.value === "vertical" ? "vertical" : "horizontal" })}>
            <option value="horizontal">{t("avatar.effectDirectionHorizontal")}</option>
            <option value="vertical">{t("avatar.effectDirectionVertical")}</option>
          </select>
        </label>
        {(["gradation", "density", "glow", "speed"] as const).map((key) => (
          <AvatarSlider key={key} label={t(`avatar.${key}`)} value={settings[key]}
            onChange={(value) => onSettingsChange({ [key]: value })} />
        ))}
      </fieldset>}
    </AvatarSettingsSection>
  );
}

function useConversationProfile() {
  const [initial, setInitial] = useState<SharedAvatar | null>();
  const [profile, setProfile] = useState<ConversationAvatarProfile>();
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (!saved) return;
    const timer = window.setTimeout(() => setSaved(false), 2000);
    return () => window.clearTimeout(timer);
  }, [saved]);
  const [failed, setFailed] = useState(false);

  const [legacy, setLegacy] = useState<ConversationAvatarProfile>();
  const [offline, setOffline] = useState(false);
  useEffect(() => {
    let active = true;
    const stop = watchAvatar((shared) => {
      setInitial(current => current === undefined ? shared ?? null : current);
      setOffline(false);
      setProfile(shared?.profile);
      if (!shared) void readConversationAvatarProfile().then(local => {
        if (active) setLegacy(local);
      }).catch(() => undefined);
    }, "initial", () => setOffline(true));
    return () => { active = false; stop(); };
  }, []);

  async function save(next: ConversationAvatarProfile, model?: File) {
    setSaved(false);
    setSaving(true);
    setFailed(false);
    try {
      await publishAvatar(next, model);
      setSaved(true);
    }
    catch { setFailed(true); }
    finally { setSaving(false); }
  }

  return { initial, saved, saving, failed: failed || offline, save, openLocal: () => setInitial((current) => current === undefined ? null : current),
    legacy: profile ? undefined : legacy };
}

function useAvatarEffectPreview(modelId: string | undefined, effects: ReturnType<typeof useAvatarEffects>,
                                profile?: ConversationAvatarProfile) {
  const [saved, setSaved] = useState(profile);
  const preset = saved && saved.hasEffect !== false ? saved.effect : undefined;
  const restored = preset && restoredAvatarEffect(preset);
  const [draftEffectId, setDraftEffectId] = useState<string>();
  const draftEffect = effects.effects.find(({ id }) => id === draftEffectId);
  const assigned = draftEffect ? { ...draftEffect, origin: effects.originFor(draftEffect.id) } : effects.effect;
  const [draft, setDraft] = useState<{ modelId: string | undefined; effect: AvatarEffect | undefined; settings: AvatarEffectSettings }>();
  const activeDraft = draft?.modelId === modelId ? draft : undefined;
  const activeEffect = saved ? restored : assigned;
  const effect = activeDraft && activeDraft.effect?.id !== activeEffect?.id ? activeDraft.effect : activeEffect;
  const [comparisonDraft, setComparisonDraft] = useState<AvatarComparison>();
  const comparison = comparisonDraft?.modelId === modelId ? comparisonDraft : undefined;
  const comparedEffect = comparison && effects.effects.find(({ id }) => id === comparison[comparison.active]);
  const settings = activeDraft?.settings ?? effect ?? saved?.effect ?? horizontalAvatarEffect;
  const previewSettings = comparedEffect ? { ...comparedEffect, origin: effects.originFor(comparedEffect.id) } : settings;
  return { effect, draftEffect: restored ?? draftEffect, saved, setSaved, comparison, comparedEffect, settings, previewSettings,
    setDraftEffectId, setComparisonDraft, setDraft };
}

export function AvatarStudio() {
  const conversation = useConversationProfile();
  const { t } = useLanguage();
  if (conversation.initial === undefined) {
    return conversation.failed
      ? <div className="space-y-3">
          <p role="alert" className="text-sm text-amber-300">{t("avatar.conversationError")}</p>
          <Button size="sm" variant="secondary" onClick={conversation.openLocal}>{t("avatar.conversationOpenLocal")}</Button>
        </div>
      : <output>{t("avatar.loadingModel")}</output>;
  }
  return <StudioEditor conversation={conversation} initial={conversation.initial ?? undefined} />;
}

function profileSaveLabel(saving: boolean, saved: boolean) {
  if (saving) return "avatar.conversationSaving";
  if (saved) return "avatar.conversationSaved";
  return "avatar.conversationSave";
}

function StudioProfileNotice({ conversation }: Readonly<{ conversation: ReturnType<typeof useConversationProfile> }>) {
  const { t } = useLanguage();
  const { failed, legacy, saving, save } = conversation;
  return (
    <>
      {failed && <p role="alert" className="text-sm text-amber-300">{t("avatar.conversationError")}</p>}
      {legacy && (
        <Button size="sm" variant="secondary" disabled={saving} onClick={() => void save(legacy)}>
          {t("avatar.conversationMigrate", { name: legacy.modelName })}
        </Button>
      )}
    </>
  );
}

function StudioEditor({ conversation, initial }: Readonly<{
  conversation: ReturnType<typeof useConversationProfile>;
  initial?: SharedAvatar;
}>) {
  const profile = initial?.profile;
  const [view, setView] = useState(profile?.view);
  const { t, language } = useLanguage();
  const [stage, setStage] = useState<AvatarStageHandle | null>(null);
  const { pose, setPose } = useAvatarPose(profile);
  const sample = useAvatarSpeech(t("avatar.speechSample"), language);
  const operation = useAvatarOperation();
  const library = useAvatarLibrary(resetPreview, operation, initial);
  const selectedModel = library.selection?.entry;
  const modelSource = library.selection?.source ?? null;
  const [faceSupport, setFaceSupport] = useState<{ source: AvatarModelSource; regions: AvatarFaceSupport }>();
  const reportFaceSupport = useCallback((source: AvatarModelSource, regions: AvatarFaceSupport) => {
    setFaceSupport({ source, regions });
  }, []);
  const { front, setOrientation } = useAvatarFront(selectedModel, profile);
  const modelName = selectedModel && avatarLibraryModelLabel(selectedModel, t);
  const localModel = library.entries.some(entry => entry.id === selectedModel?.id);
  const effects = useAvatarEffects(selectedModel?.id, operation, library.syncError, localModel);
  const {
    effect, draftEffect, saved, setSaved, comparison, comparedEffect, settings, previewSettings,
    setDraftEffectId, setComparisonDraft, setDraft,
  } = useAvatarEffectPreview(selectedModel?.id, effects, profile);
  const effectRevision = useRef(0);
  const [sourceTarget, setSourceTarget] = useState<{ modelId: string; effectId: string }>();
  const [draftAppearance, setDraftAppearance] = useState<{ modelId: string; value: AvatarAppearance } | undefined>(
    profile && { modelId: profile.modelId, value: profile.appearance },
  );
  const appearanceDraft = draftAppearance?.modelId === selectedModel?.id ? draftAppearance : undefined;
  const appearance = appearanceDraft?.value ?? avatarAppearance(selectedModel);
  const [effectsVisible, setEffectsVisible] = useState(profile?.effectsVisible ?? true);
  const { material: previewMaterial, overlay, overlayStrength, showEffect, effectMode } =
    avatarLayers(appearance, !!effect, !!comparedEffect);
  const { texture, face, iris, lips, irisTexture, lipTexture, skinTextureFailed, faceTextureFailed } =
    useAvatarAppearanceTextures(appearance, appearance.mode);
  const appearanceReady = library.storage === "ready";
  const appearanceFailed = selectedModel && library.appearanceState[selectedModel.id] === "failed";
  function setAppearance(next: AvatarAppearance) {
    if (selectedModel && appearanceReady) setDraftAppearance({ modelId: selectedModel.id, value: next });
  }
  function setMaterial(next: AvatarAppearance) {
    // Migrate only the draft when the user explicitly picks a new base.
    setAppearance(avatarEffectMode(appearance) === "legacy"
      ? { ...next, effectMode: "overlay", overlay: showEffect }
      : next);
  }
  function setFaceAppearance(region: AvatarFaceRegion, value: AvatarFaceAppearance) {
    const key = appearance.mode === "natural" ? "naturalFace" : "face";
    setAppearance({ ...appearance, [key]: { ...face, [region]: value } });
  }
  const canEdit = effects.canEdit;
  const canPick = !!selectedModel && !!effect && !comparison && showEffect && effectsVisible && !library.busy
    && (!overlay || overlayStrength > 0);
  const picking = canPick && sourceTarget?.modelId === selectedModel?.id && sourceTarget?.effectId === effect?.id;
  const sourceChanged = JSON.stringify(settings.origin) !== JSON.stringify(effect?.origin);

  function editEffect(patch: Partial<AvatarEffectSettings>) {
    effectRevision.current += 1;
    setDraft({ modelId: selectedModel?.id, effect, settings: { ...settings, ...patch } });
  }

  function applyEffect() {
    clearEffectPreview();
    if (!selectedModel || !appearanceReady) return;
    const { id } = selectedModel;
    setDraftAppearance((current) => {
      const latest = current?.modelId === id ? current.value : avatarAppearance(selectedModel);
      return avatarLayers(latest, true, false).showEffect
        ? current : { modelId: id, value: { ...latest, overlay: true } };
    });
  }

  function finishAssignment() {
    const revision = effectRevision.current;
    return (currentModel: boolean) => {
      if (currentModel && effectRevision.current === revision) applyEffect();
    };
  }

  function saveEffectSource() {
    if (!effect) return;
    const origin = settings.origin;
    void effects.assign(effect.id, (currentModel) => {
      if (currentModel && saved) {
        setSaved((current) => current === saved ? { ...current, effect: { ...current.effect, origin } } : current);
      }
    }, origin ?? null);
  }

  function clearEffectPreview() {
    effectRevision.current += 1;
    setSaved(undefined);
    setDraftEffectId(undefined);
    setDraft(undefined);
    setSourceTarget(undefined);
    setComparisonDraft(undefined);
  }

  function previewEffect(id: string) {
    if (id === effect?.id) {
      if (!showEffect) setAppearance({ ...appearance, overlay: true });
      return;
    }
    applyEffect();
    setDraftEffectId(id === effects.effect?.id ? undefined : id);
  }

  function compareEffects() {
    const first = effect ?? effects.effects[0];
    const second = effects.effects.find(({ id }) => id !== first?.id);
    if (!selectedModel || !first || !second) return;
    setSourceTarget(undefined);
    setComparisonDraft({ modelId: selectedModel.id, A: first.id, B: second.id, active: "A", playing: false });
  }
  function resetPreview() {
    setView(undefined);
    stage?.resetCamera();
    sample.stopSpeech();
    setPose(initialAvatarPose);
    setOrientation(null);
    setDraftAppearance(undefined);
    clearEffectPreview();
  }

  function saveProfile() {
    if (!selectedModel || !modelName || !stage || comparison) return;
    void conversation.save({
      modelId: selectedModel.id, modelName, appearance, effect: { ...settings, id: effect?.id, name: effect?.name }, hasEffect: !!effect, effectsVisible, front,
      view: stage.getView(), jaw: pose.jaw, blink: pose.blink,
    }, modelSource instanceof File ? modelSource : undefined);
  }

  const state = sample.speech?.status === "speaking" ? "SPEAKING" : pose.state;
  const stageEffects = avatarStageEffects({
    material: previewMaterial, baseMaterial: appearance.mode, effectMode, overlayStrength, visible: effectsVisible, comparison, picking, state,
  });
  const visibleEffect = comparedEffect ?? effect;
  const externalEffect = effect && !effects.effects.some(item => item.id === effect.id) ? effect : undefined;
  const saveLabel = profileSaveLabel(conversation.saving, conversation.saved);
  const availableEffects = externalEffect ? [externalEffect, ...effects.effects] : effects.effects;

  return (
    <div className="ui-avatar-studio min-w-0">
      <div className="grid items-start gap-6 @min-[54rem]/avatar:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="contents @min-[54rem]/avatar:block @min-[54rem]/avatar:min-w-0 @min-[54rem]/avatar:space-y-6">
          <AvatarStage ref={setStage} source={modelSource} modelName={modelName} onFaceSupport={reportFaceSupport}
            effectsVisible={effectsVisible}
            headerActions={
              <Button size="sm" className="font-sans" disabled={!stage || !selectedModel || !appearanceReady
                || effects.status === "loading" || effects.syncError || library.busy || !!comparison || conversation.saving}
                onClick={saveProfile}>
                <Save className="size-4 shrink-0" aria-hidden="true" />
                <span aria-live="polite">{t(saveLabel)}</span>
              </Button>
            }
            onResetView={() => setView(undefined)}
            onToggleEffects={() => setEffectsVisible((visible) => !visible)}
            display={{ ...pose, ...previewSettings, ...stageEffects, view, front, state, getSpeechJaw: sample.getSpeechJaw,
              skinColor: appearance.color, skinTexture: texture?.image,
              face: {
                iris: { ...iris, texture: irisTexture?.image },
                lips: { ...lips, texture: lipTexture?.image },
              } }}
            onSourcePicked={(origin) => {
              if (picking) editEffect({ origin });
            }} />
          <StudioProfileNotice conversation={conversation} />
          <div className="order-1 min-w-0 space-y-6">
            {!comparison && effect && showEffect && (
              <section aria-label={t("avatar.effectSource")}
                className="glass-panel flex flex-wrap items-center gap-2 p-4 sm:px-6">
                <Button size="sm" variant="secondary" aria-pressed={picking} disabled={!canPick || state === "OFFLINE"}
                  onClick={() => setSourceTarget(picking || !selectedModel ? undefined : {
                    modelId: selectedModel.id, effectId: effect.id,
                  })}>
                  <Crosshair className="size-4" aria-hidden="true" />
                  {t(picking ? "avatar.effectSourceDone" : "avatar.effectSourcePick")}
                </Button>
                <Button size="sm" variant="secondary" disabled={!canPick || !settings.origin}
                  onClick={() => editEffect({ origin: undefined })}>
                  {t("avatar.effectSourceDefault")}
                </Button>
                <Button size="sm" variant="secondary" disabled={!!externalEffect || !localModel || !canPick || !canEdit || !sourceChanged}
                  onClick={saveEffectSource}>
                  {t("avatar.effectSourceSave")}
                </Button>
                <output className="text-xs text-[color:var(--text-secondary)]">
                  {t(sourceStatus(sourceChanged, !!settings.origin))}
                </output>
              </section>
            )}
            <AvatarComparisonControls effects={effects.effects} comparison={comparison}
              disabled={!!externalEffect || !localModel || !canEdit || !selectedModel}
              onStart={compareEffects} onChange={setComparisonDraft} onClose={() => setComparisonDraft(undefined)}
              onAssign={(id) => { void effects.assign(id, finishAssignment()); }} />
            <section aria-label={t("avatar.library")} className="glass-panel space-y-3 p-4 sm:px-6 sm:py-5">
              <h2 className="heading-h3 leading-tight">{t("avatar.library")}</h2>
              <AvatarLibraryControls library={library} refreshEffects={effects.refresh}
                effectsReady={effects.status === "ready" && !effects.syncError}
                previewOnly={!!appearanceDraft || !!draftEffect || !!comparison || (!!effect && JSON.stringify(settings) !== JSON.stringify(effect))} />
            </section>
          </div>
        </div>
        <div className="min-w-0 space-y-6">
          <AvatarEffectLibrary externalEffect={externalEffect} library={effects} modelName={modelName} settings={settings}
            previewEffectId={effect?.id} comparing={!!comparison} onPreview={previewEffect} prepareAssignment={finishAssignment} />
          <section aria-label={t("avatar.settingsTitle")}
            className="glass-panel min-w-0 divide-y divide-[color:var(--ui-border)] px-4 font-sans sm:px-6">
            {localModel && selectedModel && (appearanceDraft || appearanceFailed) && <div className="space-y-2 py-3">
              {appearanceFailed && <p role="alert" className="text-xs text-amber-300">{t("avatar.skinSaveError")}</p>}
              <Button size="sm" variant="secondary" disabled={library.busy || !!comparison}
                onClick={() => {
                  library.changeAppearance(selectedModel.id, appearance);
                  setDraftAppearance(undefined);
                }}>
                {t("avatar.saveModelAppearance")}
              </Button>
            </div>}
            <AvatarSettingsSection title={t("avatar.state")} open>
              <div className="flex flex-wrap gap-2">
                {stateNames.map((name) => (
                  <Button key={name} variant={state === name ? "primary" : "secondary"} size="sm"
                    aria-pressed={state === name} onClick={() => {
                      sample.stopSpeech();
                      setPose((current) => ({ ...current, state: name }));
                    }}>
                    {t(`avatar.states.${name}`)}
                  </Button>
                ))}
              </div>
            </AvatarSettingsSection>
            <AvatarSettingsSection title={t("avatar.speechComparison")} open>
              <AvatarSpeechComparison sample={sample} manualJaw={pose.jaw !== null} />
            </AvatarSettingsSection>
            <AvatarSettingsSection title={t("avatar.material")}>
              {effectsVisible && effectMode === "full" && (
                <p className="text-xs text-[color:var(--text-secondary)]">{t("avatar.fullMaterialHint")}</p>
              )}
              <div className="grid grid-cols-2 gap-2">
                {(["original", "natural", "neural", "clay", "pearl", "copper"] as const).map((mode) => (
                  <Button key={mode} variant={appearance.mode === mode ? "primary" : "secondary"} size="sm"
                    className="justify-center"
                    aria-pressed={appearance.mode === mode}
                    disabled={!appearanceReady || !selectedModel || library.busy || !!comparison}
                    onClick={() => setMaterial({ ...appearance, mode })}>
                    {t(`avatar.${mode}`)}
                  </Button>
                ))}
              </div>
              {selectedModel && <AvatarSkin key={selectedModel.id} appearance={appearance}
                disabled={!appearanceReady || !!comparison || library.busy}
                failed={skinTextureFailed}
                onChange={setMaterial} operation={operation} />}
            </AvatarSettingsSection>
            {selectedModel && <AvatarSettingsSection title={t("avatar.faceAppearance")}>
              <AvatarFaceControls key={selectedModel.id} face={face}
                available={faceSupport?.source === modelSource ? faceSupport.regions : undefined}
                disabled={!appearanceReady || !!comparison || library.busy}
                failed={faceTextureFailed}
                onChange={setFaceAppearance} operation={operation} />
            </AvatarSettingsSection>}
            <AvatarEffectSettingsControls
              appearance={appearance} overlayEffectId={visibleEffect?.id ?? effects.effect?.id}
              onAppearanceChange={setAppearance}
              overlay={overlay} overlayStrength={overlayStrength} showEffect={showEffect}
              effects={availableEffects} settings={previewSettings}
              overlayDisabled={!appearanceReady || !canEdit || !!comparison} settingsDisabled={!selectedModel || !!comparison || library.busy}
              onOverlayChange={(id) => {
                if (!id) setSourceTarget(undefined);
                else previewEffect(id);
              }}
              onOverlayStrengthChange={(value) => setAppearance({ ...appearance, overlayStrength: value })}
              onSettingsChange={editEffect} />
            <AvatarPoseControls pose={pose} setPose={setPose} state={state} sample={sample} />
            {selectedModel && <AvatarSettingsSection title={t("avatar.model")}>
              <label className="block space-y-1 text-sm">
                <span>{t("avatar.front")}</span>
                <select className={selectClass} value={front}
                  onChange={(event) => setOrientation({ id: selectedModel.id, front: event.currentTarget.value as AvatarFront })}>
                  {["+Z", "+X", "−Z", "−X"].map((direction) => <option key={direction}>{direction}</option>)}
                </select>
              </label>
            </AvatarSettingsSection>}
          </section>
        </div>
      </div>
    </div>
  );
}
