export const systemStatus = {
  title: "SYSTEMSTATUS",
  api: "API",
  queue: "Queue",
  llm: "LLM",
  hints: {
    apiUnavailable: "API nicht erreichbar",
    llmUnavailable: "LLM-Status konnte nicht abgerufen werden",
    waiting: "Warte auf Antwort...",
    apiReady: "API verfügbar",
    queueDetails: "Aktiv {{active}} • Ausstehend {{pending}}",
    queueReady: "Queue bereit",
    queuePaused: "Queue pausiert",
    queueEmpty: "Keine Queue-Daten",
    unknown: "unbekannt",
    llmDetails: "{{server}} • {{model}}",
    llmNone: "Kein aktives LLM-Modell",
  },
};
