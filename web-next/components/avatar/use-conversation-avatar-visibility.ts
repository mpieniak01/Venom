"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

const key = "venom.conversation-avatar.visible";
const changed = "venom:conversation-avatar-visibility";
let fallback: boolean | undefined;

function preference() {
  try {
    if (fallback !== undefined) return fallback;
    const saved = window.localStorage.getItem(key);
    return saved === null ? undefined : saved === "1";
  } catch {
    return undefined;
  }
}

function subscribe(update: () => void) {
  window.addEventListener(changed, update);
  window.addEventListener("storage", update);
  return () => {
    window.removeEventListener(changed, update);
    window.removeEventListener("storage", update);
  };
}

function subscribePage(update: () => void) {
  document.addEventListener("visibilitychange", update);
  return () => document.removeEventListener("visibilitychange", update);
}

const serverHidden = () => false;
const pageVisible = () => document.visibilityState !== "hidden";

export function useConversationAvatarVisibility(defaultOpen: boolean) {
  // Start closed during hydration. Read storage only on mount or preference changes.
  const [saved, setSaved] = useState<boolean | undefined>(false);
  useEffect(() => {
    const update = () => setSaved(preference());
    update();
    return subscribe(update);
  }, []);
  const open = saved ?? defaultOpen;
  const visible = useSyncExternalStore(subscribePage, pageVisible, serverHidden);
  const [minimized, setMinimized] = useState(false);
  const setOpen = useCallback((next: boolean) => {
    setMinimized(false);
    try {
      window.localStorage.setItem(key, next ? "1" : "0");
      fallback = undefined;
    } catch {
      fallback = next;
    }
    window.dispatchEvent(new Event(changed));
  }, []);
  return { open, setOpen, minimized, setMinimized, active: open && visible && !minimized };
}

export type AvatarVisibility = ReturnType<typeof useConversationAvatarVisibility>;
