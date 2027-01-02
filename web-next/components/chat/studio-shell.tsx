"use client";
import Link from "next/link";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode, type RefObject } from "react";
import { ArrowLeft, Headphones, History, House, MessageCircle, Mic, Moon, Paperclip, Plus, ScanFace, Send, Settings, Square, X } from "lucide-react";
import { useConversationAvatarVisibility } from "@/components/avatar/use-conversation-avatar-visibility";
import { chatAvatarState, type AvatarState } from "@/components/avatar/avatar-state";
import { useLanguage } from "@/lib/i18n";
import { isLanguageCode } from "@/lib/i18n/preferences";
import { useTheme } from "@/lib/theme";
import { UiStylePicker } from "@/components/ui/ui-style-picker";
import { Select, SelectContent, SelectItem, SelectTrigger } from "@/components/ui/select";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { useSession } from "@/lib/session";
import { apiFetch } from "@/lib/api-client";
import { cancelSimpleChatStream } from "@/hooks/use-api";
import { readChatSessions } from "@/lib/chat-sessions";
import { materialBlocked, type MaterialCapabilities } from "@/lib/chat-materials";
import { supportsLocalOmniVoice } from "@/lib/chat-audio";
import { useCockpitInteractiveState } from "@/components/cockpit/hooks/use-cockpit-interactive-state";
import { resolveEffectiveChatModelSelection } from "@/components/cockpit/cockpit-chat-send";
import { useCockpitLayout } from "@/components/cockpit/hooks/use-cockpit-layout";
import { useConversationController } from "./use-conversation-controller";
import { useConversationData } from "./use-conversation-data";
import { useSessionDraft } from "./use-session-draft";
import { StudioDrafts, materialSelection } from "./studio-drafts";
import { useChatMaterials } from "./use-chat-materials";
import { useNativeTextChat, type NativeTextChat } from "./use-native-text-chat";
import { NativeTextPicker } from "./native-text-picker";
import { resolveStudioModelSelection, StudioModelPicker } from "./studio-model-picker";
import { StudioOperationSimulator, type StudioOperationSimulatorHandle } from "./studio-operation-simulator";
import { parseStudioChatOperation } from "@/lib/studio-operation-simulator";
import { StudioMaterials } from "./studio-materials";
import { StudioThread } from "./studio-thread";
import "./studio.css";
const StudioVoice = dynamic(() => import("./studio-voice").then(module => module.StudioVoice), { ssr: false });
const ConversationAvatar = dynamic(
  () => import("@/components/avatar/conversation-avatar").then(module => module.ConversationAvatar),
  { ssr: false },
);
function capabilityStatus(enabled: boolean | undefined) {
  if (enabled === undefined) return "chat2.unknown";
  return enabled ? "chat2.ready" : "chat2.unsupported";
}
/** Resolve the controls available in the current chat mode and voice runtime. */
function studioCapabilities(
  materials: MaterialCapabilities | null,
  direct: boolean,
  language: string,
  activeServer: Parameters<typeof supportsLocalOmniVoice>[0],
  native = false,
) {
  if (native) return {
    voiceAvailable: false, multimodalEnabled: false, conversationVoiceAvailable: false,
    documentStatus: "chat2.unsupported", imageStatus: "chat2.unsupported", voiceStatus: "chat2.unsupported",
  };
  const voiceAvailable = materials?.voice === true;
  const multimodalEnabled = language === "pl" && supportsLocalOmniVoice(activeServer);
  return {
    voiceAvailable,
    multimodalEnabled,
    conversationVoiceAvailable: voiceAvailable || multimodalEnabled,
    documentStatus: direct ? capabilityStatus(materials?.document) : "chat2.unsupported",
    imageStatus: direct ? capabilityStatus(materials?.image) : "chat2.unsupported",
    voiceStatus: capabilityStatus(multimodalEnabled ? true : materials?.voice),
  };
}

function unsupportedNativeFeatures(native: boolean, direct: boolean, selectedCount: number, voice: string | null) {
  return native && (!direct || selectedCount > 0 || voice != null);
}

const compactQuery = "(width <= 800px), (height < 600px)";
function subscribeCompact(onChange: () => void) {
  const query = window.matchMedia(compactQuery);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}
function desktopSnapshot() { return !window.matchMedia(compactQuery).matches; }
function serverDesktopSnapshot() { return false; }
/** Preserve cancellation order and start the first operation synchronously. */
export function cancelStudioTasksInOrder(taskIds: readonly string[], cancelTask: (id: string) => Promise<void>): Promise<void> {
  const cancelNext = (index: number): Promise<void> => {
    if (index >= taskIds.length) return Promise.resolve();
    return cancelTask(taskIds[index]).then(() => cancelNext(index + 1));
  };
  return cancelNext(0);
}

export type StudioShellProps = Readonly<{
  showLegacyLink?: boolean;
  lightNormal?: boolean;
  nativeTextEnabled?: boolean;
  operationSimulatorEnabled?: boolean;
  operationChatProposalsEnabled?: boolean;
  pilotEnabled?: boolean;
  pilotActive?: boolean;
  pilotContent?: ReactNode;
}>;

export function StudioShell({
  showLegacyLink = true, lightNormal = false, nativeTextEnabled = true,
  operationSimulatorEnabled = false, operationChatProposalsEnabled = false,
  pilotEnabled = false, pilotActive = false, pilotContent,
}: StudioShellProps) {
  const { sessionId } = useSession();
  const native = useNativeTextChat(nativeTextEnabled);
  // The drafts sheet restores focus after the keyed conversation has remounted.
  const textarea = useRef<HTMLTextAreaElement>(null);
  return <StudioConversation key={sessionId} textarea={textarea} showLegacyLink={showLegacyLink} lightNormal={lightNormal}
    nativeTextEnabled={nativeTextEnabled} operationSimulatorEnabled={operationSimulatorEnabled}
    operationChatProposalsEnabled={operationSimulatorEnabled && operationChatProposalsEnabled} native={native}
    pilotEnabled={pilotEnabled} pilotActive={pilotActive} pilotContent={pilotContent} />;
}
function useStudioPanels(shellRef: RefObject<HTMLDivElement | null>, desktop: boolean) {
  const [materialsOverride, setMaterialsOverride] = useState<boolean | null>(null);
  const materialsOpen = materialsOverride ?? desktop;
  const materialsLayer = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (desktop || !materialsOpen) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    materialsLayer.current?.querySelector<HTMLButtonElement>("button")?.focus();
    return () => { if (opener?.isConnected) opener.focus(); };
  }, [desktop, materialsOpen]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [optionsOpen, setOptionsOpen] = useState(false);
  useEffect(() => {
    const viewport = window.visualViewport;
    const shell = shellRef.current;
    if (desktop || !viewport || !shell) return;
    const updateViewport = () => {
      shell.style.setProperty("--studio-viewport-height", `${viewport.height}px`);
      shell.style.setProperty("--studio-viewport-top", `${viewport.offsetTop}px`);
    };
    updateViewport();
    viewport.addEventListener("resize", updateViewport);
    viewport.addEventListener("scroll", updateViewport);
    return () => {
      viewport.removeEventListener("resize", updateViewport);
      viewport.removeEventListener("scroll", updateViewport);
      shell.style.removeProperty("--studio-viewport-height");
      shell.style.removeProperty("--studio-viewport-top");
    };
  }, [desktop, shellRef]);
  useEffect(() => {
    if (!optionsOpen) return;
    const query = window.matchMedia(compactQuery);
    const closeOnDesktop = (event: MediaQueryListEvent) => {
      if (!event.matches) setOptionsOpen(false);
    };
    query.addEventListener("change", closeOnDesktop);
    return () => query.removeEventListener("change", closeOnDesktop);
  }, [optionsOpen]);
  return { materialsOpen, setMaterialsOverride, materialsLayer, historyOpen, setHistoryOpen, optionsOpen, setOptionsOpen };
}

function StudioAreaLinks({ pilotEnabled, pilotActive, onOpenPilot }: Readonly<{
  pilotEnabled: boolean;
  pilotActive: boolean;
  onOpenPilot: () => void;
}>) {
  const { t } = useLanguage();
  return <>
      <h1 className={pilotEnabled ? "sr-only" : "studio-mobile-title"}>{t("chat2.title")}</h1>
      {pilotEnabled && <div className="studio-area-links">
        <Link href="/chat2" prefetch={false} scroll={false} aria-current={pilotActive ? undefined : "page"} className="studio-area-link">
          <MessageCircle size={16} aria-hidden="true" />
          {t("chat2.sections.chat")}
        </Link>
        <Link href="/chat2/pilot" prefetch={false} scroll={false} aria-current={pilotActive ? "page" : undefined} className="studio-area-link" onNavigate={onOpenPilot}>
          <House size={16} aria-hidden="true" />
          {t("chat2.sections.pilot")}
        </Link>
      </div>}
  </>;
}

function StudioHistory({ desktop, open, pilotActive, active, sessionId, trigger, onOpenChange, onSelect }: Readonly<{
  desktop: boolean;
  open: boolean;
  pilotActive: boolean;
  active: boolean;
  sessionId: string;
  trigger: RefObject<HTMLButtonElement | null>;
  onOpenChange: (open: boolean) => void;
  onSelect: (id: string) => void;
}>) {
  const { t } = useLanguage();
  const sessions = open ? readChatSessions() : [];
  const historyList = sessions.map(item => <button type="button" key={item.id} className="studio-session" disabled={active} aria-current={item.id === sessionId ? "true" : undefined} onClick={() => onSelect(item.id)}>{item.title || t("chat2.newChat")}<small>{item.updatedAt.slice(0, 10)}</small></button>);
  if (!desktop) {
    return <Sheet open={!pilotActive && open} onOpenChange={onOpenChange}>
      <SheetContent id="studio-history" side="bottom" className="studio-mobile-sheet" aria-describedby={undefined} returnFocusRef={trigger}>
        <SheetTitle className="studio-mobile-sheet-title">{t("chat2.history")}</SheetTitle>
        <div className="studio-mobile-sheet-body">{historyList}</div>
      </SheetContent>
    </Sheet>;
  }
  if (!open) return null;
  return <aside className="studio-history" id="studio-history" aria-label={t("chat2.history")}>
    <header>
      <h2>{t("chat2.history")}</h2>
      <button type="button" className="studio-icon" aria-label={t("chat2.close")} onClick={() => {
        onOpenChange(false);
        trigger.current?.focus();
      }}><X size={16} /></button>
    </header>
    {historyList}
  </aside>;
}

function StudioMaterialsLayer({ desktop, layer, onClose, children }: Readonly<{
  desktop: boolean;
  layer: RefObject<HTMLDivElement | null>;
  onClose: () => void;
  children: ReactNode;
}>) {
  const { t } = useLanguage();
  return <div ref={layer} className="studio-materials-layer" role={desktop ? undefined : "dialog"}
    aria-modal={desktop ? undefined : true} aria-label={desktop ? undefined : t("chat2.materials")}
    onClick={event => {
      if (!desktop && event.target === event.currentTarget) onClose();
    }}
    onKeyDown={event => {
      if (desktop || event.key !== "Tab") return;
      const controls = [...event.currentTarget.querySelectorAll<HTMLElement>('button:not([disabled]),input:not([disabled]),select:not([disabled]),a[href],[tabindex="0"]')]
        .filter(node => !node.hidden && node.getClientRects().length > 0);
      const first = controls[0];
      const last = controls.at(-1);
      if (!first || !last) {
        event.preventDefault();
        return;
      }
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }}>
    {children}
  </div>;
}

function StudioSendAction({ active, disabled, stop }: Readonly<{
  active: boolean;
  disabled: boolean;
  stop: () => Promise<void>;
}>) {
  const { t } = useLanguage();
  if (active) {
    return <button type="button" className="studio-button studio-stop" aria-label={t("chat2.stop")} onClick={() => { void stop(); }}>
      <Square size={16} /><span>{t("chat2.stop")}</span>
    </button>;
  }
  return <button type="submit" className="studio-button studio-send" aria-label={t("chat2.send")} disabled={disabled}>
    <Send size={18} /><span>{t("chat2.send")}</span>
  </button>;
}

function StudioComposeFooter({ active, connectionLost }: Readonly<{ active: boolean; connectionLost?: boolean }>) {
  const { t } = useLanguage();
  const activityLabel = active ? "chat2.generating" : "chat2.ready";
  return <div className="studio-compose-footer">
    <span>{t("chat2.sendHint")}</span>
    <output aria-live="polite">{t(connectionLost ? "cockpit.chatLabels.connectionLost" : activityLabel)}</output>
  </div>;
}

function useStudioConversationAvatar({ desktop, pilotActive, voiceActive, offline, messages, active }: Readonly<{
  desktop: boolean;
  pilotActive: boolean;
  voiceActive: boolean;
  offline: boolean;
  messages: Parameters<typeof chatAvatarState>[0];
  active: boolean;
}>) {
  const visibility = useConversationAvatarVisibility(desktop);
  const [avatarLayout, setAvatarLayout] = useState<"dock" | "float">("float");
  const [voiceAvatarState, setVoiceAvatarState] = useState<AvatarState>("IDLE");
  const speechJaw = useRef<(() => number) | undefined>(undefined);
  const getSpeechJaw = useCallback(() => speechJaw.current?.(), []);
  const setAvatarActivity = useCallback((next: AvatarState, jaw?: () => number) => {
    speechJaw.current = jaw;
    setVoiceAvatarState(next);
  }, []);
  const avatarEnabled = process.env.NEXT_PUBLIC_CHAT2_AVATAR_ENABLED !== "false";
  const avatarOpen = avatarEnabled && !pilotActive && visibility.open;
  const running = avatarOpen && visibility.active;
  const avatarFloating = !desktop || avatarLayout === "float";
  const currentVoiceAvatarState = voiceActive ? voiceAvatarState : "IDLE";
  let textAvatarState: AvatarState = "IDLE";
  if (running) textAvatarState = offline ? "OFFLINE" : chatAvatarState(messages, active);
  const avatarState = currentVoiceAvatarState === "IDLE" || (currentVoiceAvatarState === "ERROR" && active)
    ? textAvatarState : currentVoiceAvatarState;
  return {
    enabled: avatarEnabled,
    open: avatarOpen,
    floating: avatarFloating,
    docked: avatarOpen && !avatarFloating,
    state: avatarState,
    getSpeechJaw,
    visibility,
    setOpen: visibility.setOpen,
    setLayout: setAvatarLayout,
    onActivity: running ? setAvatarActivity : undefined,
  };
}

function StudioAvatarToggle({ enabled, open, compact, onToggle }: Readonly<{
  enabled: boolean; open: boolean; compact: boolean; onToggle: () => void;
}>) {
  const { t } = useLanguage();
  if (!enabled) return null;
  const label = t(open ? "avatar.conversationHide" : "avatar.conversationExpand");
  return <button type="button" className={compact ? "studio-icon" : "studio-button"} aria-expanded={open}
    title={label}
    aria-label={label}
    aria-controls={open ? "studio-conversation-avatar" : undefined}
    onClick={onToggle}>
    <ScanFace size={compact ? 21 : 16} aria-hidden="true" />{!compact && t("chat2.avatar")}
  </button>;
}

function StudioAvatarWindow({ avatar, desktop }: Readonly<{
  avatar: ReturnType<typeof useStudioConversationAvatar>; desktop: boolean;
}>) {
  if (!avatar.open) return null;
  return <div className={avatar.floating ? "contents" : "studio-conversation-avatar"}>
    <ConversationAvatar visibility={avatar.visibility} id="studio-conversation-avatar" layout={avatar.floating ? "float" : "dock"}
      state={avatar.state} getSpeechJaw={avatar.getSpeechJaw}
      onLayoutChange={desktop ? avatar.setLayout : undefined} />
  </div>;
}

function studioWorkspaceClass(materialsOpen: boolean, avatarDocked: boolean) {
  return "studio-workspace" + (materialsOpen ? " studio-with-materials" : "") + (avatarDocked ? " studio-with-avatar" : "");
}

function studioVoiceMode(pilotActive: boolean, voice: "dictation" | "conversation" | null, voiceAvailable: boolean) {
  if (pilotActive || (voice === "dictation" && !voiceAvailable)) return null;
  return voice;
}

function StudioReadiness({ nativeBlocked, nativeSelected, switchModeDisabled, offline, onSwitchMode, onRetry }: Readonly<{
  nativeBlocked: boolean;
  nativeSelected: boolean;
  switchModeDisabled: boolean;
  offline: boolean;
  onSwitchMode: () => void;
  onRetry: () => void;
}>) {
  const { t } = useLanguage();
  return <>
    {nativeBlocked && <p className="studio-error" role="alert">{t("chat2.nativeText.unsupported")}</p>}
    {nativeSelected && <button type="button" className="studio-button" disabled={switchModeDisabled} onClick={onSwitchMode}>{t("chat2.nativeText.direct")}</button>}
    {offline && <div className="studio-error" role="alert">{t("chat2.offline")}<button type="button" className="studio-button" onClick={onRetry}>{t("chat2.retry")}</button></div>}
  </>;
}

/** Render the conversation and keep its draft, materials and controls scoped to the session. */
function StudioConversation({
  showLegacyLink, lightNormal, nativeTextEnabled, operationSimulatorEnabled, operationChatProposalsEnabled, native,
  pilotEnabled, pilotActive, pilotContent, textarea,
}: Readonly<{
  textarea: RefObject<HTMLTextAreaElement | null>;
  showLegacyLink: boolean;
  lightNormal: boolean;
  nativeTextEnabled: boolean;
  operationSimulatorEnabled: boolean;
  operationChatProposalsEnabled: boolean;
  native: NativeTextChat;
  pilotEnabled: boolean;
  pilotActive: boolean;
  pilotContent?: ReactNode;
}>) {
  const { t, language, setLanguage } = useLanguage();
  const { theme, setTheme } = useTheme();
  const { sessionId, setSessionId } = useSession();
  const source = useConversationData();
  const interaction = useCockpitInteractiveState("direct", source.data.activeServerInfo);
  const layout = useCockpitLayout();
  const shellRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null!);
  const operationPanel = useRef<StudioOperationSimulatorHandle>(null);
  const materialButton = useRef<HTMLButtonElement>(null);
  const composerMaterialButton = useRef<HTMLButtonElement>(null);
  const historyButton = useRef<HTMLButtonElement>(null);
  const [draft, setDraft] = useSessionDraft(sessionId);
  const [selectedJson, setSelectedJson] = useSessionDraft(sessionId ? "materials:" + sessionId : "");
  const selected = useMemo(() => materialSelection(selectedJson), [selectedJson]);
  const desktop = useSyncExternalStore(subscribeCompact, desktopSnapshot, serverDesktopSnapshot);
  const {
    materialsOpen, setMaterialsOverride, materialsLayer, historyOpen, setHistoryOpen, optionsOpen, setOptionsOpen,
  } = useStudioPanels(shellRef, desktop);
  const [stopRevision, setStopRevision] = useState(0);
  const [useNotes, setUseNotes] = useState(false);
  const [voice, setVoice] = useState<"dictation" | "conversation" | null>(null);
  if (pilotActive && voice !== null) setVoice(null);
  const [voiceBusy, setVoiceBusy] = useState(false);
  const [multimodalBusy, setMultimodalBusy] = useState(false);
  const conversation = useConversationController({
    data: source.data, interactive: interaction, layout, chatScrollRef: scrollRef,
    materialIds: selected, manualChatNotes: true, lightNormal, nativeSelection: native.state.selection,
  });
  const { state, setters } = interaction;
  const activeServer = source.data.activeServerInfo;
  const visibleModel = resolveStudioModelSelection(source.data.unifiedModelCatalog, state.selectedLlmServer,
    state.selectedLlmModel, activeServer?.active_server, activeServer?.active_model);
  const ordinaryModel = visibleModel === state.selectedLlmModel ? resolveEffectiveChatModelSelection(
    visibleModel, activeServer?.active_model, state.selectedLlmServer, activeServer?.active_server ?? "",
  ) : "";
  const selectedModel = native.state.selection?.adapter_id ?? ordinaryModel;
  const materials = useChatMaterials(sessionId, selectedModel, state.selectedLlmServer,
    activeServer?.active_server ?? "", activeServer?.config_hash ?? "", materialsOpen || selected.length > 0);
  const direct = state.chatMode === "direct";
  const {
    voiceAvailable, multimodalEnabled, conversationVoiceAvailable,
    documentStatus, imageStatus, voiceStatus,
  } = studioCapabilities(materials.capabilities, direct, language, activeServer, !!native.state.selection);
  const notesAvailable = !native.state.selection && materials.capabilities?.notes === true;
  const notesSelected = notesAvailable && state.chatMode === "normal" && useNotes;
  const attached = materials.items.filter(item => selected.includes(item.id));
  const missing = selected.length > attached.length;
  const nativeBlocked = unsupportedNativeFeatures(!!native.state.selection, direct, selected.length, voice);
  const blocked = !native.ready || native.busy || nativeBlocked || missing || materialBlocked(attached, materials.capabilities, direct);
  const chatActive = state.sending || conversation.historyMessages.some(message => message.pending || ["PENDING", "PROCESSING"].includes(message.status ?? ""));
  const active = chatActive || multimodalBusy;
  const avatar = useStudioConversationAvatar({
    desktop, pilotActive, voiceActive: voice !== null, offline: !!source.error, messages: conversation.historyMessages, active,
  });
  const voiceMode = studioVoiceMode(pilotActive, voice, voiceAvailable);
  const sendLock = useRef(false);
  const pendingStop = useRef(false);
  const stoppedTasks = useRef(new Set<string>());
  const activeTaskIds = conversation.historyMessages.filter(message => message.role === "assistant" && (message.pending || ["PENDING", "PROCESSING"].includes(message.status ?? "")))
    .map(message => message.requestId).filter((id): id is string => !!id && !id.startsWith("opt-"));
  const taskKey = JSON.stringify(activeTaskIds.filter(id => conversation.normalRequestIds.includes(id)));
  const cancelKnownTasks = useCallback(() => cancelStudioTasksInOrder(JSON.parse(taskKey) as string[], async id => {
    if (stoppedTasks.current.has(id)) return;
    stoppedTasks.current.add(id);
    try {
      await apiFetch("/api/v1/chat/tasks/" + encodeURIComponent(id) + "/cancel", { method: "POST", body: JSON.stringify({ session_id: sessionId }) });
    } catch {
      stoppedTasks.current.delete(id);
      setters.setMessage(t("chat2.error"));
    }
  }), [sessionId, taskKey, setters, t]);
  const stop = useCallback(async () => {
    if (!pendingStop.current) setStopRevision(value => value + 1);
    pendingStop.current = true; cancelSimpleChatStream();
    setters.setSending(false);
    await cancelKnownTasks();
  }, [setters, cancelKnownTasks]);
  useEffect(() => { if (pendingStop.current && activeTaskIds.length) void cancelKnownTasks(); }, [taskKey, cancelKnownTasks, activeTaskIds.length]);
  useEffect(() => { if (!active) sendLock.current = false; }, [active]);
  const send = useCallback(async (text: string, spoken?: { polishVoice: boolean }) => {
    if (sendLock.current || active || blocked || materials.uploading || !selectedModel || !text.trim()) return false;
    sendLock.current = true; pendingStop.current = false; stoppedTasks.current.clear();
    try {
      const accepted = await conversation.chatUi.handleSend(text, notesSelected, spoken?.polishVoice ?? false);
      if (accepted) {
        setUseNotes(false);
        if (!spoken) {
          setDraft(current => current === text ? "" : current);
          textarea.current?.focus();
        }
        setSelectedJson(current => current === selectedJson ? "[]" : current);
      } else sendLock.current = false;
      return accepted;
    } catch { sendLock.current = false; setters.setMessage(t("chat2.error")); return false; }
  }, [active, blocked, materials.uploading, selectedModel, notesSelected, conversation.chatUi, setDraft, setSelectedJson, selectedJson, setters, t, textarea]);
  async function sendDraft() {
    const panel = operationPanel.current;
    const proposal = operationChatProposalsEnabled && panel && selected.length === 0
      ? parseStudioChatOperation(draft)
      : null;
    if (!panel || !proposal) return send(draft);
    if (sendLock.current || active || blocked || materials.uploading) return false;
    sendLock.current = true;
    try {
      const prepared = await panel.prepare(proposal);
      if (prepared) setDraft(current => current === draft ? "" : current);
      return prepared;
    } finally {
      sendLock.current = false;
      textarea.current?.focus();
    }
  }
  const toggleMaterial = (id: string) => setSelectedJson(JSON.stringify(selected.includes(id) ? selected.filter(item => item !== id) : [...selected, id]));
  const upload = async (files: File[]) => {
    if (native.state.selection) return;
    const created = await materials.upload(files);
    if (created.length) setSelectedJson(previous => JSON.stringify([...new Set([...materialSelection(previous), ...created.map(item => item.id)])].slice(0, 4)));
  };
  const chooseSession = (id: string) => { if (!active) { setSessionId(id); setHistoryOpen(false); setVoice(null); textarea.current?.focus(); } };
  useEffect(() => {
    const shell = shellRef.current;
    if (!shell) return;
    const closeContext = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (historyOpen) {
        setHistoryOpen(false);
        historyButton.current?.focus();
      } else if (materialsOpen) {
        setMaterialsOverride(false);
        (desktop ? materialButton : composerMaterialButton).current?.focus();
      }
    };
    shell.addEventListener("keydown", closeContext);
    return () => shell.removeEventListener("keydown", closeContext);
  }, [desktop, historyOpen, materialsOpen, setHistoryOpen, setMaterialsOverride]);
  const closeMaterials = () => {
    setMaterialsOverride(false);
    (desktop ? materialButton : composerMaterialButton).current?.focus();
  };
  const toggleTheme = () => setTheme(theme === "venom-light" ? "venom-dark" : "venom-light");
  const languageLabel = t("chat2.language");
  const languagePicker = (
    <Select value={language} onValueChange={value => {
      if (isLanguageCode(value)) setLanguage(value);
    }}>
      <SelectTrigger
        className="ui-preference-picker"
        aria-label={languageLabel}
        aria-description={language.toUpperCase()}
        data-testid="studio-language-picker"
      >
        <strong>{language.toUpperCase()}</strong>
      </SelectTrigger>
      <SelectContent className="ui-preference-menu" aria-label={languageLabel} align="start" collisionPadding={8}>
        {(["pl", "en", "de"] as const).map(code => (
          <SelectItem key={code} value={code}>{code.toUpperCase()}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
  const modelControls = <StudioModelPicker compact={!desktop} catalog={source.data.unifiedModelCatalog} interaction={interaction} session={sessionId} selectedModel={native.state.selection?.adapter_id ?? interaction.state.selectedLlmModel} activeModel={native.state.selection?.adapter_id ?? activeServer?.active_model} activeServer={activeServer?.active_server} onApply={conversation.handleActivateModel} busy={active || voice != null || native.busy || !!native.state.selection} />;
  const nativeControls = nativeTextEnabled && <NativeTextPicker native={native} busy={active || voice != null || materials.uploading} />;
  const useNotesControl = notesAvailable && state.chatMode === "normal" && <label className="studio-note-option">
    <input type="checkbox" checked={useNotes} disabled={active} onChange={event => setUseNotes(event.target.checked)} />
    {t("chat2.useNotes")}
  </label>;
  const capabilities = <p className="studio-muted" aria-label={t("chat2.capabilities")}>
    {t("chat2.text")} · {t("chat2.documents")}: {t(documentStatus)} · {t("chat2.images")}: {t(imageStatus)} · {t("chat2.voice")}: {t(voiceStatus)}
  </p>;
  const avatarControl = <StudioAvatarToggle enabled={avatar.enabled} open={avatar.open} compact={!desktop}
    onToggle={() => {
      avatar.setOpen(!avatar.open);
      setOptionsOpen(false);
    }} />;

  return <div ref={shellRef} className="chat2" data-testid="chat2-shell">
    <nav className="studio-rail" aria-label={t("chat2.title")}><span className="studio-brand" aria-hidden="true">V</span>
      <StudioAreaLinks pilotEnabled={pilotEnabled} pilotActive={pilotActive} onOpenPilot={() => {
        setHistoryOpen(false);
        setOptionsOpen(false);
        if (!desktop) setMaterialsOverride(false);
      }} />
      {!pilotActive && <>
        {!desktop && avatarControl}
        <button ref={historyButton} type="button" className="studio-icon" aria-label={t("chat2.history")} aria-expanded={historyOpen} aria-controls="studio-history" onClick={() => {
          if (!desktop) { setMaterialsOverride(false); }
          setHistoryOpen(!historyOpen);
        }}><History size={21} /></button>
        <button type="button" className="studio-icon" aria-label={t("chat2.newChat")} disabled={active || !sessionId} onClick={() => { conversation.sessionActions.handleSessionReset(); setters.setMessage(null); setVoice(null); }}><Plus size={21} /></button>
      </>}
      {showLegacyLink && <Link className="studio-icon studio-back" href="/chat" prefetch={false} aria-label={t("chat2.back")}><ArrowLeft size={21} /></Link>}
      <button type="button" className={"studio-icon studio-theme" + (showLegacyLink ? "" : " studio-back")} aria-label={t("chat2.theme")} onClick={toggleTheme}><Moon size={20} /></button>
      {desktop && pilotActive && <UiStylePicker />}
    </nav>
    <div className="studio-areas">
      <div className="studio-chat-stage" inert={pilotActive}>
    <StudioHistory desktop={desktop} open={historyOpen} pilotActive={pilotActive} active={active}
      sessionId={sessionId} trigger={historyButton} onOpenChange={setHistoryOpen} onSelect={chooseSession} />
    <main className="studio-main"><header className="studio-top"><div><p className="studio-eyebrow">STUDIO</p><h1>{t("chat2.title")}</h1><p>{t("chat2.subtitle")}</p></div>
      <div className="studio-top-actions">{languagePicker}
        {desktop && !pilotActive && <UiStylePicker showLabel />}
        {desktop && avatarControl}
        <button ref={materialButton} type="button" className="studio-button" aria-expanded={materialsOpen} aria-controls="studio-materials" onClick={() => { setHistoryOpen(false); setMaterialsOverride(!materialsOpen); }}><Paperclip size={16} />{t("chat2.materials")}</button></div>
    </header>
    {desktop && <>{modelControls}{nativeControls}</>}
    <StudioReadiness nativeBlocked={nativeBlocked} nativeSelected={!!native.state.selection}
      switchModeDisabled={active || native.busy} offline={!!source.error}
      onSwitchMode={() => setters.setChatMode("direct")} onRetry={() => { void source.refresh(); }} />
    <div className={studioWorkspaceClass(materialsOpen, avatar.docked)}><div className="studio-conversation">
      <StudioThread key={sessionId} messages={conversation.historyMessages} details={interaction.optimistic.simpleRequestDetails} scrollRef={scrollRef} onScroll={conversation.chatUi.handleChatScroll} loading={source.loading || !sessionId} onError={setters.setMessage} noteSession={notesAvailable ? sessionId : undefined} />
      {voiceMode && <StudioVoice
        key={sessionId + voiceMode} session={sessionId} mode={voiceMode}
        onBusyChange={setVoiceBusy}
        recordingAvailable={voiceMode === "dictation" ? voiceAvailable : conversationVoiceAvailable}
        stopRevision={stopRevision} busy={chatActive} messages={conversation.historyMessages}
        activeModel={activeServer?.active_model} activeServer={activeServer?.active_server} onModelApplied={model => {
          setters.setSelectedLlmServer("ollama");
          setters.setSelectedLlmModel(model);
          void source.refresh();
        }}
        multimodalEnabled={multimodalEnabled}
        onAvatarActivity={avatar.onActivity}
        onMultimodalBusy={setMultimodalBusy} onMultimodalCommit={() => { void conversation.sessionHistoryState.refreshSessionHistory(); }}
        onDraft={text => setDraft(previous => previous ? previous + " " + text : text)}
        onTurn={(text, polishVoice) => send(text, { polishVoice })} onStop={stop}
        onClose={() => { setVoice(null); textarea.current?.focus(); }} />}
      {operationSimulatorEnabled && <StudioOperationSimulator ref={operationPanel} />}
      <form className="studio-compose-wrap" onSubmit={event => { event.preventDefault(); void sendDraft(); }}>
        {!!selected.length && <div className="studio-attachments" aria-label={t("chat2.selectedMaterials")}>{selected.map(id => <button type="button" key={id} className="studio-chip" aria-label={t("chat2.detach") + ": " + (materials.items.find(item => item.id === id)?.name || id)} onClick={() => toggleMaterial(id)}><Paperclip size={13} />{materials.items.find(item => item.id === id)?.name || t("chat2.stale")}<X size={12} /></button>)}</div>}
        <div className="studio-compose"><textarea ref={textarea} aria-label={t("chat2.placeholder")} placeholder={t("chat2.placeholder")} value={draft} maxLength={50000} rows={3} disabled={!sessionId}
          onChange={event => setDraft(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void sendDraft(); } }} />
          <div className="studio-compose-actions"><div>
            <button ref={composerMaterialButton} type="button" className="studio-icon" aria-label={t("chat2.chooseFiles")} aria-expanded={materialsOpen} aria-controls="studio-materials" disabled={!!native.state.selection} onClick={() => { setHistoryOpen(false); setMaterialsOverride(true); }}><Paperclip size={19} /></button>
            <StudioDrafts sessionId={sessionId} desktop={desktop} disabled={!sessionId || active || materials.uploading || voiceBusy}
              editor={textarea} onSelect={chooseSession} />
            <button type="button" className="studio-button studio-quiet studio-tool" aria-label={t("chat2.dictate")}
              title={t("chat2.dictate")} aria-pressed={voiceMode === "dictation"} disabled={active || !voiceAvailable}
              onClick={() => setVoice(voiceMode === "dictation" ? null : "dictation")}>
              <Mic size={18} aria-hidden /><span>{t("chat2.dictateShort")}</span>
            </button>
            <button type="button" className="studio-button studio-tool studio-voice-trigger" aria-label={t("chat2.voice")}
              title={t("chat2.voice")} aria-pressed={voiceMode === "conversation"} disabled={active || !conversationVoiceAvailable}
              onClick={() => setVoice(voiceMode === "conversation" ? null : "conversation")}>
              <Headphones size={18} aria-hidden /><span>{t("chat2.voiceShort")}</span>
            </button>
            {!desktop && <Sheet open={!pilotActive && optionsOpen} onOpenChange={setOptionsOpen}>
              <SheetTrigger asChild>
                <button type="button" className="studio-icon studio-options-trigger" aria-label={t("chat2.mobile.options")}><Settings size={18} /></button>
              </SheetTrigger>
              <SheetContent side="bottom" className="studio-mobile-sheet" aria-describedby={undefined}>
                <SheetTitle className="studio-mobile-sheet-title">{t("chat2.mobile.options")}</SheetTitle>
                <div className="studio-mobile-sheet-body">
                  <UiStylePicker showLabel />
                  {modelControls}
                  {useNotesControl}
                  <details className="studio-mobile-advanced">
                    <summary>{t("chat2.mobile.advanced")}</summary>
                    {nativeControls}
                    <div className="studio-top-actions">
                      {languagePicker}
                      <button type="button" className="studio-icon" aria-label={t("chat2.theme")} onClick={toggleTheme}><Moon size={20} /></button>
                    </div>
                    {capabilities}
                  </details>
                </div>
              </SheetContent>
            </Sheet>}
          </div>
            <StudioSendAction active={active} stop={stop}
              disabled={!sessionId || source.loading || !selectedModel || !draft.trim() || blocked || materials.uploading} />
          </div>
        </div>
        {blocked && !!selected.length && <p className="studio-error" role="alert">{t(missing ? "chat2.stale" : "chat2.incompatible")}</p>}
        {state.message && <p className="studio-error" role="alert">{state.message}</p>}
        {desktop && <>{useNotesControl}{capabilities}</>}
        <StudioComposeFooter active={active} connectionLost={active && conversation.historyMessages.some(message => message.pending && message.connectionLost)} />
      </form>
    </div>
    <StudioAvatarWindow avatar={avatar} desktop={desktop} />
    {materialsOpen && <StudioMaterialsLayer desktop={desktop} layer={materialsLayer} onClose={closeMaterials}>
      <StudioMaterials key={sessionId} disabled={!!native.state.selection} materialState={materials} selected={selected}
        onToggle={toggleMaterial} onUpload={upload} onClose={closeMaterials} />
    </StudioMaterialsLayer>}
    </div></main>
      </div>
      {pilotActive && <main className="studio-pilot-stage" data-testid="studio-pilot">
        <div className="studio-pilot-content" data-module-presentation="embedded">{pilotContent}</div>
      </main>}
    </div>
  </div>;
}
