import type { ReactNode } from "react";
import { useLabels, type Status } from "./flow-data";

export function Notice({
  error,
  stamp,
  loading,
}: {
  error?: string;
  stamp?: string;
  loading?: boolean;
}) {
  const { t, time } = useLabels();
  if (error)
    return (
      <p className="notice" role="alert">
        {t(error)}{" "}
        {stamp && (
          <>
            {t("lastRead")} {time(stamp)}
          </>
        )}
      </p>
    );
  return loading ? (
    <p className="hint" role="status">
      {t("loading")}
    </p>
  ) : null;
}
export function Badge({ status }: { status: Status }) {
  const { t } = useLabels();
  return (
    <span className="state" data-status={status}>
      {t("status." + status)}
    </span>
  );
}
export function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="field">
      <dt>{label}</dt>
      <dd>{value ?? "—"}</dd>
    </div>
  );
}
