import Link from "next/link";
import { useState } from "react";
import {
  type Configuration,
  type Audit,
  useLabels,
  results,
} from "./flow-data";
import { Notice, Field } from "./shared";
import { useFlowQuery } from "./use-flow-query";

export function FlowConfiguration({ version }: { version: number }) {
  const { t, time } = useLabels();
  const { data, error, stamp } = useFlowQuery<Configuration>(
    "/api/v1/workflow/configuration",
    version,
  );
  const runtime = data?.active_runtime;
  const settings = data?.settings;
  return (
    <>
      <Notice error={error} stamp={stamp} loading={!data} />
      {data && (
        <>
          {data.warnings.map((value) => (
            <p className="notice" role="status" key={value}>
              {t(value)}
            </p>
          ))}
          <div className="cards">
            <section className="panel console-panel">
              <h2>{t("active")}</h2>
              {runtime ? (
                <dl>
                  <Field label={t("provider")} value={runtime.provider} />
                  <Field label={t("model")} value={runtime.model} />
                  <Field label={t("runtime")} value={runtime.runtime_id} />
                </dl>
              ) : (
                <Notice error="unavailable" />
              )}
              <Link className="action" href="/models">
                {t("models")}
              </Link>
            </section>
            <section className="panel console-panel">
              <h2>{t("settings")}</h2>
              {settings ? (
                <>
                  <dl>
                    <Field label={t("mode")} value={settings.ai_mode} />
                    <Field label={t("provider")} value={settings.provider} />
                    <Field
                      label={t("source")}
                      value={settings.provider_source}
                    />
                  </dl>
                  {settings.provider_source === "HYBRID_CLOUD_PROVIDER" && (
                    <p>{t("cloud")}</p>
                  )}
                </>
              ) : (
                <Notice error="unavailable" />
              )}
              <Link className="action" href="/config">
                {t("config")}
              </Link>
            </section>
            <section className="panel console-panel">
              <h2>{t("services")}</h2>
              {data.section_errors.includes("services") ? (
                <Notice error="unavailable" />
              ) : (
                !data.services.length && <p>{t("noServices")}</p>
              )}
              <dl>
                {data.services.map((s) => (
                  <Field key={s.id} label={s.name} value={t(s.status)} />
                ))}
              </dl>
            </section>
            <section className="panel console-panel">
              <h2>{t("scope")}</h2>
              <p>{t("scopeInfo")}</p>
              <p>
                {t("lastRead")} {time(data.as_of, false, true)}
              </p>
            </section>
          </div>
        </>
      )}
    </>
  );
}
type Entry = Audit["entries"][number];
const entryKey = (e: Entry) =>
  JSON.stringify([e.operation_id, e.timestamp, e.operation_type]);
function operation(value: string, t: (k: string) => string) {
  return ["plan", "apply", "rollback"].includes(value) ? t(value) : value;
}
function outcome(value: string, t: (k: string) => string) {
  return results.includes(value) ? t(value) : t("unknown") + " · " + value;
}
function ChangeDetails({ entry, back }: { entry: Entry; back: () => void }) {
  const { t, time, number } = useLabels();
  const { changes_count, dry_run, confirm_restart } = entry.params;
  return (
    <section className="panel console-panel">
      <button className="action narrow" type="button" onClick={back}>
        {t("back")}
      </button>
      <h2>{operation(entry.operation_type, t)}</h2>
      <dl>
        <Field label={t("result")} value={outcome(entry.result, t)} />
        <Field
          label={t("timestamp")}
          value={time(entry.timestamp, true, true)}
        />
        <Field
          label={t("actor")}
          value={
            entry.triggered_by === "unknown" ? t("unknown") : entry.triggered_by
          }
        />
        <Field label={t("resource")} value={entry.resource_id} />
        <Field label={t("reason")} value={entry.reason_code} />
        <Field label={t("operation")} value={entry.operation_id} />
        {entry.duration_ms != null && (
          <Field
            label={t("duration")}
            value={number(entry.duration_ms) + " ms"}
          />
        )}
        {changes_count != null && (
          <Field label={t("count")} value={number(changes_count)} />
        )}
        {dry_run != null && (
          <Field label={t("dryRun")} value={t(dry_run ? "yes" : "no")} />
        )}
        {confirm_restart != null && (
          <Field
            label={t("restart")}
            value={t(confirm_restart ? "yes" : "no")}
          />
        )}
      </dl>
    </section>
  );
}
export function ChangeHistory({ version }: { version: number }) {
  const { t, time, number } = useLabels();
  const [page, setPage] = useState(1);
  const [result, setResult] = useState("");
  const [selected, select] = useState("");
  const path =
    "/api/v1/workflow/control/audit?resource_type=config&view=summary&page_size=15&page=" +
    page +
    (result ? "&result=" + result : "");
  const { data, error, stamp } = useFlowQuery<Audit>(path, version);
  const entry = data?.entries.find((e) => entryKey(e) === selected);
  function go(n: number) {
    setPage(n);
    select("");
  }
  return (
    <>
      <p className="hint">{t("retention")}</p>
      <div className="cards history" data-open={!!entry}>
        <section className="panel console-panel">
          <div className="line">
            <h2>{t("changes")}</h2>
            <select
              aria-label={t("result")}
              value={result}
              onChange={(e) => {
                setResult(e.target.value);
                go(1);
              }}
            >
              <option value="">{t("allResults")}</option>
              {results.map((r) => (
                <option key={r} value={r}>
                  {t(r)}
                </option>
              ))}
            </select>
          </div>
          <Notice error={error} stamp={stamp} loading={!data} />
          {data && !data.entries.length && <p>{t("emptyAudit")}</p>}
          {data?.entries.map((e) => (
            <button
              type="button"
              key={entryKey(e)}
              className="row"
              aria-pressed={e === entry}
              onClick={() => select(entryKey(e))}
            >
              <strong>
                {operation(e.operation_type, t)} · {e.resource_id}
              </strong>
              <span className="line">
                <time>{time(e.timestamp, false, true)}</time>
                {outcome(e.result, t)}
              </span>
            </button>
          ))}
          {data && (
            <div className="line">
              <button
                className="action"
                type="button"
                disabled={page === 1}
                onClick={() => go(page - 1)}
              >
                {t("previous")}
              </button>
              {number(page)} /{" "}
              {number(
                Math.max(page, Math.ceil(data.total_count / data.page_size)),
              )}
              <button
                className="action"
                type="button"
                disabled={page * data.page_size >= data.total_count}
                onClick={() => go(page + 1)}
              >
                {t("next")}
              </button>
            </div>
          )}
        </section>
        {entry && <ChangeDetails entry={entry} back={() => select("")} />}
      </div>
    </>
  );
}
