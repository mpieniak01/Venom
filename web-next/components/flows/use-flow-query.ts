import { useEffect, useState } from "react";
import { apiFetch, ApiError } from "@/lib/api-client";

export function readError(error: unknown) {
  if (error instanceof ApiError) {
    if ([401, 403].includes(error.status)) return "denied";
    if ([404, 422].includes(error.status)) return "missing";
  }
  return "unavailable";
}
type Snapshot<T> = {
  key: string;
  data?: T;
  error?: string;
  stamp?: string;
  version?: number;
};
type Interval<T> = number | ((value: T) => number);

// Each request schedules its successor only after settling. Visibility changes
// cancel the in-flight read even for the non-polling tabs.
export function useFlowQuery<T>(
  path: string | null,
  version: number,
  interval: Interval<T> = 0,
  search = "",
) {
  const key = JSON.stringify([path, search]);
  const [snapshot, setSnapshot] = useState<Snapshot<T>>();
  if (snapshot && snapshot.key !== key) setSnapshot(undefined);
  useEffect(() => {
    if (!path) return;
    let timer: ReturnType<typeof setTimeout>;
    let current: AbortController | undefined;
    const load = async () => {
      if (document.hidden) return;
      const controller = new AbortController();
      current = controller;
      let delay = typeof interval === "number" ? interval : 5000;
      try {
        const data = await apiFetch<T>(path, {
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(15000),
          ]),
          headers: search
            ? { "X-Flow-Search": encodeURIComponent(search) }
            : undefined,
        });
        if (controller.signal.aborted) return;
        setSnapshot({ key, data, version, stamp: new Date().toISOString() });
        if (typeof interval === "function") delay = interval(data);
      } catch (cause) {
        if (controller.signal.aborted) return;
        const error = readError(cause);
        setSnapshot((last) =>
          error === "unavailable" && last?.key === key
            ? { ...last, error }
            : { key, error },
        );
        if (error !== "unavailable") delay = 0;
      }
      if (delay) timer = setTimeout(load, delay);
    };
    function stop() {
      clearTimeout(timer);
      current?.abort();
    }
    function visibility() {
      stop();
      if (document.hidden)
        setSnapshot((last) => last && { ...last, version: undefined });
      void load();
    }
    document.addEventListener("visibilitychange", visibility);
    void load();
    return () => {
      stop();
      document.removeEventListener("visibilitychange", visibility);
    };
  }, [key, path, search, interval, version]);
  return path && snapshot?.key === key ? snapshot : { key };
}
