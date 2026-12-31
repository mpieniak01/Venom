"use client";

import {
  Activity,
  ArrowLeft,
  History,
  RefreshCw,
  SlidersHorizontal,
} from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { apiFetch } from "@/lib/api-client";
import { readError, useFlowQuery } from "./use-flow-query";
import {
  defaultStep,
  isActive,
  isUuid,
  localDay,
  parseRoute,
  preferred,
  stepKey,
  useLabels,
  type Detail,
  type ListPage,
  type Status,
  type Tab,
} from "./flow-data";
import { ExecutionTimeline, StepDetails } from "./ExecutionTimeline";
import { ExecutionList, Counters } from "./ExecutionList";
import { FlowConfiguration, ChangeHistory } from "./FlowConfiguration";
import { Notice } from "./shared";

const tabs = [
  ["executions", Activity],
  ["configuration", SlidersHorizontal],
  ["changes", History],
] as const;
const executions = "/api/v1/workflow/executions";
const interval = (d: Detail) =>
  isActive(d.display_status) || d.display_status === "CONFLICT" || d.trace_stale
    ? 2000
    : 0;
const mobile = "(max-width: 740px)";
function subscribe(callback: () => void) {
  window.addEventListener("popstate", callback);
  window.addEventListener("flows:navigate", callback);
  return () => {
    window.removeEventListener("popstate", callback);
    window.removeEventListener("flows:navigate", callback);
  };
}
function navigate(
  tab: Tab,
  id?: string | null,
  step?: number,
  replace = false,
  identity?: string,
) {
  const params = new URLSearchParams({ tab });
  if (id) params.set("request_id", id);
  if (step) params.set("step", String(step));
  const state = {
    returnLevel: replace ? window.history.state?.returnLevel : !!id,
    flowLevel: step ? "step" : id ? "task" : "list",
    identity,
  };
  window.history[replace ? "replaceState" : "pushState"](
    state,
    "",
    "?" + params,
  );
  window.dispatchEvent(new Event("flows:navigate"));
}
function useFlowRoute() {
  const search = useSyncExternalStore(
    subscribe,
    () => window.location.search,
    () => null,
  );
  const route = parseRoute(search ?? "");
  return { ...route, hydrated: search !== null };
}
export function FlowsView() {
  const { t } = useLabels();
  const { tab, id, step, hydrated } = useFlowRoute();
  const [version, setVersion] = useState(0);
  const [today, setToday] = useState(true);
  const [status, setStatus] = useState<Status | "">("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [feedback, setFeedback] = useState<{ id: string; msg: string }>();
  const pending = useRef(new Set<string>());
  const root = useRef<HTMLDivElement>(null);
  const enabled = hydrated && tab === "executions";
  const params = new URLSearchParams(today ? localDay() : {});
  if (status) params.set("status", status);
  const path = executions + "?" + params;
  const list = useFlowQuery<ListPage>(
    enabled ? path : null,
    version,
    5000,
    query,
  );
  const invalid = id !== null && !isUuid(id);
  const detail = useFlowQuery<Detail>(
    enabled && id && !invalid && list.error !== "denied"
      ? executions + "/" + id
      : null,
    version,
    interval,
  );
  const task = detail.data?.request_id === id ? detail.data : undefined;
  const selected = step ? task?.steps[step - 1] : undefined;
  const identity = hydrated ? window.history.state?.identity : undefined;
  const matched =
    selected && (!identity || identity === stepKey(selected))
      ? selected
      : undefined;
  const current =
    matched ?? (task && !step ? defaultStep(task.steps) : undefined);
  const level =
    step && task && matched ? "step" : id !== null ? "task" : "list";
  const refresh = () => setVersion((v) => v + 1);
  async function abort(target: Detail) {
    const taskId = target.task_id;
    if (!target.can_abort || !taskId || pending.current.has(taskId)) return;
    pending.current.add(taskId);
    setFeedback({ id: target.request_id, msg: "aborting" });
    let msg = "unconfirmed";
    try {
      await apiFetch("/api/v1/queue/task/" + taskId + "/abort", {
        method: "POST",
        signal: AbortSignal.timeout(15000),
      });
    } catch (error) {
      if (readError(error) === "denied") msg = "denied";
    } finally {
      pending.current.delete(taskId);
      setFeedback({ id: target.request_id, msg });
      refresh();
    }
  }
  useEffect(() => {
    if (search.trim() === query) return;
    const timer = setTimeout(() => {
      setQuery(search.trim());
      if (tab === "executions") navigate(tab, null, undefined, true);
    }, 300);
    return () => clearTimeout(timer);
  }, [search, query, tab]);
  useEffect(() => {
    if (
      enabled &&
      id === null &&
      list.data &&
      !window.matchMedia(mobile).matches
    ) {
      const first = preferred(list.data.items);
      if (first) navigate("executions", first.request_id, undefined, true);
    }
  }, [list.data, id, enabled]);
  useEffect(() => {
    if (!enabled || !window.matchMedia(mobile).matches) return;
    const target =
      level === "list"
        ? ".row[aria-pressed=true], .search input"
        : level === "task"
          ? ".step[aria-pressed=true], .back"
          : ".back";
    const el = root.current?.querySelector<HTMLElement>(target);
    if (level !== "list") el?.focus({ preventScroll: true });
  }, [level, enabled]);
  // The console toolbar wraps when the sidebar or language changes.
  useEffect(() => {
    const grid = root.current?.querySelector<HTMLElement>(".workspace");
    if (!enabled || !grid) return;
    function resize() {
      if (!grid) return;
      const top = grid.getBoundingClientRect().top + window.scrollY;
      grid.style.setProperty("--workspace-top", top + "px");
    }
    const observer = new ResizeObserver(resize);
    for (const node of document.querySelectorAll(
      '[data-testid="console-top-bar"], .flows .flow-head, .flows .tabs, [data-console-main]',
    ))
      observer.observe(node);
    resize();
    return () => observer.disconnect();
  }, [enabled]);
  function clearSelection() {
    navigate("executions", null, undefined, true);
  }
  function back() {
    const button = root.current?.querySelector<HTMLElement>(
      level === "step" ? ".step[aria-pressed=true]" : ".row[aria-pressed=true]",
    );
    if (
      window.history.state?.flowLevel === level &&
      window.history.state?.returnLevel
    )
      window.history.back();
    else navigate("executions", level === "step" ? id : null, undefined, true);
    requestAnimationFrame(() => button?.focus({ preventScroll: true }));
  }
  const error = invalid
    ? "missing"
    : list.error === "denied"
      ? "denied"
      : detail.error;
  return (
    <div
      ref={root}
      className="flows console-screen"
      data-level={enabled ? level : "list"}
    >
      <div className="flow-head">
        <div>
          <div className="caption">
            {"// "}
            {t("console")}
          </div>
          <h1>{t("title")}</h1>
        </div>
        {enabled && (
          <Counters
            counts={list.data?.counts}
            status={status}
            onFilter={(s) => {
              setStatus(s);
              clearSelection();
            }}
          />
        )}
      </div>
      <div className="tabs">
        {tabs.map(([key, Icon]) => (
          <button
            type="button"
            key={key}
            aria-pressed={tab === key}
            onClick={() => {
              if (tab !== key) navigate(key);
            }}
          >
            <Icon size={16} />
            {t(key)}
          </button>
        ))}
        <button
          type="button"
          className="reload"
          aria-label={t("refresh")}
          title={t("refresh")}
          onClick={refresh}
        >
          <RefreshCw size={16} />
        </button>
      </div>
      {enabled && (
        <>
          {id !== null && (
            <div className="mobile-nav narrow">
              <button type="button" className="back" onClick={back}>
                <ArrowLeft size={16} />
                {t(level === "step" ? "timeline" : "list")}
              </button>
              <button type="button" aria-label={t("refresh")} onClick={refresh}>
                <RefreshCw size={16} />
              </button>
            </div>
          )}
          <div className="workspace">
            <ExecutionList
              version={version}
              page={list.data}
              error={list.error}
              stamp={list.stamp}
              today={today}
              setToday={(v) => {
                setToday(v);
                clearSelection();
              }}
              search={search}
              setSearch={setSearch}
              query={query}
              path={path}
              selected={id}
              select={(value) =>
                navigate(
                  tab,
                  value,
                  undefined,
                  !!id && !window.matchMedia(mobile).matches,
                )
              }
            />
            <div className="center">
              <Notice
                error={error}
                stamp={detail.stamp}
                loading={id !== null && !task}
              />
              {id === null && !list.error && list.data?.items.length === 0 && (
                <section className="panel console-panel placeholder">
                  <Activity size={32} />
                  <h2>{t("timeline")}</h2>
                  <p>{t("emptyGuide")}</p>
                  {(query || status || today) && (
                    <button
                      className="action"
                      type="button"
                      onClick={() => {
                        if (query || status) {
                          setSearch("");
                          setQuery("");
                          setStatus("");
                        } else setToday(false);
                      }}
                    >
                      {t(query || status ? "reset" : "showAll")}
                    </button>
                  )}
                </section>
              )}
              {step && task && !matched && <Notice error="stepMissing" />}
              {feedback &&
                feedback.id === id &&
                (detail.error || detail.version === version) &&
                (!task || isActive(task.display_status)) && (
                  <p role="status" className="notice">
                    {t(feedback.msg)}
                  </p>
                )}
              {task && (
                <ExecutionTimeline
                  key={task.request_id}
                  task={task}
                  step={current}
                  ready={
                    !error &&
                    !list.error &&
                    detail.version === version &&
                    list.version === version &&
                    feedback?.msg !== "aborting"
                  }
                  version={version}
                  abort={() => void abort(task)}
                  pick={(s) =>
                    navigate(tab, id, s.index + 1, !!step, stepKey(s))
                  }
                />
              )}
            </div>
            {task && <StepDetails task={task} step={current} />}
          </div>
        </>
      )}
      {hydrated && tab === "configuration" && (
        <FlowConfiguration version={version} />
      )}
      {hydrated && tab === "changes" && <ChangeHistory version={version} />}
    </div>
  );
}
