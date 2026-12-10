import assert from "node:assert/strict";
import { test } from "node:test";
import { cleanup, render } from "@testing-library/react";
import { ConversationBubble } from "../components/cockpit/conversation-bubble";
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
