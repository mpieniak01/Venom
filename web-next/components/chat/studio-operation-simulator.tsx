"use client";

import { useEffect, useState } from "react";
import { useLanguage } from "@/lib/i18n";
import {
  readOrUpdateSimulation, validSimulatedValue,
  type SimulatedOperation, type SimulatorAction, type SimulatorState,
} from "@/lib/studio-operation-simulator";

export function StudioOperationSimulator() {
  const [open, setOpen] = useState(false);
  const { t } = useLanguage();
  return <details className="studio-operation-simulator" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{t("chat2.operationSimulator.title")}</summary>
    {open && <SimulationPanel />}
  </details>;
}

function SimulationPanel() {
  const { t } = useLanguage();
  const [state, setState] = useState<SimulatorState | null>(null);
  const [value, setValue] = useState("22");
  const [loseReceipt, setLoseReceipt] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<"unavailable" | "stale" | "refreshed" | null>(null);

  useEffect(() => {
    let current = true;
    void readOrUpdateSimulation().then(({ state }) => {
      if (!current) return;
      setState(state);
      if (state.operation) {
        setValue(String(state.operation.value));
        setLoseReceipt(state.operation.loseReceipt);
      }
    }).catch(() => { if (current) setNotice("unavailable"); });
    return () => { current = false; };
  }, []);

  async function apply(action?: SimulatorAction) {
    setBusy(true);
    setNotice(null);
    try {
      const result = await readOrUpdateSimulation(action);
      setState(result.state);
      const operation = result.state.operation;
      if (action && !result.changed) {
        const alreadyApplied = action.kind === "confirm"
          && operation?.id === action.expected.id
          && operation.revision === action.expected.revision
          && (operation.status === "confirmed" || operation.status === "receiptPending");
        setNotice(alreadyApplied ? "refreshed" : "stale");
      } else if (!action) {
        setNotice("refreshed");
      }
      if (operation) {
        setValue(String(operation.value));
        setLoseReceipt(operation.loseReceipt);
      }
    } catch { setNotice("unavailable"); }
    finally { setBusy(false); }
  }

  const operation = state?.operation ?? null;
  const editing = !operation || operation.status === "editing";
  const filePilot = state?.mode === "filePilot";
  const pilotComplete = filePilot && state.writes > 0;
  return <section className="studio-operation-panel" aria-label={t("chat2.operationSimulator.title")}>
    {state && <p>{t(filePilot ? "chat2.operationSimulator.pilotScope" : "chat2.operationSimulator.scope")}</p>}
    {state && <>
      <dl>
        <dt>{t("chat2.operationSimulator.target")}</dt>
        <dd>{t(filePilot ? "chat2.operationSimulator.pilotTarget" : "chat2.operationSimulator.entry")}</dd>
        <dt>{t("chat2.operationSimulator.current")}</dt><dd>{state.value} cm</dd>
        <dt>{t("chat2.operationSimulator.writes")}</dt><dd>{state.writes}</dd>
      </dl>
      {pilotComplete && !operation
        ? <p role="status">{t("chat2.operationSimulator.pilotComplete")}</p>
        : editing
        ? <form onSubmit={event => {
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
        </form>
        : <OperationReview operation={operation} busy={busy} allowRestart={!pilotComplete} apply={apply} />}
    </>}
    {notice && <p role={notice === "refreshed" ? "status" : "alert"}>{t("chat2.operationSimulator." + notice)}</p>}
    {!state && !notice && <p role="status">{t("chat2.operationSimulator.loading")}</p>}
  </section>;
}

function OperationReview({ operation, busy, allowRestart, apply }: Readonly<{
  operation: SimulatedOperation;
  busy: boolean;
  allowRestart: boolean;
  apply: (action?: SimulatorAction) => Promise<void>;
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
    <p role="status">{t("chat2.operationSimulator." + status)}</p>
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
