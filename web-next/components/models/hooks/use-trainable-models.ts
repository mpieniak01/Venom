/**
 * Hook for managing trainable models data
 *
 * Fetches and caches trainable models from unified runtime options.
 */

import { useEffect, useState } from "react";
import { useUnifiedModelCatalog } from "@/hooks/use-api";
import type { TrainableModelInfo } from "@/lib/models-api";

const CACHE_KEY = "trainable-models-cache";
const CACHE_DURATION_MS = 5 * 60 * 1000; // 5 minutes

interface TrainableModelsCache {
  data: TrainableModelInfo[];
  timestamp: number;
}

function readCache(): TrainableModelInfo[] | null {
  if (globalThis.window === undefined) return null;

  try {
    const cached = globalThis.window.localStorage.getItem(CACHE_KEY);
    if (!cached) return null;

    const parsed = JSON.parse(cached) as TrainableModelsCache;
    const now = Date.now();

    // Check if cache is still valid.
    if (now - parsed.timestamp < CACHE_DURATION_MS) {
      return parsed.data;
    }

    // Cache expired, remove it.
    globalThis.window.localStorage.removeItem(CACHE_KEY);
    return null;
  } catch {
    return null;
  }
}

function writeCache(data: TrainableModelInfo[]) {
  if (globalThis.window === undefined) return;

  try {
    const cache: TrainableModelsCache = {
      data,
      timestamp: Date.now(),
    };
    globalThis.window.localStorage.setItem(CACHE_KEY, JSON.stringify(cache));
  } catch {
    // Ignore cache write errors.
  }
}

export function useTrainableModels() {
  const [cached] = useState(readCache);
  const catalog = useUnifiedModelCatalog();
  const models = catalog.data?.trainable_models;

  useEffect(() => {
    if (models && !catalog.error) writeCache(models);
  }, [models, catalog.error]);

  return {
    trainableModels: models ?? cached ?? (catalog.error ? [] : null),
    loading: (catalog.loading || catalog.refreshing) && !cached,
    error: catalog.error,
    refresh: catalog.refresh,
  };
}
