"use client";

import { useRef, useState, type RefObject } from "react";
import { FilePenLine, Paperclip } from "lucide-react";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { readChatSessions } from "@/lib/chat-sessions";
import { useLanguage } from "@/lib/i18n";
import { useSessionDraft } from "./use-session-draft";

export function materialSelection(value: string): string[] {
  try {
    const parsed: unknown = JSON.parse(value);
    return Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === "string" && id.length < 128).slice(0, 4) : [];
  } catch { return []; }
}

function DraftRow({ id, title, current, onSelect }: Readonly<{
  id: string;
  title: string;
  current: boolean;
  onSelect: () => void;
}>) {
  const { t } = useLanguage();
  const [text] = useSessionDraft(id);
  const [selection] = useSessionDraft("materials:" + id);
  const count = materialSelection(selection).length;
  const preview = text.trim().slice(0, 160);
  if (!preview && !count) return null;
  return <button type="button" className="studio-session studio-draft-row" aria-current={current || undefined} onClick={onSelect}>
    <strong>{title || t("chat2.newChat")}</strong>
    {current && <small>{t("chat2.currentChat")}</small>}
    {preview && <span>{preview}</span>}
    {count > 0 && <small><Paperclip size={13} aria-hidden />{t("chat2.selectedMaterials")} · {count}</small>}
  </button>;
}

/** Mount draft subscriptions only while the list is visible. Opening a draft
 * resumes its own conversation, including its material selection. */
export function StudioDrafts({ sessionId, desktop, disabled, editor, onSelect }: Readonly<{
  sessionId: string;
  desktop: boolean;
  disabled: boolean;
  editor: RefObject<HTMLTextAreaElement | null>;
  onSelect: (id: string) => void;
}>) {
  const { t } = useLanguage();
  const [open, setOpen] = useState(false);
  const resume = useRef(false);
  const sessions = open ? readChatSessions() : [];
  if (open && sessionId && !sessions.some(item => item.id === sessionId)) {
    sessions.unshift({ id: sessionId, title: "", updatedAt: "" });
  }
  return <Sheet open={open} onOpenChange={setOpen}>
    <SheetTrigger asChild>
      <button type="button" className="studio-button studio-quiet studio-tool" disabled={disabled}>
        <FilePenLine size={18} aria-hidden /><span>{t("chat2.drafts")}</span>
      </button>
    </SheetTrigger>
    <SheetContent side={desktop ? "right" : "bottom"} className="studio-mobile-sheet studio-drafts"
      aria-describedby={undefined} onCloseAutoFocus={event => {
        if (!resume.current) return;
        resume.current = false;
        event.preventDefault();
        editor.current?.focus();
      }}>
      <SheetTitle className="studio-mobile-sheet-title">{t("chat2.drafts")}</SheetTitle>
      <div className="studio-mobile-sheet-body">
        {sessions.map(item => <DraftRow key={item.id} id={item.id} title={item.title}
          current={item.id === sessionId} onSelect={() => {
            resume.current = true;
            if (item.id !== sessionId) onSelect(item.id);
            setOpen(false);
          }} />)}
        <p className="studio-drafts-empty">{t("chat2.noDrafts")}</p>
      </div>
    </SheetContent>
  </Sheet>;
}
