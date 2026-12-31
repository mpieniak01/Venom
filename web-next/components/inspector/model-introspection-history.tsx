"use client";

import { useState } from "react";
import { ChevronDown, Download, History, RotateCcw, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import type { AnalysisResult } from "./model-introspection-dashboard-types";
import { historyLabels } from "./model-introspection-history-labels";
import { measuredTokens } from "./model-introspection-tokens";

type Props = Readonly<{ result: AnalysisResult | null; onReuse: (prompt: string) => void; busy?: boolean }>;
type Analysis = NonNullable<AnalysisResult["analysis"]>;

function capture(id: number, analysis: Analysis) {
  const tokens = measuredTokens({ status: "completed", analysis });
  const stream = analysis.stream_profile;
  const generation = analysis.generation_profile;
  // Only keep user-visible content and allowlisted metrics, never the runtime snapshot or a trace.
  return {
    id,
    prompt: analysis.prompt,
    response: analysis.response,
    metrics: {
      model: analysis.model,
      provider: analysis.provider,
      elapsed_ms: analysis.elapsed_ms,
      first_token_ms: stream?.first_token_ms ?? null,
      completion_tokens: stream?.completion_tokens ?? null,
      tokens_per_second: stream?.tokens_per_second ?? null,
      characters: Array.from(analysis.response).length,
      mean_probability: tokens.length
        ? Number((100 * tokens.reduce((sum, item) => sum + item.probability, 0) / tokens.length).toFixed(4))
        : null,
      linked_fragments: analysis.rag_focus?.source === "graph_fallback"
        ? null : analysis.evidence_coverage?.fragments_linked ?? null,
      temperature: generation?.temperature ?? null,
      top_p: generation?.top_p_applied ?? generation?.top_p ?? null,
    },
  };
}

type Run = ReturnType<typeof capture>;
type RunViewProps = Readonly<{ runs: Run[]; onReuse: Props["onReuse"]; busy: boolean }>;
type Metric = keyof Run["metrics"];

function metrics(run: Run) {
  return Object.keys(run.metrics) as Metric[];
}

function format(value: string | number | null, language: LanguageCode) {
  return typeof value === "number" ? value.toLocaleString(language, { maximumFractionDigits: 2 }) : value ?? "—";
}

// Indented Markdown code blocks keep arbitrary model output inert, including HTML and backticks.
function literal(text: string) {
  return text.replaceAll(/\r\n?/g, "\n").split("\n").map((line) => "    " + line).join("\n");
}

function markdown(runs: Run[], language: LanguageCode) {
  const t = historyLabels[language];
  return runs.map((run) => [
    `# ${t.run} ${run.id}`,
    `## ${t.prompt}`,
    literal(run.prompt),
    `## ${t.response}`,
    literal(run.response),
    `## ${t.metrics}`,
    literal(metrics(run).map((key) => `${t[key]} · ${format(run.metrics[key], language)}`).join("\n")),
  ].join("\n\n")).join("\n\n");
}

function download(runs: Run[], language: LanguageCode, extension: "md" | "json") {
  const isJson = extension === "json";
  const content = isJson ? JSON.stringify(runs, null, 2) : markdown(runs, language);
  const type = isJson ? "application/json" : "text/markdown;charset=utf-8";
  const link = document.createElement("a");
  const url = URL.createObjectURL(new Blob([content], { type }));
  try {
    link.href = url;
    link.download = `venom-${runs.map((run) => run.id).join("-")}.${extension}`;
    link.click();
  } finally {
    globalThis.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

function Results({ runs, onReuse, busy }: RunViewProps) {
  const { language } = useLanguage();
  const t = historyLabels[language];
  const [failed, setFailed] = useState(false);
  function exportFile(extension: "md" | "json") {
    try {
      download(runs, language, extension);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }
  return (
    <>
      <table className="w-full table-fixed text-sm [overflow-wrap:anywhere]">
        <caption className="sr-only">{t.metrics}</caption>
        <thead>
          <tr className="text-right text-emerald-300">
            <th scope="col" className="w-2/5 text-left text-theme-muted">{t.metrics}</th>
            {runs.map((run) => <th scope="col" key={run.id}>#{run.id}</th>)}
          </tr>
        </thead>
        <tbody>
          {metrics(runs[0]).map((key) => (
            <tr key={key} className="border-t border-white/10">
              <th scope="row" className="py-2 text-left font-normal text-theme-muted">{t[key]}</th>
              {runs.map((run) => (
                <td key={run.id} className="pl-2 text-right font-mono">{format(run.metrics[key], language)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <div className={runs.length > 1 ? "grid gap-3 md:grid-cols-2" : ""}>
        {runs.map((run) => (
          <section key={run.id} className="min-w-0 space-y-2 rounded-xl border border-white/10 p-3 text-sm [overflow-wrap:anywhere]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <strong>{t.run} #{run.id}</strong>
              <Button variant="outline" size="sm" disabled={busy} onClick={() => onReuse(run.prompt)}>
                <RotateCcw size={14} aria-hidden />{t.reuse}
              </Button>
            </div>
            <p className="max-h-32 overflow-auto whitespace-pre-wrap text-theme-muted">{run.prompt}</p>
            <p className="max-h-64 overflow-auto whitespace-pre-wrap">{run.response}</p>
          </section>
        ))}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="subtle" onClick={() => exportFile("json")}><Download size={15} aria-hidden />{t.download} JSON</Button>
        <Button size="sm" variant="subtle" onClick={() => exportFile("md")}><Download size={15} aria-hidden />{t.download} Markdown</Button>
      </div>
      {failed && <p role="alert" className="text-sm text-amber-300">{t.failed}</p>}
    </>
  );
}

function Comparison({ runs, onReuse, busy }: RunViewProps) {
  const t = historyLabels[useLanguage().language];
  const [first, setFirst] = useState(runs[0].id);
  const [second, setSecond] = useState(runs[1]?.id ?? 0);
  const selected = runs.find((run) => run.id === first) ?? runs[0];
  const compared = runs.find((run) => run.id === second && run.id !== selected.id);
  const selectStyle = "ui-select mt-1 h-11 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--bg-base,#030917)] px-3 text-sm text-theme-primary";
  const option = (run: Run) => (
    <option value={run.id} key={run.id}>#{run.id} · {run.metrics.model} · {run.prompt.slice(0, 60)}</option>
  );
  return (
    <>
      <div className="grid gap-3 text-sm sm:grid-cols-2">
        <label className="min-w-0">{t.run}
          <select className={selectStyle} value={first} onChange={(event) => {
            const id = Number(event.target.value);
            if (id === second) setSecond(first);
            setFirst(id);
          }}>{runs.map(option)}</select>
        </label>
        <label className="min-w-0">{t.compare}
          <select className={selectStyle} value={second} onChange={(event) => setSecond(Number(event.target.value))}>
            <option value={0}>{t.single}</option>
            {runs.filter((run) => run.id !== first).map(option)}
          </select>
        </label>
      </div>
      <Results runs={compared ? [selected, compared] : [selected]} onReuse={onReuse} busy={busy} />
    </>
  );
}

export function IntrospectionHistory({ result, onReuse, busy = result?.status === "running" }: Props) {
  const t = historyLabels[useLanguage().language];
  const completed = result?.status === "completed" ? result.analysis : null;
  const identity = completed?.process?.request_id || completed;
  const [last, setLast] = useState<typeof identity>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  if (last !== identity) {
    setLast(identity);
    if (completed) {
      const next = capture((runs[0]?.id ?? 0) + 1, completed);
      setRuns([next, ...runs.slice(0, 9)]);
    }
  }
  return (
    <details className="group ui-panel glass-panel min-w-0 rounded-panel px-4 py-3 text-theme-primary">
      <summary className="flex cursor-pointer list-none items-center gap-2 py-1 font-semibold">
        <History size={18} aria-hidden />{t.title}
        <span className="font-mono text-sm text-emerald-300">{runs.length}</span>
        <ChevronDown size={18} aria-hidden className="ml-auto group-open:rotate-180" />
      </summary>
      <div className="mt-3 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-theme-muted">{runs.length ? t.privacy : t.empty}</p>
          {runs.length > 0 && (
            <Button size="sm" variant="ghost" onClick={() => setRuns([])}>
              <Trash2 size={15} aria-hidden />{t.clear}
            </Button>
          )}
        </div>
        {runs.length > 0 && <Comparison key={runs[0].id} runs={runs} onReuse={onReuse} busy={busy} />}
      </div>
    </details>
  );
}
