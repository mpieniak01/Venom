export const systemStatus = {
  title: "SYSTEM STATUS",
  api: "API",
  queue: "Queue",
  llm: "LLM",
  hints: {
    apiUnavailable: "API unavailable",
    llmUnavailable: "Could not read LLM status",
    waiting: "Waiting for response...",
    apiReady: "API available",
    queueDetails: "Active {{active}} • Pending {{pending}}",
    queueReady: "Queue ready",
    queuePaused: "Queue paused",
    queueEmpty: "No queue data",
    unknown: "unknown",
    llmDetails: "{{server}} • {{model}}",
    llmNone: "No active LLM model",
  },
};
