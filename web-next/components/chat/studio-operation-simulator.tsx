"use client";

import { useImperativeHandle, useRef, useState, type ReactNode, type Ref } from "react";
import { useLanguage } from "@/lib/i18n";
import {
  prepareStudioChatOperation, readOrUpdateSimulation, validSimulatedValue,
  type SimulatedOperation, type SimulatorAction, type SimulatorState, type StudioChatOperation,
} from "@/lib/studio-operation-simulator";

export type StudioOperationSimulatorHandle = {
  prepare: (proposal: StudioChatOperation) => Promise<boolean>;
};

type PanelNotice = Awaited<ReturnType<typeof prepareStudioChatOperation>>["notice"]
  | "unavailable" | "refreshed";

export function StudioOperationSimulator({ ref }: Readonly<{ ref?: Ref<StudioOperationSimulatorHandle> }>) {
  const [open, setOpen] = useState(false);
  const { t } = useLanguage();
  const [state, setState] = useState<SimulatorState | null>(null);
  const [value, setValue] = useState("22");
  const [loseReceipt, setLoseReceipt] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const [notice, setNotice] = useState<PanelNotice>(null);

  function showState(next: SimulatorState) {
    setState(next);
    if (next.operation) {
      setValue(String(next.operation.value));
      setLoseReceipt(next.operation.loseReceipt);
    }
  }

  async function run(work: () => Promise<boolean>): Promise<boolean> {
    if (pending.current) return false;
    pending.current = true;
    setBusy(true);
    setNotice(null);
    try {
      return await work();
    } catch {
      setNotice("unavailable");
      return false;
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  function apply(action?: SimulatorAction, announceRead = true) {
    return run(async () => {
      const result = await readOrUpdateSimulation(action);
      showState(result.state);
      const operation = result.state.operation;
      if (action && !result.changed) {
        const alreadyApplied = action.kind === "confirm"
          && operation?.id === action.expected.id
          && operation.revision === action.expected.revision
          && (operation.status === "confirmed" || operation.status === "receiptPending");
        setNotice(alreadyApplied ? "refreshed" : "stale");
      } else if (!action && announceRead) {
        setNotice("refreshed");
      }
      return result.changed;
    });
  }

  function prepare(proposal: StudioChatOperation) {
    setOpen(true);
    return run(async () => {
      // A failure after invalidating a review must not keep showing the old approval.
      setState(null);
      const result = await prepareStudioChatOperation(proposal);
      showState(result.state);
      if (result.notice === "clarify" || result.notice === "unsupported") setValue("");
      setNotice(result.notice);
      return result.prepared;
    });
  }

  useImperativeHandle(ref, () => ({ prepare }));

  const operation = state?.operation ?? null;
  const filePilot = state?.mode === "filePilot";
  const pilotComplete = filePilot && state.writes > 0;
  let controls: ReactNode;
  if (pilotComplete && !operation) {
    controls = notice === "pilotComplete" ? null : <p><output>{t("chat2.operationSimulator.pilotComplete")}</output></p>;
  } else if (operation && operation.status !== "editing") {
    controls = <OperationReview operation={operation} busy={busy} allowRestart={!pilotComplete} apply={apply} />;
  } else {
    controls = <form onSubmit={event => {
          event.preventDefault();
          void apply({ kind: "preview", expected: operation, value: Number(value), loseReceipt: !filePilot && loseReceipt });
        }}>
          <label>{t("chat2.operationSimulator.newValue")}
            <input type="number" step={1} min={1} max={10000} required value={value}
              disabled={busy} onChange={event => setValue(event.target.value)} />
          </label>
          {!filePilot && <label><input type="checkbox" checked={loseReceipt} disabled={busy}
            onChange={event => setLoseReceipt(event.target.checked)} />{t("chat2.operationSimulator.simulateLoss")}</label>}
          <div className="studio-voice-controls">
            <button type="submit" className="studio-button" disabled={busy || !validSimulatedValue(Number(value))}>
              {t("chat2.operationSimulator.preview")}
            </button>
            {operation && <button type="button" className="studio-button" disabled={busy}
              onClick={() => void apply({ kind: "cancel", expected: operation })}>
              {t("chat2.operationSimulator.cancel")}
            </button>}
          </div>
        </form>;
  }
  return <details className="studio-operation-simulator" open={open} onToggle={event => {
    const next = event.currentTarget.open;
    if (next && !open) void apply(undefined, false);
    setOpen(next);
  }}>
    <summary>{t("chat2.operationSimulator.title")}</summary>
    {open && <section className="studio-operation-panel" aria-label={t("chat2.operationSimulator.title")}>
    {state && <p>{t(filePilot ? "chat2.operationSimulator.pilotScope" : "chat2.operationSimulator.scope")}</p>}
    {state && <>
      <dl>
        <dt>{t("chat2.operationSimulator.target")}</dt>
        <dd>{t(filePilot ? "chat2.operationSimulator.pilotTarget" : "chat2.operationSimulator.entry")}</dd>
        <dt>{t("chat2.operationSimulator.current")}</dt><dd>{state.value} cm</dd>
        <dt>{t("chat2.operationSimulator.writes")}</dt><dd>{state.writes}</dd>
      </dl>
      {controls}
    </>}
    {notice === "refreshed" && <p><output>{t("chat2.operationSimulator.refreshed")}</output></p>}
    {notice && notice !== "refreshed" && <p role="alert">{t("chat2.operationSimulator." + notice)}</p>}
    {!state && !notice && <p><output>{t("chat2.operationSimulator.loading")}</output></p>}
    {!state && notice === "unavailable" && <button type="button" className="studio-button"
      disabled={busy} onClick={() => void apply()}>{t("chat2.operationSimulator.read")}</button>}
    </section>}
  </details>;
}

function OperationReview({ operation, busy, allowRestart, apply }: Readonly<{
  operation: SimulatedOperation;
  busy: boolean;
  allowRestart: boolean;
  apply: (action?: SimulatorAction) => Promise<boolean>;
}>) {
  const { t } = useLanguage();
  const review = operation.status === "review";
  const status = operation.status === "confirmed" && !operation.receipt ? "receiptPending" : operation.status;
  return <>
    <dl>
      <dt>{t("chat2.operationSimulator.change")}</dt><dd>{operation.before} cm → {operation.value} cm</dd>
      <dt>{t("chat2.operationSimulator.operation")}</dt><dd>{operation.id}</dd>
      <dt>{t("chat2.operationSimulator.revision")}</dt><dd>{operation.revision}</dd>
      {operation.receipt && <>
        <dt>{t("chat2.operationSimulator.receipt")}</dt><dd>{operation.receipt}</dd>
      </>}
      {review && operation.loseReceipt && <>
        <dt>{t("chat2.operationSimulator.mode")}</dt><dd>{t("chat2.operationSimulator.simulateLoss")}</dd>
      </>}
    </dl>
    <p><output>{t("chat2.operationSimulator." + status)}</output></p>
    <div className="studio-voice-controls">
      {review ? <>
        <button type="button" className="studio-button studio-send" disabled={busy}
          onClick={() => void apply({ kind: "confirm", expected: operation })}>{t("chat2.operationSimulator.confirm")}</button>
        <button type="button" className="studio-button" disabled={busy}
          onClick={() => void apply({ kind: "edit", expected: operation })}>{t("chat2.operationSimulator.edit")}</button>
        <button type="button" className="studio-button" disabled={busy}
          onClick={() => void apply({ kind: "cancel", expected: operation })}>{t("chat2.operationSimulator.cancel")}</button>
      </> : <>
        <button type="button" className="studio-button" disabled={busy}
          onClick={() => void apply()}>{t("chat2.operationSimulator.read")}</button>
        {allowRestart && <button type="button" className="studio-button" disabled={busy}
          onClick={() => void apply({ kind: "restart", expected: operation })}>{t("chat2.operationSimulator.restart")}</button>}
      </>}
    </div>
  </>;
}
