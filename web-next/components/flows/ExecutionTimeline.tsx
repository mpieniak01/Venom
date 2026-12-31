import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  CircleCheck,
  CircleX,
  Clock3,
  Cpu,
  Info,
  ListTree,
  Square,
} from "lucide-react";
import {
  type Detail,
  type Step,
  isActive,
  stepInfo,
  stepKey,
  useLabels,
} from "./flow-data";
import { Badge, Field } from "./shared";

function Inspector({ id }: { id: string }) {
  const { t } = useLabels();
  return (
    <Link
      className="action inspect"
      href={"/inspector?request_id=" + id}
      prefetch={false}
    >
      <ListTree size={16} />
      {t("inspector")}
    </Link>
  );
}
function AbortTaskDialog({
  task,
  close,
  confirm,
}: {
  task: Detail;
  close: () => void;
  confirm: () => void;
}) {
  const { t } = useLabels();
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog ref={ref} onCancel={close} aria-labelledby="abort-title">
      <h2 id="abort-title">{t("question")}</h2>
      <p>{task.title}</p>
      <code>{task.request_id}</code>
      {task.task_id !== task.request_id && <code>{task.task_id}</code>}
      <div className="line">
        <button className="action" type="button" onClick={close}>
          {t("back")}
        </button>
        <button className="action danger" type="button" onClick={confirm}>
          {t("abort")}
        </button>
      </div>
    </dialog>
  );
}
function AbortTask({ task, abort }: { task: Detail; abort: () => void }) {
  const { t } = useLabels();
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        className="action danger"
        type="button"
        onClick={() => setOpen(true)}
      >
        <Square size={14} />
        {t("abort")}
      </button>
      {open && (
        <AbortTaskDialog
          task={task}
          close={() => setOpen(false)}
          confirm={abort}
        />
      )}
    </>
  );
}

type Props = { task: Detail; step?: Step };
export function ExecutionTimeline({
  task,
  step,
  pick,
  abort,
  ready,
  version,
}: {
  pick: (step: Step) => void;
  abort: () => void;
  ready: boolean;
  version: number;
} & Props) {
  const { t, time, number, steps } = useLabels();
  const { display_status: status, request_id: id } = task;
  const error = [task.error_stage, task.error_code, task.error_message]
    .filter(Boolean)
    .join(" · ");
  return (
    <section
      className="panel console-panel timeline"
      aria-label={t("timeline")}
    >
      <header>
        <div className="line">
          <h2>{task.title || "#" + id.slice(0, 8)}</h2>
          <Badge status={status} />
        </div>
        <div className="meta">
          <code title={id}>#{id.slice(0, 8)}</code>
          <Clock3 size={14} />
          {t("start")} {time(task.created_at, false, true)}
          {task.duration_seconds != null && (
            <span>{number(task.duration_seconds)} s</span>
          )}
        </div>
      </header>
      <div className="scroll path">
        <div className="line caption">
          {t("timeline")}
          <span>{steps(task.steps.length)}</span>
        </div>
        {error && <p className="notice">{error}</p>}
        {task.trace_stale && <p className="notice">{t("stale")}</p>}
        {!task.task_status && <p className="hint">{t("traceOnly")}</p>}
        {status === "CONFLICT" && (
          <p className="notice">
            {t("conflict")} {task.trace_status} / {task.task_status}
          </p>
        )}
        {isActive(status) && !task.can_abort && task.task_status && (
          <p className="hint">{t("blocked")}</p>
        )}
        {!task.steps.length && <p className="hint">{t("noSteps")}</p>}
        <ol>
          {task.steps.map((item) => {
            const { Icon, title } = stepInfo(item, t);
            const ok = item.status.toLowerCase() === "ok";
            return (
              <li key={stepKey(item)}>
                <button
                  type="button"
                  className="step"
                  aria-pressed={step === item}
                  onClick={() => pick(item)}
                >
                  <span className="icon">
                    <Icon size={18} />
                  </span>
                  <span>
                    <strong>{title}</strong>
                    <code>{item.component}</code>
                  </span>
                  <time dateTime={item.timestamp}>
                    {time(item.timestamp, true)}
                  </time>
                  {ok ? (
                    <CircleCheck aria-label={item.status} size={16} />
                  ) : (
                    <CircleX
                      className="problem"
                      aria-label={item.status}
                      size={16}
                    />
                  )}
                </button>
              </li>
            );
          })}
        </ol>
      </div>
      <footer>
        <span className="wide">
          <Info size={15} />
          {t("order")}
        </span>
        <div className="narrow">
          <Inspector id={id} />
        </div>
        {ready && task.can_abort && task.task_id && isActive(status) && (
          <AbortTask
            key={JSON.stringify([id, task.task_id, task.title, version])}
            task={task}
            abort={abort}
          />
        )}
      </footer>
    </section>
  );
}
export function StepDetails({ task, step }: Props) {
  const { t, time, number } = useLabels();
  const { Icon, title } = step
    ? stepInfo(step, t)
    : { Icon: Cpu, title: task.title };
  return (
    <section className="panel console-panel details" aria-label={t("details")}>
      <header className="line">
        <h2>{t(step ? "details" : "task")}</h2>
        {step && (
          <small>
            {number(step.index + 1)} / {number(task.steps.length)}
          </small>
        )}
      </header>
      <div className="scroll">
        {step && (
          <>
            <div className="line">
              <span className="icon">
                <Icon size={18} />
              </span>
              <b
                className={
                  step.status.toLowerCase() === "ok" ? "good" : "problem"
                }
              >
                {step.status.toUpperCase()}
              </b>
            </div>
            <h3>{title}</h3>
            {step.details && <p>{step.details}</p>}
            <dl>
              <Field label={t("component")} value={step.component} />
              <Field label={t("action")} value={step.action} />
              <Field
                label={t("timestamp")}
                value={time(step.timestamp, true, true)}
              />
            </dl>
          </>
        )}
        <div className="box">
          <h4 className="caption">
            <Cpu size={15} />
            {t("taskModel")}
          </h4>
          <dl>
            <Field label={t("provider")} value={task.llm_provider} />
            <Field label={t("model")} value={task.llm_model} />
            {task.llm_runtime_id && (
              <Field label={t("runtime")} value={task.llm_runtime_id} />
            )}
          </dl>
        </div>
      </div>
      <footer>
        <Inspector id={task.request_id} />
      </footer>
    </section>
  );
}
