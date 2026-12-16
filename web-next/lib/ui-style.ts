export const UI_STYLE_STORAGE_KEY = "venom-ui-style";
export type UiStyle = "classic" | "compact";

export function normalizeUiStyle(value: string | null): UiStyle {
  return value === "compact" ? "compact" : "classic";
}

export function readUiStyle(): UiStyle {
  if (typeof window === "undefined") return "classic";
  try {
    return normalizeUiStyle(window.localStorage.getItem(UI_STYLE_STORAGE_KEY));
  } catch {
    return "classic";
  }
}

// Changing density reflows all earlier messages. Keep the first visible message
// at its offset inside the thread, or keep following the latest response.
function captureReadingPosition(thread: HTMLElement) {
  const atEnd = thread.scrollHeight - thread.scrollTop - thread.clientHeight <= 12;
  if (atEnd) return () => { thread.scrollTop = thread.scrollHeight; };

  const top = thread.getBoundingClientRect().top;
  const messages = thread.querySelectorAll<HTMLElement>("[data-conversation-message]");
  const anchor = Array.from(messages).find(node => node.getBoundingClientRect().bottom > top);
  if (!anchor) return () => {};
  const offset = anchor.getBoundingClientRect().top - top;
  return () => {
    const nextOffset = anchor.getBoundingClientRect().top - thread.getBoundingClientRect().top;
    thread.scrollTop += nextOffset - offset;
  };
}

export function applyUiStyle(style: UiStyle) {
  const root = document.documentElement;
  if (root.dataset.uiStyle === style) return;
  const threads = document.querySelectorAll<HTMLElement>(".studio-thread, .chat-history-scroll");
  const restore = Array.from(threads, captureReadingPosition);
  root.dataset.uiStyle = style;
  for (const restorePosition of restore) restorePosition();
}
