import type { components } from "@/lib/generated/api-types";
import { useLanguage } from "@/lib/i18n";
import {
  Boxes,
  Cpu,
  Database,
  ListTree,
  MessageSquare,
  Route,
  ScanText,
} from "lucide-react";

type Schema = components["schemas"];
export type Execution = Schema["ExecutionItem"];
export type Detail = Schema["ExecutionDetail"];
export type Step = Schema["ExecutionStepView"];
export type ListPage = Schema["ExecutionListResponse"];
export type Configuration = Schema["FlowConfigurationResponse"];
export type Audit = Schema["ControlAuditSummaryResponse"];
export type Status = Execution["display_status"];
export type Tab = "executions" | "configuration" | "changes";
export const statuses: Status[] = [
  "PROCESSING",
  "PENDING",
  "COMPLETED",
  "FAILED",
  "ABORTED",
  "LOST",
  "UNKNOWN",
  "CONFLICT",
];
export const results = [
  "success",
  "failure",
  "rejected",
  "partial",
  "cancelled",
];
export const isActive = (status: Status) =>
  status === "PENDING" || status === "PROCESSING";
export const isUuid = (id: string) =>
  /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(id);
export function parseRoute(search: string) {
  const params = new URLSearchParams(search);
  const rawTab = params.get("tab");
  const tab: Tab =
    rawTab === "configuration" || rawTab === "changes" ? rawTab : "executions";
  const step = Number(params.get("step"));
  return {
    tab,
    id: params.get("request_id")?.toLowerCase() ?? null,
    step: Number.isSafeInteger(step) && step > 0 ? step : null,
  };
}
export function localDay(now = new Date()) {
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  return { from: start.toISOString(), to: end.toISOString() };
}
export function preferred(items: Execution[]) {
  return (
    items.find((x) => x.display_status === "PROCESSING") ??
    items.find((x) => x.display_status === "PENDING") ??
    items[0]
  );
}
export function defaultStep(steps: Step[]) {
  return (
    steps.findLast((s) =>
      ["error", "failed"].includes(s.status.toLowerCase()),
    ) ?? steps.at(-1)
  );
}
export const stepKey = (step: Step) =>
  JSON.stringify([step.index, step.component, step.action, step.timestamp]);
const actions: Record<string, [string, typeof Cpu]> = {
  "User.submit_request": ["submit", MessageSquare],
  "RoutingDecision.compute": ["route", Route],
  "DecisionGate.tool_requirement": ["tools", Boxes],
  "DecisionGate.context_preview": ["context", Database],
  "Orchestrator.classify_intent": ["intent", ScanText],
  "LLM.start": ["llm", Route],
  "DecisionGate.single_model_execution": ["modelChoice", Cpu],
};
export function stepInfo(step: Step, t: (key: string) => string) {
  const action = actions[step.component + "." + step.action];
  return {
    Icon: action?.[1] ?? ListTree,
    title: action ? t(action[0]) : step.action || step.component,
  };
}
export function useLabels() {
  const { language, t: translate } = useLanguage();
  const t = (key: string) => translate("workflowControl." + key);
  const time = (stamp: string, ms = false, day = false) =>
    new Date(stamp).toLocaleString(language, {
      ...(day ? { day: "2-digit", month: "2-digit", year: "numeric" } : {}),
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
      ...(ms ? { fractionalSecondDigits: 3 } : {}),
    });
  const number = (n: number) => n.toLocaleString(language);
  const steps = (n: number) =>
    number(n) + " " + t("steps." + new Intl.PluralRules(language).select(n));
  return { t, time, number, steps };
}
