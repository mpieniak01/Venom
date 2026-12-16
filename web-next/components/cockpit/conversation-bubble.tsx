"use client";

import { Badge } from "@/components/ui/badge";
import { MarkdownPreview } from "@/components/ui/markdown";
import { isComputationContent } from "@/lib/markdown-format";
import { getPolicyBlockBadgeLabel } from "@/lib/policy-utils";
import { statusTone } from "@/lib/status";
import { TYPING_EFFECT } from "@/lib/ui-config";
import { useTranslation } from "@/lib/i18n";
import { normalizeAssistantDisplayText } from "@/components/cockpit/cockpit-utils";
import { useEffect, useState } from "react";
import type { ReactNode } from "react";

type ConversationBubbleProps = Readonly<{
  role: "user" | "assistant";
  timestamp: string;
  text: string;
  status?: string | null;
  requestId?: string;
  isSelected?: boolean;
  onSelect?: () => void;
  pending?: boolean;
  footerActions?: ReactNode;
  footerExtra?: ReactNode;
  forcedLabel?: string | null;
  modeLabel?: string | null;
  sourceLabel?: string | null;
  contextUsed?: {
    lessons?: string[];
    memory_entries?: string[];
  } | null;
  policyBlocked?: boolean;
  reasonCode?: string | null;
  userMessage?: string | null;
}>;

function resolveStatusLabel(
  status: string | null | undefined,
  t: ReturnType<typeof useTranslation>,
) {
  if (!status) return null;
  const normalized = status.toUpperCase();
  switch (normalized) {
    case "CANCELLED":
      return t("chat2.cancelled");
    case "COMPLETED":
      return t("cockpit.chatStatus.completed");
    case "FAILED":
      return t("cockpit.chatStatus.failed");
    case "LOST":
      return t("cockpit.chatStatus.lost");
    case "PENDING":
      return t("cockpit.chatStatus.pending");
    case "PROCESSING":
      return t("cockpit.chatStatus.processing");
    default:
      break;
  }
  const localizedMap: Record<string, string> = {
    "W TOKU": t("cockpit.chatStatus.inProgress"),
    "WYSŁANO": t("cockpit.chatStatus.sent"),
    "WYSYŁANO": t("cockpit.chatStatus.sent"),
    "W KOLEJCE": t("cockpit.chatStatus.queued"),
    "BŁĄD STRUMIENIA": t("cockpit.chatStatus.streamError"),
  };
  return localizedMap[normalized] ?? status;
}

function resolveModeLabelText(
  modeLabel: string | null | undefined,
  t: ReturnType<typeof useTranslation>,
) {
  if (!modeLabel) return null;
  const normalized = modeLabel.toLowerCase();
  if (normalized === "direct") return t("cockpit.chatMode.direct");
  if (normalized === "normal") return t("cockpit.chatMode.normal");
  if (normalized === "complex") return t("cockpit.chatMode.complex");
  return modeLabel;
}

function resolveTimeLabel(timestamp: string) {
  if (!timestamp) return "";
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("pl-PL", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

function renderMessageBody(input: {
  showTyping: boolean;
  visibleText: string;
  text: string;
  emptyLabel?: string;
  t: ReturnType<typeof useTranslation>;
}): ReactNode {
  const { showTyping, visibleText, text, emptyLabel, t } = input;
  if (showTyping) {
    return (
      <p className="whitespace-pre-wrap text-sm text-white/90">
        {visibleText}
        <span className="typing-dots" aria-hidden="true">
          <span className="typing-dot" />
          <span className="typing-dot" />
          <span className="typing-dot" />
        </span>
      </p>
    );
  }
  if (text.trim().length > 0) {
    return (
      <MarkdownPreview chatLinks content={text} emptyState={t("cockpit.chatLabels.emptyContent")} mode="final" />
    );
  }
  return emptyLabel ? <p className="text-sm text-zinc-400">{emptyLabel}</p> : null;
}

function useVisibleTypingText(text: string, active: boolean, displayText: string) {
  const [visibleText, setVisibleText] = useState(displayText);
  useEffect(() => {
    if (!active) return;
    const timer = globalThis.setInterval(() => {
      setVisibleText((previous) => {
        if (!text.startsWith(previous)) return "";
        if (previous.length >= text.length) return previous;
        const step = Math.max(1, Math.ceil(text.length / TYPING_EFFECT.MAX_STEPS));
        return text.slice(0, previous.length + step);
      });
    }, TYPING_EFFECT.INTERVAL_MS);
    return () => globalThis.clearInterval(timer);
  }, [active, text]);
  return visibleText;
}

function emptyResponseAnnouncement(
  isUser: boolean,
  status: string | undefined,
  text: string,
  t: ReturnType<typeof useTranslation>,
) {
  if (isUser || text.trim()) return "";
  switch (status) {
    case "CANCELLED":
      return t("cockpit.chatLabels.responseInterrupted");
    case "FAILED":
    case "LOST":
      return t("cockpit.chatLabels.responseFailed");
    default:
      return "";
  }
}

function shouldRenderFooter(input: {
  footerActions?: ReactNode;
  footerExtra?: ReactNode;
  forcedLabel?: string | null;
  policyBlocked?: boolean;
  isUser: boolean;
  pending?: boolean;
  status?: string | null;
  requestId?: string;
}) {
  const {
    footerActions,
    footerExtra,
    forcedLabel,
    policyBlocked,
    isUser,
    pending,
    status,
    requestId,
  } = input;
  if (footerActions || footerExtra || forcedLabel || policyBlocked) return true;
  if (isUser) return false;
  return Boolean(pending || status || requestId);
}

function renderPolicyBlockedNotice(input: {
  policyBlocked?: boolean;
  userMessage?: string | null;
  t: ReturnType<typeof useTranslation>;
}) {
  const { policyBlocked, userMessage, t } = input;
  if (!policyBlocked) return null;
  return (
    <div data-conversation-notice className="mt-3 rounded-lg border border-red-500/30 bg-red-500/10 p-3">
      <div className="flex items-start gap-2">
        <span className="text-lg">🚫</span>
        <div className="flex-1">
          <p className="text-sm font-medium text-red-200">
            {t("cockpit.chatLabels.policyBlocked")}
          </p>
          <p className="mt-1 text-xs text-red-300/80">
            {userMessage || t("cockpit.chatLabels.policyBlockedDefault")}
          </p>
        </div>
      </div>
    </div>
  );
}

function renderBubbleFooter(input: {
  shouldRender: boolean;
  footerActions?: ReactNode;
  footerExtra?: ReactNode;
  forcedLabel?: string | null;
  sourceLabel?: string | null;
  pending?: boolean;
  role: "user" | "assistant";
  isUser: boolean;
  status?: string | null;
  policyBlocked?: boolean;
  reasonCode?: string | null;
  statusLabel: string | null;
  modeLabelText: string | null;
  contextUsed?: {
    lessons?: string[];
    memory_entries?: string[];
  } | null;
  requestId?: string;
  footerClickable: boolean;
  onSelect?: () => void;
  t: ReturnType<typeof useTranslation>;
}) {
  const {
    shouldRender,
    footerActions,
    footerExtra,
    forcedLabel,
    sourceLabel,
    pending,
    role,
    isUser,
    status,
    policyBlocked,
    reasonCode,
    statusLabel,
    modeLabelText,
    contextUsed,
    requestId,
    footerClickable,
    onSelect,
    t,
  } = input;
  if (!shouldRender) return null;

  return (
    <div data-conversation-footer className="mt-4 border-t border-white/10 pt-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
        {footerActions && (
          <span data-conversation-actions className="flex items-center gap-2">{footerActions}</span>
        )}
        {forcedLabel && <Badge tone="neutral">{forcedLabel}</Badge>}
        {sourceLabel && <Badge tone="neutral">{sourceLabel}</Badge>}
        {pending && role === "assistant" && (
          <span className="text-amber-300">{t("cockpit.chatStatus.inProgress")}</span>
        )}
        {!isUser && status && (
          <Badge tone={policyBlocked ? "danger" : statusTone(status)}>
            {policyBlocked
              ? getPolicyBlockBadgeLabel(reasonCode)
              : (statusLabel ?? status)}
          </Badge>
        )}
        {!isUser && status && modeLabelText && (
          <Badge tone="neutral">{modeLabelText}</Badge>
        )}
        {contextUsed?.lessons && contextUsed.lessons.length > 0 && (
          <Badge tone="neutral" title={t("cockpit.chatLabels.lessonsUsed")}>
            🎓 {contextUsed.lessons.length}
          </Badge>
        )}
        {contextUsed?.memory_entries && contextUsed.memory_entries.length > 0 && (
          <Badge tone="neutral" title={t("cockpit.chatLabels.memoryUsed")}>
            🧠 {contextUsed.memory_entries.length}
          </Badge>
        )}
        {requestId && <span>#{requestId.slice(0, 6)}…</span>}
        {!pending && !isUser && footerClickable && (
          <span className="ml-auto text-caption">
            <button
              type="button"
              className="text-xs uppercase tracking-wide text-zinc-300 transition hover:text-white"
              onClick={(event) => {
                event.stopPropagation();
                onSelect?.();
              }}
            >
              {t("cockpit.chatLabels.detailsLink")}
            </button>
          </span>
        )}
      </div>
      {footerExtra && <div className="mt-2">{footerExtra}</div>}
    </div>
  );
}

export function ConversationBubble({
  role,
  timestamp,
  text,
  status,
  requestId,
  isSelected,
  onSelect,
  pending,
  footerActions,
  footerExtra,
  forcedLabel,
  modeLabel,
  sourceLabel,
  contextUsed,
  policyBlocked,
  reasonCode,
  userMessage,
}: ConversationBubbleProps) {
  const t = useTranslation();
  const isUser = role === "user";
  const normalizedStatus = status?.toUpperCase();
  const isTerminal = ["COMPLETED", "FAILED", "CANCELLED", "LOST"].includes(normalizedStatus ?? "");
  const isPending = !isTerminal && pending;
  const showTyping = !isUser && (isPending ||
    ["PENDING", "PROCESSING", "W TOKU", "W KOLEJCE"].includes(normalizedStatus ?? ""));
  const displayText = isUser ? text : normalizeAssistantDisplayText(text);
  const showComputationLabel =
    !isUser && !showTyping && isComputationContent(displayText);
  const disabled = isPending || !onSelect;
  const typingText =
    displayText.trim().length > 0 ? displayText : t("cockpit.chatLabels.generating");
  const visibleText = useVisibleTypingText(typingText, showTyping, displayText);
  const announcement = emptyResponseAnnouncement(isUser, normalizedStatus, displayText, t);
  const statusLabel = resolveStatusLabel(status, t);
  const modeLabelText = resolveModeLabelText(modeLabel, t);
  const footerClickable = !disabled && !isUser;
  const timeLabel = resolveTimeLabel(timestamp);
  const showFooter = shouldRenderFooter({
    footerActions,
    footerExtra,
    forcedLabel,
    policyBlocked,
    isUser,
    pending: isPending,
    status,
    requestId,
  });
  const emptyLabel = isUser ? "…" : t("cockpit.chatLabels.emptyContent");
  const messageBody = renderMessageBody({
    showTyping,
    visibleText,
    text: displayText,
    emptyLabel: announcement ? undefined : emptyLabel,
    t,
  });

  return (
    <div
      data-conversation-message={role}
      data-testid={isUser ? "conversation-bubble-user" : "conversation-bubble-assistant"}
      className={`w-full min-w-0 overflow-hidden rounded-3xl border px-4 py-3 text-left text-sm shadow-lg transition focus-visible:outline focus-visible:outline-2 focus-visible:outline-violet-500/50 ${isUser
        ? "ml-auto border-violet-500/40 bg-gradient-to-r from-violet-500/20 via-violet-500/10 to-transparent text-violet-50"
        : "border-white/10 bg-white/5 text-zinc-100"
        } ${isSelected ? "ring-2 ring-violet-400/60" : ""} ${pending ? "cursor-wait opacity-95" : ""}`}
    >
      <div data-conversation-header className="flex items-center justify-between text-caption">
        <span>{isUser ? t("cockpit.chatLabels.user") : "Venom"}</span>
        <span>{timeLabel}</span>
      </div>
      <div data-conversation-body className="mt-3 min-w-0 overflow-hidden text-[15px] leading-relaxed text-white">
        {showComputationLabel && (
          <p className="mb-2 text-xs uppercase tracking-[0.35em] text-emerald-200/80">
            {t("cockpit.chatLabels.computationResult")}
          </p>
        )}
        {messageBody}
        {!isUser && (
          <p aria-live="polite" className={announcement ? "text-sm text-zinc-400" : "sr-only"}>
            {announcement}
          </p>
        )}
      </div>
      {renderPolicyBlockedNotice({ policyBlocked, userMessage, t })}
      {renderBubbleFooter({
        shouldRender: showFooter,
        footerActions,
        footerExtra,
        forcedLabel,
        sourceLabel,
        pending: isPending,
        role,
        isUser,
        status,
        policyBlocked,
        reasonCode,
        statusLabel,
        modeLabelText,
        contextUsed,
        requestId,
        footerClickable,
        onSelect,
        t,
      })}
    </div>
  );
}
