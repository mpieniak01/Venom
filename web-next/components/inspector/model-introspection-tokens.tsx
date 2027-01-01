"use client";

import { useMemo, useState } from "react";
import { useIntrospectionLabels } from "./model-introspection-labels";
import { Panel } from "@/components/ui/panel";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import type { AnalysisResult } from "./model-introspection-dashboard-types";

type Analysis = NonNullable<AnalysisResult["analysis"]>;
type Tokens = NonNullable<NonNullable<Analysis["logit_lens"]>["token_probabilities"]>;
type Candidate = Pick<Tokens[number], "token" | "probability">;
type Props = Readonly<{ result: AnalysisResult | null }>;

const pl = {
  title: "Prawdopodobieństwa tokenów",
  empty: "Uruchom analizę, by sprawdzić dostępność danych o tokenach.",
  pending: "Dane o tokenach będą dostępne po zakończeniu analizy, jeśli model je zwróci.",
  missing: "Silnik nie zwrócił prawidłowych prawdopodobieństw tokenów (logprobs) dla tego przebiegu.",
  hint: "Wybierz token, aby zobaczyć jego prawdopodobieństwo i alternatywy. Kolor oznacza prawdopodobieństwo wyboru tokenu, a nie poprawność odpowiedzi.",
  mismatch: "Dane tokenów różnią się od tekstu odpowiedzi. Pokazujemy je osobno, w kolejności zwróconej przez silnik.",
  selected: "Wybrany token",
  alternatives: "Alternatywy",
  missingAlternatives: "Silnik nie zwrócił innych kandydatów dla tej pozycji.",
  low: "poniżej 40%",
  mid: "40% ≤ p < 80%",
  high: "od 80%",
};
const labels = {
  pl,
  en: {
    title: "Token probabilities",
    empty: "Run an analysis to check for token data.",
    pending: "Token data will appear when analysis finishes if the model returns it.",
    missing: "The engine did not provide valid token probabilities (logprobs) for this run.",
    hint: "Choose a token to inspect its probability and alternatives. Colour indicates the probability of choosing a token, not answer correctness.",
    mismatch: "The tokens differ from the response text. They are shown separately in the order returned by the engine.",
    selected: "Selected token",
    alternatives: "Alternatives",
    missingAlternatives: "The engine returned no other candidates for this position.",
    low: "below 40%",
    mid: "40% ≤ p < 80%",
    high: "80% and above",
  },
  de: {
    title: "Token-Wahrscheinlichkeiten",
    empty: "Starte eine Analyse, um die Verfügbarkeit von Token-Daten zu prüfen.",
    pending: "Vom Modell gelieferte Token-Daten erscheinen nach Abschluss der Analyse.",
    missing: "Für diesen Durchlauf lieferte die Engine keine gültigen Token-Wahrscheinlichkeiten (logprobs).",
    hint: "Wähle ein Token, um seine Wahrscheinlichkeit und Alternativen zu sehen. Die Farbe zeigt die Auswahlwahrscheinlichkeit des Tokens, nicht die Richtigkeit der Antwort.",
    mismatch: "Die Tokens weichen vom Antworttext ab. Sie erscheinen separat in der Reihenfolge der Engine.",
    selected: "Gewähltes Token",
    alternatives: "Alternativen",
    missingAlternatives: "Die Engine lieferte für diese Position keine weiteren Kandidaten.",
    low: "unter 40 %",
    mid: "40 % ≤ p < 80 %",
    high: "ab 80 %",
  },
} satisfies Record<LanguageCode, typeof pl>;

function valid(candidate: Candidate): boolean {
  return typeof candidate?.token === "string" && Number.isFinite(candidate.probability)
    && candidate.probability >= 0 && candidate.probability <= 1;
}

export function measuredTokens(result: AnalysisResult | null): Tokens {
  const values = result?.analysis?.logit_lens?.token_probabilities;
  return result?.status === "completed" && Array.isArray(values) && values.every(valid) ? values : [];
}

function visible(token: string): string {
  return token.replaceAll(" ", "·").replaceAll("\n", "↵").replaceAll("\r", "␍").replaceAll("\t", "⇥") || "∅";
}

function color(probability: number) {
  if (probability < 0.4) return "bg-amber-400/15 text-amber-200";
  if (probability < 0.8) return "bg-sky-400/15 text-sky-200";
  return "bg-emerald-400/15 text-emerald-200";
}

function CandidateRow({ item, percent }: Readonly<{ item: Candidate; percent: Intl.NumberFormat }>) {
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(2rem,30%)_5rem] items-center gap-2 font-mono">
      <bdi className="[overflow-wrap:anywhere]">{visible(item.token)}</bdi>
      <div aria-hidden className="h-1.5 overflow-hidden rounded-full bg-white/10">
        <div className="h-full rounded-full bg-emerald-400" style={{ width: `${item.probability * 100}%` }} />
      </div>
      <span className="text-right">{percent.format(item.probability)}</span>
    </div>
  );
}

function TokenDetails({ tokens, index, percent }: Readonly<{
  tokens: Tokens; index: number; percent: Intl.NumberFormat;
}>) {
  const t = labels[useLanguage().language];
  const chosen = tokens[index];
  const alternatives = (Array.isArray(chosen.alternatives) ? chosen.alternatives : [])
    .filter((option) => valid(option) && option.token !== chosen.token)
    .sort((a, b) => b.probability - a.probability);
  return (
    <div aria-live="polite" className="mt-4 space-y-2 rounded-xl border border-emerald-400/25 bg-emerald-400/5 p-3 text-sm text-theme-primary">
      <p className="text-xs text-theme-muted">{t.selected} · {index + 1}/{tokens.length}</p>
      <CandidateRow item={chosen} percent={percent} />
      <p className="border-t border-white/10 pt-2 text-xs text-theme-muted">{t.alternatives}</p>
      {alternatives.length === 0 && <p className="text-theme-muted">{t.missingAlternatives}</p>}
      {alternatives.map((item) => <CandidateRow item={item} key={item.token + item.probability} percent={percent} />)}
    </div>
  );
}

function TokenPicker({ tokens, inline = false }: Readonly<{ tokens: Tokens; inline?: boolean }>) {
  const { language } = useLanguage();
  const [picked, setPicked] = useState<{ list: Tokens; index: number } | null>(null);
  const selected = picked?.list === tokens ? picked.index : null;
  const percent = new Intl.NumberFormat(language, { style: "percent", maximumFractionDigits: 2 });
  return (
    <div>
      <div className={inline ? "whitespace-pre-wrap [overflow-wrap:anywhere]" : "flex max-h-80 flex-wrap gap-1 overflow-y-auto p-1"}>
        {tokens.map((item, index) => {
          const label = `#${index + 1} · ${visible(item.token)} · ${percent.format(item.probability)}`;
          const spacing = inline
            ? "inline cursor-pointer whitespace-break-spaces align-baseline hover:bg-emerald-400/20"
            : `min-h-10 min-w-8 px-1.5 font-mono text-sm ${color(item.probability)}`;
          return (
            <button type="button" key={label} title={label} aria-label={label} aria-pressed={index === selected}
              className={`max-w-full rounded [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-emerald-300 aria-pressed:bg-emerald-400/30 aria-pressed:ring-1 aria-pressed:ring-emerald-300 ${spacing}`}
              onClick={() => setPicked(index === selected ? null : { list: tokens, index })}>
              {inline ? item.token : visible(item.token)}
            </button>
          );
        })}
      </div>
      {selected !== null && <TokenDetails index={selected} tokens={tokens} percent={percent} />}
    </div>
  );
}

export function IntrospectionAnswer({ result }: Props) {
  const response = result?.analysis?.response ?? "";
  const measured = result?.analysis?.logit_lens?.token_probabilities;
  const status = result?.status;
  const tokens = useMemo(() => {
    if (status !== "completed" || !Array.isArray(measured) || !measured.every(valid)) return [];
    return measured.filter((item) => !item.special_token);
  }, [status, measured]);
  if (!tokens.length || tokens.map((item) => item.token).join("") !== response) {
    return <div className="whitespace-pre-wrap [overflow-wrap:anywhere]">{response}</div>;
  }
  return <TokenPicker tokens={tokens} inline />;
}

function emptyMessage(result: AnalysisResult | null, t: typeof pl) {
  if (!result) return t.empty;
  return result.status === "running" ? t.pending : t.missing;
}

export function IntrospectionTokens({ result }: Props) {
  const t = labels[useLanguage().language];
  const tokens = measuredTokens(result);
  const stats = result?.analysis?.stream_profile;
  const count = stats?.token_count_source === "upstream" ? stats.completion_tokens : null;
  const l = useIntrospectionLabels();
  return (
    <Panel title={t.title} description={tokens.length ? t.hint : emptyMessage(result, t)} className="min-w-0">
      {tokens.length > 0 && (
        <>
          <p className="mb-3 text-sm text-theme-secondary">
            {l.measured} <strong>{tokens.length}</strong>
            {Number.isFinite(count) && <> · {l.reported} <strong>{count}</strong></>}
          </p>
          <div className="mb-3 flex flex-wrap gap-2 text-xs">
            <span className={`rounded px-2 py-1 ${color(0)}`}>{t.low}</span>
            <span className={`rounded px-2 py-1 ${color(0.5)}`}>{t.mid}</span>
            <span className={`rounded px-2 py-1 ${color(1)}`}>{t.high}</span>
          </div>
          {tokens.filter((item) => !item.special_token).map((item) => item.token).join("") !== result?.analysis?.response &&
            <p className="mb-3 text-sm text-amber-300">{t.mismatch}</p>}
          <TokenPicker tokens={tokens} />
        </>
      )}
    </Panel>
  );
}
