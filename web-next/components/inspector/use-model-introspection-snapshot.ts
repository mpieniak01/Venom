"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getApiBaseUrl } from "@/lib/env";
import { useLanguage } from "@/lib/i18n";
import type { IntrospectionSnapshot, SnapshotResponse } from "./model-introspection-dashboard-types";
import { introspectionErrorMessage, introspectionErrors } from "./model-introspection-errors";

type SnapshotHookResult = {
  snapshot: IntrospectionSnapshot | null;
  loading: boolean;
  error: string | null;
  loadSnapshot: () => Promise<IntrospectionSnapshot | null>;
};

type UseModelIntrospectionSnapshotOptions = {
  autoLoad?: boolean;
};

export function useModelIntrospectionSnapshot(
  options?: UseModelIntrospectionSnapshotOptions,
): SnapshotHookResult {
  const autoLoad = options?.autoLoad ?? true;
  const messages = introspectionErrors[useLanguage().language];
  const [snapshot, setSnapshot] = useState<IntrospectionSnapshot | null>(null);
  const [loading, setLoading] = useState(autoLoad);
  const [error, setError] = useState<string | null>(null);
  const active = useRef<AbortController | null>(null);

  const loadSnapshot = useCallback(async () => {
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    const timer = setTimeout(() => request.abort(), 30_000);
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(
        `${getApiBaseUrl()}/api/v1/models/introspection`,
        { cache: "no-store", signal: request.signal },
      );
      if (!response.ok) {
        const body = await response.text();
        throw new Error(introspectionErrorMessage(body, messages, messages.snapshot));
      }
      const data = await response.json() as SnapshotResponse;
      if (!data?.snapshot?.runtime) throw new Error(messages.snapshot);
      request.signal.throwIfAborted();
      setSnapshot(data.snapshot);
      return data.snapshot;
    } catch (loadError) {
      if (active.current === request) {
        const known = loadError instanceof Error && loadError.name === "Error";
        setError(known ? loadError.message : messages.snapshot);
      }
      return null;
    } finally {
      clearTimeout(timer);
      if (active.current === request) {
        active.current = null;
        setLoading(false);
      }
    }
  }, [messages]);

  useEffect(() => {
    if (autoLoad) void loadSnapshot();
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [autoLoad, loadSnapshot]);

  return { snapshot, loading, error, loadSnapshot };
}
