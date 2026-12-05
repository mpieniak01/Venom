export const systemStatus = {
  title: "STATUS SYSTEMU",
  api: "API",
  queue: "Kolejka",
  llm: "LLM",
  hints: {
    apiUnavailable: "API niedostępne",
    llmUnavailable: "Nie udało się odczytać stanu LLM",
    waiting: "Oczekiwanie na odpowiedź...",
    apiReady: "API dostępne",
    queueDetails: "Aktywne {{active}} • Oczekujące {{pending}}",
    queueReady: "Kolejka gotowa",
    queuePaused: "Kolejka wstrzymana",
    queueEmpty: "Brak danych kolejki",
    unknown: "nieznany",
    llmDetails: "{{server}} • {{model}}",
    llmNone: "Brak aktywnego modelu LLM",
  },
};
