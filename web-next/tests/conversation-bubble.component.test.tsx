import assert from "node:assert/strict";
import { test } from "node:test";
import { cleanup, render } from "@testing-library/react";
import { ConversationBubble } from "../components/cockpit/conversation-bubble";
import { StudioThread } from "../components/chat/studio-thread";
import type { ChatMessage } from "../components/cockpit/cockpit-chat-thread";
import { LanguageProvider } from "../lib/i18n";
import { pl } from "../lib/i18n/locales/pl";

test("empty assistant turns only show typing for active generation", () => {
  function turn(status?: string, pending = false) {
    return (
      <LanguageProvider initialLanguage="pl" initialDictionary={pl}>
        <ConversationBubble role="assistant" timestamp="" text="" status={status} pending={pending} />
      </LanguageProvider>
    );
  }
  try {
    const view = render(turn("PROCESSING", true));
    const announcement = view.container.querySelector('[aria-live="polite"]');
    assert.ok(announcement);
    assert.equal(announcement.textContent?.trim(), "");
    assert.ok(view.container.querySelector(".typing-dots"));
    for (const [status, message, announces] of [
      ["FAILED", "Nie udało się wygenerować odpowiedzi. Możesz wysłać wiadomość ponownie.", true],
      ["CANCELLED", "Generowanie odpowiedzi zostało przerwane.", true],
      ["LOST", "Nie udało się wygenerować odpowiedzi. Możesz wysłać wiadomość ponownie.", true],
      ["COMPLETED", "Brak treści.", false],
      [undefined, "Brak treści.", false],
    ] as const) {
      view.rerender(turn(status, status === "CANCELLED"));
      assert.ok(view.container.textContent?.includes(message));
      assert.equal(view.container.querySelector('[aria-live="polite"]'), announcement);
      assert.equal(announcement.textContent?.trim(), announces ? message : "");
      assert.ok(!view.container.querySelector(".typing-dots"));
      assert.ok(!view.container.textContent?.includes("Generuję odpowiedź"));
    }
  } finally {
    cleanup();
  }
});

test("finished chat turns open web sources separately and preserve code and local links", () => {
  const text = [
    "https://pl.wikipedia.org/wiki/Termometr.",
    "[Źródło](https://example.org/article?q=1&lang=pl)",
    "`https://example.org/code`",
    "[Sekcja](#sekcja)",
  ].join("\n\n");
  try {
    const view = render(<ConversationBubble role="assistant" timestamp="" text={text} status="COMPLETED" />);
    const links = Array.from(view.container.querySelectorAll("a"));
    assert.deepEqual(links.map(link => [link.textContent, link.getAttribute("href"), link.target, link.rel]), [
      ["https://pl.wikipedia.org/wiki/Termometr", "https://pl.wikipedia.org/wiki/Termometr", "_blank", "noopener noreferrer"],
      ["Źródło", "https://example.org/article?q=1&lang=pl", "_blank", "noopener noreferrer"],
      ["Sekcja", "#sekcja", "", ""],
    ]);
    assert.equal(view.container.querySelector("code")?.textContent, "https://example.org/code");
  } finally {
    cleanup();
  }
});

test("streamed replies replace the placeholder immediately and track each update", () => {
  function turn(text: string) {
    return (
      <LanguageProvider initialLanguage="pl" initialDictionary={pl}>
        <ConversationBubble role="assistant" timestamp="" text={text} status="PROCESSING" pending />
      </LanguageProvider>
    );
  }
  try {
    const view = render(turn(""));
    for (const fragment of ["Pierwszy fragment", "Pierwszy fragment + reszta", "Korekta"]) {
      view.rerender(turn(fragment));
      const body = view.container.querySelector(".typing-dots")?.parentElement;
      assert.equal(body?.textContent, fragment);
    }
  } finally {
    cleanup();
  }
});


test("Studio pending message renders connection loss and recovery without a status change", () => {
  const message: ChatMessage = {
    bubbleId: "pending-turn", requestId: "task-id", role: "assistant",
    text: "", timestamp: "", status: "PROCESSING", pending: true,
  };
  const sharedProps = {
    details: {}, scrollRef: { current: null }, onScroll: () => {},
    loading: false, onError: () => {},
  };
  function thread(connectionLost: boolean) {
    return <LanguageProvider initialLanguage="pl" initialDictionary={pl}>
      <StudioThread {...sharedProps} messages={[{ ...message, connectionLost }]} />
    </LanguageProvider>;
  }
  try {
    const view = render(thread(false));
    assert.ok(view.container.querySelector(".typing-dots"));
    view.rerender(thread(true));
    assert.ok(!view.container.querySelector(".typing-dots"));
    assert.ok(view.container.textContent?.includes("Utracono połączenie z API"));
    view.rerender(thread(false));
    assert.ok(view.container.querySelector(".typing-dots"));
    assert.ok(!view.container.textContent?.includes("Utracono połączenie z API"));
  } finally {
    cleanup();
  }
});
