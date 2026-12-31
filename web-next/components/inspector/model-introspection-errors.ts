import type { LanguageCode } from "@/lib/i18n";

const pl = {
  empty: "Wpisz pytanie przed uruchomieniem analizy.",
  tooLong: "Skróć pytanie do 50 000 znaków.",
  cancelled: "Analiza zatrzymana.",
  timeout: "Model nie przesłał danych przez 90 sekund. Spróbuj ponownie.",
  interrupted: "Przerwano połączenie przed zakończeniem analizy. Spróbuj ponownie.",
  failed: "Nie udało się wykonać analizy. Spróbuj ponownie.",
  snapshot: "Nie udało się odświeżyć stanu modelu. Spróbuj ponownie.",
};

type Messages = typeof pl;

export const introspectionErrors: Record<LanguageCode, Messages> = {
  pl,
  en: {
    empty: "Enter a question before running the analysis.",
    tooLong: "Shorten the question to 50,000 characters.",
    cancelled: "Analysis stopped.",
    timeout: "No data received from the model for 90 seconds. Try again.",
    interrupted: "The connection closed before analysis finished. Try again.",
    failed: "Analysis failed. Try again.",
    snapshot: "Could not refresh model status. Try again.",
  },
  de: {
    empty: "Geben Sie vor der Analyse eine Frage ein.",
    tooLong: "Kürzen Sie die Frage auf 50.000 Zeichen.",
    cancelled: "Analyse gestoppt.",
    timeout: "Seit 90 Sekunden keine Daten vom Modell. Versuchen Sie es erneut.",
    interrupted: "Verbindung vor Abschluss der Analyse beendet. Versuchen Sie es erneut.",
    failed: "Analyse fehlgeschlagen. Versuchen Sie es erneut.",
    snapshot: "Modellstatus konnte nicht aktualisiert werden. Versuchen Sie es erneut.",
  },
};

function readDetail(detail: unknown, messages: Messages): string {
  if (typeof detail === "string") return detail.trim();
  if (Array.isArray(detail)) {
    return detail.map(item => readDetail(item, messages)).filter(Boolean).join(" · ");
  }
  if (!detail || typeof detail !== "object") return "";
  const data = detail as Record<string, unknown>;
  if (data.type === "string_too_long" && Array.isArray(data.loc) && data.loc.includes("prompt")) {
    return messages.tooLong;
  }
  return readDetail(data.detail ?? data.msg ?? data.message, messages);
}

export function introspectionErrorMessage(body: string, messages: Messages, fallback = messages.failed) {
  try {
    return readDetail(JSON.parse(body), messages) || fallback;
  } catch {
    const text = body.trim();
    return text && !text.startsWith("<") ? text : fallback;
  }
}
