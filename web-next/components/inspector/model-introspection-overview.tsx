"use client";

import { memo, useEffect, useRef, useState } from "react";
import {
  Activity, ArrowRight, BookOpen, Braces, Check, ChevronRight, CircleCheck,
  Copy, Layers, Loader2, LockKeyhole, MessageSquare, Play, RefreshCcw,
  Search, Square, Stethoscope, Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import type { AnalysisResult, IntrospectionSnapshot } from "./model-introspection-dashboard-types";
import { useIntrospectionLabels } from "./model-introspection-labels";
import { useModelIntrospectionMechanism } from "./model-introspection-mechanism";
import { IntrospectionAnswer } from "./model-introspection-tokens";

const tabs = [
  ["analysis", Search], ["timeline", Activity], ["tokens", Braces],
  ["inside", Layers], ["sources", BookOpen], ["diagnostics", Stethoscope],
] as const;
export type InspectorTab = typeof tabs[number][0];
type Navigation = { tab: InspectorTab; select: (tab: InspectorTab) => void };
type Labels = ReturnType<typeof useIntrospectionLabels>;
type Data = { snapshot: IntrospectionSnapshot | null; result: AnalysisResult | null };
const card = "console-panel min-w-0 rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-4 sm:p-5";
const title = "text-base font-semibold leading-tight sm:text-lg";
const accent = "text-[var(--accent-emerald,#43eac0)]";

export function IntrospectionHeader({ tab, select, snapshot, result, refresh, loading, busy }: Readonly<Navigation & Data & {
  refresh: () => void; loading: boolean; busy: boolean;
}>) {
  const { t } = useLanguage();
  const l = useIntrospectionLabels();
  const nav = useRef<HTMLElement>(null);
  const previous = useRef(tab);
  useEffect(() => {
    if (previous.current === tab) return;
    previous.current = tab;
    const active = nav.current?.querySelector<HTMLButtonElement>('[aria-pressed="true"]');
    active?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [tab]);
  const runtime = result?.analysis ?? snapshot?.runtime;
  const level = result?.analysis?.introspection_level ?? snapshot?.introspection_level ?? snapshot?.summary?.introspection_level;
  return <>
    <header className="flex items-center justify-between gap-2">
      <div className="min-w-0">
        <p className={cn("font-mono text-[11px] font-semibold uppercase tracking-[.34em]", accent)}>{"// "}{l.inspector}</p>
        <h1 className="mt-1 text-[clamp(1.25rem,5.7vw,2rem)] font-semibold leading-tight tracking-tight">{t("inspector.modelIntrospection.page.title")}</h1>
        {runtime && <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs sm:text-sm">
          <span className="flex min-w-0 items-center gap-2 font-mono font-semibold [overflow-wrap:anywhere]">
            <span className={cn("size-2.5 shrink-0 rounded-full", snapshot?.runtime_drift?.drift_detected ? "bg-amber-400" : "bg-emerald-400")} />
            {runtime.model}
          </span>
          <span className="border-l border-[var(--ui-border)] pl-3 first-letter:uppercase">{runtime.provider}</span>
          {level && <button className="rounded-full border border-cyan-400/40 bg-cyan-500/10 px-3 py-1 font-medium text-cyan-400" onClick={() => select("diagnostics")}>{l[level]}</button>}
        </div>}
      </div>
      <Button variant="outline" aria-label={l.refresh} disabled={loading || busy} onClick={refresh} className="min-h-10 shrink-0 px-3">
        <RefreshCcw className={cn("size-4", loading && "motion-safe:animate-spin")} /><span className="hidden sm:inline">{l.refresh}</span>
      </Button>
    </header>
    {snapshot?.runtime_drift?.drift_detected && <p role="alert" className="text-sm text-amber-400">{l.drift}</p>}
    <div className="flex items-center border-b border-[var(--ui-border)]">
      <nav ref={nav} aria-label={l.navigation} className="flex min-w-0 flex-1 overflow-x-auto [scrollbar-width:none]">
        {tabs.map(([key, Icon]) => <button key={key} type="button" aria-pressed={tab === key}
          onClick={() => select(key)}
          className={cn("flex min-h-11 shrink-0 items-center gap-2 border-b-[3px] px-3 text-sm font-medium transition hover:bg-white/5 sm:px-4",
            tab === key ? "border-emerald-400" : "border-transparent text-[var(--ui-muted)]")}>
          <Icon className={cn("hidden size-4 md:block", tab === key && accent)} />{l[key]}
        </button>)}
      </nav>
      <button type="button" aria-label={l.more} className="grid size-10 shrink-0 place-items-center lg:hidden"
        onClick={() => {
          const el = nav.current;
          if (el) el.scrollTo({ left: el.scrollLeft + el.clientWidth >= el.scrollWidth - 1 ? 0 : el.scrollLeft + el.clientWidth * .75 });
        }}><ChevronRight className="size-5" /></button>
    </div>
  </>;
}

const Orb = memo(function Orb({ busy, idle }: Readonly<{ busy: boolean; idle: boolean }>) {
  return <svg viewBox="-54 -54 108 108" aria-hidden="true"
    className={cn("size-20 shrink-0 rounded-full bg-emerald-400/5 text-emerald-300 drop-shadow-[0_0_8px_#00f9bf66] sm:size-24",
      busy && "motion-safe:animate-[spin_7s_linear_infinite]", idle && "opacity-50")}>
    <g fill="none" stroke="currentColor">
      {Array.from({ length: 44 }, (_, i) => <ellipse key={i} rx="48" ry={10 + i * .86}
        transform={`rotate(${i * 3.8 - 52})`} strokeWidth=".8" strokeDasharray={`1 ${1 + (i % 5) * .5}`} opacity={.35 + i / 80} />)}
      {Array.from({ length: 14 }, (_, i) => <path key={i}
        d={`M-49 ${i - 10} C -16 ${58 - i * 2}, 10 ${-69 + i}, 49 ${i - 4}`}
        strokeDasharray=".75 1.4" strokeWidth=".85" opacity=".85" />)}
    </g>
  </svg>;
});

function statusText(result: AnalysisResult | null, busy: boolean, enabled: boolean, l: Labels) {
  if (busy) return l.busy;
  if (result?.cancelled || result?.analysis?.error_code === "cancelled") return l.cancelled;
  if (result?.status === "completed") return l.done;
  if (result?.status === "skipped") return l.skipped;
  if (result) return l.failed;
  return enabled ? l.idle : l.off;
}

function Metrics({ result, busy, enabled, ready, loading, error }: Readonly<Pick<Data, "result"> & {busy: boolean; enabled: boolean; ready: boolean; loading: boolean; error: string | null}>) {
  const { language } = useLanguage();
  const l = useIntrospectionLabels();
  const run = result?.analysis;
  const stats = run?.stream_profile;
  let state = statusText(result, busy, enabled, l);
  if (!result && !busy && !ready) state = loading ? l.checking : l.unavailable;
  if (!result && !busy && error) state = l.failed;
  function format(value: number | null | undefined, digits: number, unit = "") {
    if (value == null || !Number.isFinite(value)) return "—";
    return value.toLocaleString(language, { minimumFractionDigits: digits, maximumFractionDigits: digits }) + unit;
  }
  const metrics = [
    [l.time, format(run ? run.elapsed_ms / 1000 : null, 2, " s")],
    [l.tokens, format(stats?.completion_tokens, 0)],
    [l.speed, format(stats?.tokens_per_second, 1, " t/s")],
    [l.first, format(stats?.first_token_ms, 0, " ms")],
  ];
  return <section aria-label={l.status} className={cn(card, "row-span-2 flex items-center gap-4 lg:col-start-2 lg:row-start-1 lg:flex-col lg:gap-2")}>
    <h2 className={cn(title, "hidden self-start lg:block")}>{l.status}</h2>
    <Orb busy={busy} idle={!result && !busy} />
    <div className="min-w-0 flex-1 border-l border-[var(--ui-border)] pl-4 lg:w-full lg:border-none lg:pl-0">
      <p role="status" className={cn("flex items-center gap-2 text-sm font-semibold lg:justify-center", result?.status === "completed" ? accent : "")}>
        {busy && <Loader2 className="size-4 animate-spin" />}
        {!busy && result?.status === "completed" && <CircleCheck className="size-4" />}
        {state}
      </p>
      <dl className="mt-2 grid grid-cols-2 gap-2">
        {metrics.map(([label, value]) => <div key={label} className="min-w-0 rounded-lg border-[var(--ui-border)] lg:border lg:bg-white/[.025] lg:px-3 lg:py-2">
          <dt className="text-xs text-[var(--ui-muted)]">{label}</dt>
          <dd className={cn("break-words font-mono text-sm font-semibold sm:text-lg", value !== "—" && accent)}>{value}</dd>
        </div>)}
      </dl>
    </div>
  </section>;
}

function Features({snapshot, result, select}: Readonly<Data & Pick<Navigation, "select">>) {
  const l = useIntrospectionLabels();
  const level = result?.analysis?.introspection_level ?? snapshot?.introspection_level ?? snapshot?.summary?.introspection_level;
  const measured = !!result?.analysis?.logit_lens?.token_probabilities?.length;
  const checked = result?.status === "completed";
  const layer = result?.analysis?.analysis_capabilities?.hidden_state;
  const tokenAvailable = measured;
  const tokenState = snapshot?.capabilities?.token_probabilities === "unavailable" ? l.unavailable : checked ? l.unknown : l.conditional;
  const layerState = level === "lite" ? l.locked : l.unavailable;
  const rows = [
    [l.response, result?.analysis?.response ? l.available : l.check],
    [l.probabilities, tokenAvailable ? l.available : tokenState],
    [l.layers, layer?.availability_class === "native_ok" ? l.available : level === "full" ? l.conditional : layerState],
  ];
  return <button onClick={() => select("diagnostics")} className={cn(card, "w-full text-left transition hover:border-emerald-400/50")}>
    <span className={cn(title, "flex items-center justify-between gap-2")}><span>{l.features}</span><ChevronRight className="size-4" /></span>
    <span className="mt-3 hidden space-y-2 lg:block">
      {rows.map(([name, value]) => <span key={name} className="flex items-center gap-2 text-sm">
        {value === l.available && <Check className="size-4 text-emerald-400" />}
        {(value === l.unavailable || value === l.locked) && <LockKeyhole className="size-4" />}
        {name}<span className="ml-auto text-right text-xs text-[var(--ui-muted)]">{value}</span>
      </span>)}
    </span>
  </button>;
}

function Answer({result, prompt, select, busy}: Readonly<Pick<Data,"result"> & Pick<Navigation,"select"> & {prompt: string; busy: boolean}>) {
  const l = useIntrospectionLabels();
  const [copy, setCopy] = useState<"copied"|"copyFailed"|null>(null);
  const run = result?.analysis;
  const hasSources = run?.rag_focus?.source === "runtime_trace" && !!run.rag_focus.evidence_edges?.length;
  async function copyAnswer() {
    try {
      await navigator.clipboard.writeText(run?.response ?? "");
      setCopy("copied");
    } catch {
      setCopy("copyFailed");
    }
  }
  return <section className={cn(card, "flex flex-col gap-3 lg:col-start-1 lg:row-span-2 lg:row-start-2")}>
    <div className="flex items-center justify-between gap-2">
      <h2 className={title}>{l.answer}</h2>
      {run?.response && <Button variant="outline" icon aria-label={l.copy} onClick={copyAnswer}><Copy className="size-4" /></Button>}
    </div>
    {copy && <p role="status" className="text-sm">{l[copy]}</p>}
    {run && run.prompt !== prompt && <details className="text-sm [overflow-wrap:anywhere]"><summary>{l.previous}</summary>{run.prompt}</details>}
    {result?.status === "failed" && run?.response && <p className="text-amber-400">{l.partial}</p>}
    {run?.response ? <>
      <div className="flex-1 whitespace-pre-wrap text-[1.05rem] leading-relaxed [overflow-wrap:anywhere] sm:text-lg">
        <IntrospectionAnswer result={result} />
      </div>
      {result?.status === "completed" && !busy && <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ui-border)] pt-3 text-sm">
        <button className="text-left text-[var(--ui-muted)]" onClick={() => select("sources")}>{hasSources ? l.withSources : l.noSources}</button>
        <button className={cn("flex items-center gap-2", accent)} onClick={() => select("tokens")}>{l.tokenLink}<ArrowRight className="size-4" /></button>
      </div>}
    </> : <p className="text-sm text-[var(--ui-muted)]">{busy ? l.waiting : result ? l.noAnswer : l.empty}</p>}
  </section>;
}

function skipMessage(reason: string | undefined, l: Labels, disabled: string) {
  if (reason === "traffic_control_degraded_mode") return l.degraded;
  if (reason === "model_drift_detected") return l.drift;
  if (reason === "live_analysis_disabled") return disabled;
  return l.skipReason;
}

function Progress({result, select}: Readonly<Pick<Data,"result"> & Pick<Navigation,"select">>) {
  const l = useIntrospectionLabels();
  const run = result?.analysis;
  const done = new Set(run?.timeline.filter(step => step.status === "done").map(step => step.id));
  const steps = [
    {label:l.question, ready:done.has("request_ready")},
    {label:l.connection, ready:done.has("stream_opened")},
    {label:l.generate, ready:done.has("first_chunk") || Boolean(run?.response)},
    {label:l.response, ready:result?.status === "completed" && Boolean(run?.response)},
  ];
  return <button className={cn(card, "col-span-full w-full text-left hover:border-emerald-400/50")} onClick={() => select("timeline")}>
    <span className={cn(title, "flex items-center justify-between")}>{l.progress}
      <span className={cn("flex items-center gap-1 text-sm", accent)}><span className="hidden sm:inline">{l.details}</span><ChevronRight className="size-4" /></span>
    </span>
    <span className="mt-4 hidden grid-cols-4 lg:grid">
      {steps.map(({label,ready},i) => <span key={label} className="relative grid justify-items-center gap-2 text-sm">
        {i > 0 && <span className={cn("absolute right-1/2 top-1.5 h-px w-full",ready && steps[i-1].ready ? "bg-emerald-400" : "bg-[var(--ui-border)]")} />}
        <span className={cn("z-10 size-3 rounded-full",ready ? "bg-emerald-300 shadow-[0_0_14px_#00f9bf88]" : "bg-slate-600")} />{label}
      </span>)}
    </span>
  </button>;
}

type OverviewProps = Data & Pick<Navigation,"select"> & {
  busy: boolean;
  ready: boolean;
  loading: boolean;
  prompt: string;
  error: string | null;
  onPrompt: (value: string) => void;
  run: () => void;
  cancel: () => void;
  clear: () => void;
};

export function Overview(props: Readonly<OverviewProps>) {
  const { snapshot, result, select, busy, ready, prompt, onPrompt, run, cancel, clear, error } = props;
  const l = useIntrospectionLabels();
  const { t } = useLanguage();
  const { enabled, setEnabled } = useModelIntrospectionMechanism();
  const disabled = t("inspector.modelIntrospection.dashboard.analysis.disabled");
  const invalid = !enabled || busy || !ready || !prompt.trim() || Array.from(prompt).length > 50000;
  return <div className="grid min-w-0 gap-3 sm:gap-4 lg:grid-cols-[minmax(0,1.58fr)_minmax(300px,1fr)]">
    <section className={cn(card, "flex flex-col gap-3 lg:col-start-1 lg:row-start-1")}>
      <div className="flex items-center justify-between gap-2">
        <label className={cn(title, "flex items-center gap-2")} htmlFor="model-introspection-prompt"><MessageSquare className="size-4 lg:hidden" />{l.question}</label>
        <Switch disabled={busy} checked={enabled} onCheckedChange={setEnabled} aria-label={t("inspector.modelIntrospection.mechanism.toggleAria")} className={enabled ? "xl:hidden" : ""} />
      </div>
      <textarea id="model-introspection-prompt" value={prompt} maxLength={50000} disabled={busy}
        onChange={event => onPrompt(event.target.value)}
        onKeyDown={event => { if (!invalid && event.key === "Enter" && (event.ctrlKey || event.metaKey)) { event.preventDefault(); run(); } }}
        placeholder={t("inspector.modelIntrospection.dashboard.analysis.promptPlaceholder")}
        className="min-h-20 flex-1 resize-y rounded-lg border border-[var(--ui-border)] bg-[var(--bg-base,#030917)] p-3 font-mono text-base outline-none focus:border-emerald-400 lg:min-h-28" />
      <div className="flex flex-wrap items-center gap-2 [&>button]:min-h-10 [&>button]:gap-1.5 [&>button]:rounded-xl [&>button]:px-2 [&>button]:text-xs sm:[&>button]:px-4 sm:[&>button]:text-sm">
        <Button disabled={invalid} onClick={run}><Play className="size-4" />{l.run}</Button>
        <Button disabled={!busy} variant={busy ? "danger" : "secondary"} onClick={cancel}><Square className="size-4" />{l.stop}</Button>
        <Button disabled={busy} variant="outline" onClick={clear}><Trash2 className="size-4" />{l.clear}</Button>
      </div>
      {!enabled && <p className="text-sm">{disabled}</p>}
      {error && <p role="alert" className="text-sm text-amber-400 [overflow-wrap:anywhere]">{error}</p>}
      {result?.status === "skipped" && <p role="status" className="text-sm text-amber-400">{skipMessage(result.skipped_reason,l,disabled)}</p>}
    </section>
    <Metrics result={result} busy={busy} enabled={enabled} ready={ready} loading={props.loading} error={error} />
    <Answer key={result?.analysis?.process?.request_id ?? result?.analysis?.prompt ?? ""} result={result} prompt={prompt} busy={busy} select={select} />
    <Features snapshot={snapshot} result={result} select={select} />
    <Progress result={result} select={select} />
  </div>;
}

export function RuntimeInfo({ snapshot }: Readonly<{snapshot: IntrospectionSnapshot}>) {
  const l = useIntrospectionLabels();
  const probe = snapshot.probe;
  const status = probe?.status;
  const items = [
    [l.profile, probe?.profile ?? "—"],
    [l.probe, probe ? probe.enabled ? l.enabled : l.disabled : "—"],
    [l.endpoint, probe ? probe.endpoint_configured ? l.configured : l.unavailable : "—"],
    [l.packages, `${snapshot.available_packages.length} / ${snapshot.available_packages.length + snapshot.missing_packages.length}`],
    [l.probabilities, snapshot.capabilities?.token_probabilities === "unavailable" ? l.unavailable : l.conditional],
    [l.layers, probe?.healthy ? l.conditional : l.unavailable],
  ];
  return <section className={card}>
    <h2 className={title}>{l.features}</h2>
    <dl className="my-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {items.map(([name,value]) => <div key={name}><dt className="text-sm text-[var(--ui-muted)]">{name}</dt><dd>{value}</dd></div>)}
    </dl>
    {status && <p className="text-sm">{status === "unsupported_runtime" ? l.unsupported : status === "model_not_whitelisted" ? l.blocked : status}</p>}
    {snapshot.missing_packages.length > 0 && <p className="mt-2 text-sm text-[var(--ui-muted)]">{l.unavailable} · {snapshot.missing_packages.join(", ")}</p>}
  </section>;
}
