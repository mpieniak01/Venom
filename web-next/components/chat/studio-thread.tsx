"use client";
import { memo, useState } from "react";
import { Bookmark, Copy, Check, Ellipsis } from "lucide-react";
import { saveChatNote } from "@/lib/chat-materials";
import { ConversationBubble } from "@/components/cockpit/conversation-bubble";
import { OpenRouterCost } from "@/components/cockpit/openrouter-cost";
import { useLanguage } from "@/lib/i18n";
import type { ChatMessage } from "@/components/cockpit/cockpit-chat-thread";
import type { HistoryRequestDetail } from "@/lib/types";
type StudioMessageData = ChatMessage & { studioEvidence?: import("@/lib/studio-evidence").StudioEvidence };
const Message = memo(function StudioMessage({ message, detail, onError, noteSession }: Readonly<{
  noteSession?: string;
  message: StudioMessageData; detail?: HistoryRequestDetail; onError: (message: string) => void;
}>) {
  const { t } = useLanguage(); const [copied, setCopied] = useState(false);
  const [note, setNote] = useState<"idle" | "saving" | "saved">("idle");
  const noteLabel = {
    idle: "chat2.saveNote",
    saving: "chat2.noteSaving",
    saved: "chat2.noteSaved",
  } as const;
  const canSave = !!noteSession && message.role === "assistant" && !!message.requestId
    && !message.pending && !message.policyBlocked && !!message.text.trim()
    && (message.status == null || message.status === "COMPLETED");
  const save = async () => {
    if (!noteSession || !message.requestId || note !== "idle") return;
    setNote("saving");
    try {
      await saveChatNote(noteSession, message.requestId);
      setNote("saved");
    } catch {
      setNote("idle");
      onError(t("chat2.noteSaveFailed"));
    }
  };
  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) { throw new Error("clipboard_unavailable"); }
      await navigator.clipboard.writeText(message.text);
      setCopied(true);
    }
    catch { onError(t("chat2.copyFailed")); }
  };
  const messageActions = <>
    <button type="button" className="studio-copy" onClick={() => { void copy(); }}>{copied ? <Check size={14} /> : <Copy size={14} />}{t(copied ? "chat2.copied" : "chat2.copy")}</button>
    {canSave && <button type="button" className="studio-copy" disabled={note !== "idle"} onClick={() => { void save(); }}>
      <Bookmark size={14} />{t(noteLabel[note])}
    </button>}
  </>;
  const showProof = message.role === "assistant" && !message.pending && !message.policyBlocked
    && message.status === "COMPLETED" && !!message.requestId;
  const receipt = message.studioEvidence?.calculator ??
    (detail?.request_id === message.requestId ? detail?.studioCalculator : undefined);
  const links = message.studioEvidence?.links;
  const turnCost = message.role === "assistant" && detail?.openrouter_cost;
  return <article className={"studio-message studio-message-" + message.role} data-testid={"chat2-message-" + message.role}>
    <ConversationBubble {...message} requestId={message.requestId ?? undefined} text={message.text} footerActions={messageActions} />
    {showProof && receipt && <p className="studio-muted text-sm" data-testid="studio-calculator-receipt">
      {t("chat2.calculatorSucceeded")} · <strong>{receipt.value}{receipt.unit && " " + receipt.unit}</strong>
    </p>}
    {showProof && !!links?.length && <div className="studio-muted text-sm" data-testid="studio-source-receipt">
      {t("chat2.sourcesRead")}
      {links.map(url => <a key={url} href={url} className="block break-all underline" target="_blank" rel="noopener noreferrer">{url}</a>)}
    </div>}
    {message.role === "assistant" && (detail?.model_identity ?? message.modelIdentity) && <p className="studio-message-meta studio-muted" data-testid="native-turn-identity">{t("chat2.nativeText.usedWeights")}: {(detail?.model_identity ?? message.modelIdentity)!.adapter_id} · {(detail?.model_identity ?? message.modelIdentity)!.weights_sha256}</p>}
    {!!message.materialIds?.length && <p className="studio-message-meta studio-muted">{t("chat2.materials")}: {message.materialIds.length}</p>}
    {turnCost && <details className="studio-message-meta studio-turn-cost"><summary>{t("chat2.costs")}</summary><OpenRouterCost cost={turnCost} t={t} /></details>}
    {!message.pending && message.text.trim() && <details className="studio-message-mobile-actions">
      <summary aria-label={t("chat2.mobile.messageActions")}><Ellipsis size={18} aria-hidden="true" /></summary>
      <div>{messageActions}</div>
      {turnCost && <OpenRouterCost cost={turnCost} t={t} />}
    </details>}
  </article>;
}, (previous, next) => previous.noteSession === next.noteSession && previous.onError === next.onError && previous.detail === next.detail &&
  previous.message.text === next.message.text && previous.message.status === next.message.status && previous.message.pending === next.message.pending &&
  previous.message.connectionLost === next.message.connectionLost &&
  previous.message.timestamp === next.message.timestamp && previous.message.requestId === next.message.requestId && previous.message.role === next.message.role &&
  previous.message.contextUsed === next.message.contextUsed && previous.message.policyBlocked === next.message.policyBlocked &&
  previous.message.reasonCode === next.message.reasonCode && previous.message.userMessage === next.message.userMessage &&
  previous.message.studioEvidence === next.message.studioEvidence &&
  previous.message.modelIdentity === next.message.modelIdentity &&
  previous.message.materialIds?.join("|") === next.message.materialIds?.join("|"));
export function StudioThread({ messages, details, scrollRef, onScroll, loading, onError, noteSession }: Readonly<{
  noteSession?: string;
  messages: StudioMessageData[]; details: Record<string, HistoryRequestDetail>; scrollRef: React.RefObject<HTMLDivElement>; onScroll: () => void; loading: boolean; onError: (message: string) => void;
}>) {
  const { t } = useLanguage(); const [visibleCount, setVisibleCount] = useState(60);
  const visible = messages.slice(-visibleCount);
  return <section className="studio-thread" ref={scrollRef} onScroll={onScroll} aria-label={t("chat2.session")} data-testid="chat2-thread">
    {loading && !messages.length && <output>{t("chat2.loading")}</output>}
    {!loading && !messages.length && <div className="studio-welcome"><span className="studio-welcome-mark">V</span><h2>{t("chat2.emptyTitle")}</h2><p>{t("chat2.emptyHint")}</p></div>}
    {messages.length > visibleCount && <button type="button" className="studio-button" onClick={() => setVisibleCount(value => value + 60)}>{t("chat2.earlier")}</button>}
    {visible.map(message => <Message key={message.bubbleId} message={message} noteSession={noteSession} detail={message.requestId ? details[message.requestId] : undefined} onError={onError} />)}
  </section>;
}
