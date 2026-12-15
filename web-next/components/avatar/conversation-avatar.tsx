"use client";

import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { ChevronDown, ChevronUp, Grip, PanelRight, ScanFace, SquareArrowOutUpRight, X } from "lucide-react";
import { createPortal } from "react-dom";
import { useTranslation } from "@/lib/i18n";
import { horizontalAvatarEffect } from "@/lib/avatar/effect-presets";
import {
  avatarAppearance,
  builtInAvatarModels,
  conversationAvatarProfileChangedEvent,
  readAvatarModelFile,
  readConversationAvatarProfile,
  type ConversationAvatarProfile,
} from "@/lib/avatar/model-library";
import { useAvatarAppearanceTextures } from "./avatar-appearance-textures";
import { AvatarStage } from "./avatar-stage";
import type { AvatarModelSource } from "./avatar-model";
import { avatarLayers, avatarStageEffects, initialAvatarPose, type AvatarState } from "./avatar-state";

type ResolvedProfile = { profile: ConversationAvatarProfile; source: AvatarModelSource };
type Position = { x: number; y: number };

const tripo = builtInAvatarModels[0];
const defaultAvatar: ResolvedProfile = {
  source: tripo.url,
  profile: {
    modelId: tripo.id,
    modelName: tripo.name,
    appearance: avatarAppearance(tripo),
    effect: horizontalAvatarEffect,
    effectsVisible: true,
    front: "+X",
  },
};

async function loadAvatar(previous?: ResolvedProfile): Promise<ResolvedProfile> {
  const profile = await readConversationAvatarProfile();
  if (!profile) return defaultAvatar;
  if (previous?.profile.modelId === profile.modelId) {
    return { profile, source: previous.source };
  }
  const builtIn = builtInAvatarModels.find(({ id }) => id === profile.modelId);
  return { profile, source: builtIn?.url ?? await readAvatarModelFile(profile.modelId) };
}

function useConversationAvatar() {
  const [avatar, setAvatar] = useState<ResolvedProfile>();
  useEffect(() => {
    let generation = 0;
    let currentAvatar: ResolvedProfile | undefined;
    const refresh = () => {
      const current = ++generation;
      void loadAvatar(currentAvatar).catch(() => defaultAvatar).then((next) => {
        if (current !== generation) return;
        currentAvatar = next;
        setAvatar(next);
      });
    };
    refresh();
    window.addEventListener(conversationAvatarProfileChangedEvent, refresh);
    window.addEventListener("focus", refresh);
    return () => {
      generation++;
      window.removeEventListener(conversationAvatarProfileChangedEvent, refresh);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  return avatar;
}

function ConversationScene({ avatar, state, getSpeechJaw }: Readonly<{
  avatar: ResolvedProfile;
  state: AvatarState;
  getSpeechJaw?: () => number | undefined;
}>) {
  const { profile, source } = avatar;
  const { appearance, effect, effectsVisible } = profile;
  const { material, overlayStrength } = avatarLayers(appearance, profile.hasEffect !== false, false);
  const textureMaterial = material === "neural" && !effectsVisible ? "original" : material;
  const { texture, iris, lips, irisTexture, lipTexture } = useAvatarAppearanceTextures(appearance, textureMaterial);
  const layers = avatarStageEffects({ material, overlayStrength, visible: effectsVisible, picking: false, state });
  return (
    <AvatarStage compact source={source} modelName={profile.modelName} effectsVisible={effectsVisible}
      display={{
        ...initialAvatarPose, ...effect, ...layers, state,
        front: profile.front ?? (profile.modelId === tripo.id ? "+X" : "+Z"),
        getSpeechJaw: getSpeechJaw && (() => getSpeechJaw() ?? 0),
        skinColor: appearance.color, skinTexture: texture?.image,
        face: {
          iris: { ...iris, texture: irisTexture?.image },
          lips: { ...lips, texture: lipTexture?.image },
        },
      }} />
  );
}

function fitPosition(position: Position, panel: HTMLElement): Position {
  const edge = 8;
  return {
    x: Math.max(edge, Math.min(position.x, window.innerWidth - panel.offsetWidth - edge)),
    y: Math.max(edge, Math.min(position.y, window.innerHeight - panel.offsetHeight - edge)),
  };
}

const positionKey = "venom.conversation-avatar.position";

function savedPosition(): Position | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(positionKey) ?? "null");
    if (Number.isFinite(value?.x) && Number.isFinite(value?.y)) return { x: value.x, y: value.y };
  } catch {
    // Storage is optional in private browsing.
  }
}

const actionClass = "grid size-8 shrink-0 cursor-pointer place-items-center rounded-lg text-slate-300 hover:bg-white/10 hover:text-white focus-visible:outline-cyan-300";

function ConversationAvatarHeader({
  modelName, floating, minimized, startDrag, moveDrag, endDrag, toggleMinimized, onLayoutChange, onClose,
}: Readonly<{
  modelName: string;
  floating: boolean;
  minimized: boolean;
  startDrag: (event: PointerEvent<HTMLDivElement>) => void;
  moveDrag: (event: PointerEvent<HTMLDivElement>) => void;
  endDrag: () => void;
  toggleMinimized: () => void;
  onLayoutChange?: (layout: "dock" | "float") => void;
  onClose: () => void;
}>) {
  const t = useTranslation();
  const layoutLabel = t(floating ? "avatar.conversationDock" : "avatar.conversationFloat");
  const minimizeLabel = t(minimized ? "avatar.conversationExpand" : "avatar.conversationMinimize");
  return (
    <header className="flex items-center border-b border-white/10 bg-white/[0.03] pr-1">
      <div className={`flex min-w-0 flex-1 select-none items-center gap-2 py-3 pl-3 pr-1 ${floating ? "touch-none cursor-grab active:cursor-grabbing" : ""}`}
        title={floating ? t("avatar.conversationMove") : modelName}
        onPointerDown={floating ? startDrag : undefined}
        onPointerMove={floating ? moveDrag : undefined}
        onLostPointerCapture={floating ? endDrag : undefined}>
        {floating
          ? <Grip size={16} className="shrink-0 text-cyan-300" aria-hidden="true" />
          : <ScanFace size={16} className="shrink-0 text-cyan-300" aria-hidden="true" />}
        <span className="truncate text-sm font-semibold" title={modelName}>{modelName}</span>
      </div>
      {onLayoutChange && (
        <button type="button" className={actionClass} aria-label={layoutLabel} title={layoutLabel}
          onClick={() => onLayoutChange(floating ? "dock" : "float")}>
          {floating ? <PanelRight size={16} aria-hidden="true" /> : <SquareArrowOutUpRight size={16} aria-hidden="true" />}
        </button>
      )}
      <button type="button" className={actionClass} aria-expanded={!minimized}
        aria-label={minimizeLabel} title={minimizeLabel} onClick={toggleMinimized}>
        {minimized ? <ChevronUp size={18} aria-hidden="true" /> : <ChevronDown size={18} aria-hidden="true" />}
      </button>
      <button type="button" className={actionClass} aria-label={t("avatar.conversationHide")}
        title={t("avatar.conversationHide")} onClick={onClose}>
        <X size={16} aria-hidden="true" />
      </button>
    </header>
  );
}

export function ConversationAvatar({ state, getSpeechJaw, layout = "float", preferSidebar = false, onLayoutChange, onClose, id }: Readonly<{
  state: AvatarState;
  getSpeechJaw?: () => number | undefined;
  layout?: "dock" | "float";
  preferSidebar?: boolean;
  onLayoutChange?: (layout: "dock" | "float") => void;
  onClose: () => void;
  id?: string;
}>) {
  const t = useTranslation();
  const avatar = useConversationAvatar();
  const [minimized, setMinimized] = useState(false);
  const [position, setPosition] = useState<Position | undefined>(savedPosition);
  const [sidebarPosition, setSidebarPosition] = useState<Position>();
  const panel = useRef<HTMLElement>(null);
  const drag = useRef<{ id: number; offset: Position; position?: Position }>(null);
  const floating = layout === "float";
  const useSidebarPosition = floating && preferSidebar && !position && Boolean(avatar);

  useLayoutEffect(() => {
    if (!useSidebarPosition) return;
    const element = panel.current;
    const sidebar = document.getElementById("desktop-sidebar-navigation");
    const navigation = sidebar?.querySelector("nav");
    if (!element || !sidebar || !navigation) return;

    const update = () => {
      const area = sidebar.getBoundingClientRect();
      const top = navigation.getBoundingClientRect().bottom + 16;
      const width = element.offsetWidth;
      const fits = area.width >= width && top + element.offsetHeight + 8 <= area.bottom;
      setSidebarPosition(fits ? { x: area.left + (area.width - width) / 2, y: top } : undefined);
    };
    update();
    const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(update);
    observer?.observe(sidebar);
    observer?.observe(navigation);
    observer?.observe(element);
    window.addEventListener("resize", update);
    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [useSidebarPosition]);

  useEffect(() => {
    if (!floating || !avatar) return;
    const clamp = () => {
      const element = panel.current;
      if (element) setPosition((previous) => previous && fitPosition(previous, element));
    };
    clamp();
    window.addEventListener("resize", clamp);
    return () => window.removeEventListener("resize", clamp);
  }, [floating, minimized, avatar]);

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !panel.current || drag.current) return;
    const rect = panel.current.getBoundingClientRect();
    drag.current = { id: event.pointerId, offset: { x: event.clientX - rect.left, y: event.clientY - rect.top } };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const active = drag.current;
    if (active?.id !== event.pointerId || !panel.current) return;
    active.position = fitPosition({ x: event.clientX - active.offset.x, y: event.clientY - active.offset.y }, panel.current);
    setPosition(active.position);
  }

  function endDrag() {
    const finalPosition = drag.current?.position;
    drag.current = null;
    if (!finalPosition) return;
    try {
      sessionStorage.setItem(positionKey, JSON.stringify(finalPosition));
    } catch {
      // The window can still move when browser storage is disabled.
    }
  }

  if (!avatar) return null;
  const floatingPosition = position ?? (useSidebarPosition ? sidebarPosition : undefined);
  const windowContent = (
    <aside ref={panel} id={id} aria-label={t("avatar.conversationPreview")} data-testid="conversation-avatar"
      data-model={avatar.profile.modelName} data-avatar-state={state} data-layout={layout}
      className={`overflow-hidden rounded-2xl border border-cyan-200/20 bg-[#0b1722] font-sans text-slate-100 ${floating
        ? "fixed right-4 bottom-[min(18dvh,11rem)] z-40 w-[min(15rem,calc(100vw-2rem))] shadow-[0_12px_42px_#0009] max-sm:w-[min(12rem,calc(100vw-2rem))]"
        : "sticky top-4 min-w-0"}`}
      style={floating && floatingPosition ? { left: floatingPosition.x, top: floatingPosition.y, right: "auto", bottom: "auto" } : undefined}>
      <ConversationAvatarHeader modelName={avatar.profile.modelName} floating={floating} minimized={minimized}
        startDrag={startDrag} moveDrag={moveDrag} endDrag={endDrag}
        toggleMinimized={() => setMinimized((previous) => !previous)} onLayoutChange={onLayoutChange} onClose={onClose} />
      {!minimized && <ConversationScene avatar={avatar} state={state} getSpeechJaw={getSpeechJaw} />}
    </aside>
  );
  // Transformed cockpit and Orb ancestors would otherwise anchor fixed positioning to the page.
  return floating ? createPortal(windowContent, document.body) : windowContent;
}
