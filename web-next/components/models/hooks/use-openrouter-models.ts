import { useCallback, useEffect, useRef, useState } from "react";
import { getLocalAdminApiBaseUrl } from "@/lib/env";

export type OpenRouterPurpose = "chat" | "tasks" | "programming";
export interface OpenRouterModel {
  id: string; name: string; description: string; context_length: number | null;
  input_price_per_million: string | null; output_price_per_million: string | null;
  max_output_tokens?: number;
  supports_tools: boolean; connected: boolean; available?: boolean; reason?: string | null;
}
export interface OpenRouterSearchResult {
  models: OpenRouterModel[]; total: number; count: number; offset: number; limit: number;
  next_offset: number | null; fetched_at: string; source: string;
}
const base = () => `${getLocalAdminApiBaseUrl()}/api/v1/openrouter/models`;
async function responseJson(response: Response) {
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

export function useOpenRouterModels(onChanged?: () => Promise<unknown>) {
  const [queryState, setQueryState] = useState("");
  const [purposeState, setPurposeState] = useState<OpenRouterPurpose>("chat");
  const [categoryState, setCategoryState] = useState("");
  const [freeOnlyState, setFreeOnlyState] = useState(false);
  const [results, setResults] = useState<OpenRouterSearchResult | null>(null);
  const [connected, setConnected] = useState<OpenRouterModel[]>([]);
  const [loading, setLoading] = useState(false);
  const [connectedLoading, setConnectedLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const searchSequence = useRef(0);
  const connectedSequence = useRef(0);
  const operations = useRef(new Set<string>());
  const mounted = useRef(true);
  const changed = useRef(onChanged); changed.current = onChanged;

  const loadConnected = useCallback(async () => {
    const sequence = ++connectedSequence.current;
    setConnectedLoading(true);
    try {
      const data = await responseJson(await fetch(`${base()}/connected`));
      if (mounted.current && sequence === connectedSequence.current) setConnected(data.models || []);
    } catch (e) {
      if (mounted.current && sequence === connectedSequence.current) setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      if (mounted.current && sequence === connectedSequence.current) setConnectedLoading(false);
    }
  }, []);
  const cancelPending = useCallback(() => { ++searchSequence.current; ++connectedSequence.current; }, []);
  useEffect(() => {
    mounted.current = true;
    void loadConnected();
    return () => { mounted.current = false; cancelPending(); };
  }, [loadConnected, cancelPending]);

  const invalidate = () => { ++searchSequence.current; setLoading(false); setResults(null); };
  const setQuery = (value: string) => { invalidate(); setQueryState(value); };
  const setPurpose = (value: OpenRouterPurpose) => { invalidate(); setPurposeState(value); };
  const setCategory = (value: string) => { invalidate(); setCategoryState(value); };
  const setFreeOnly = (value: boolean) => { invalidate(); setFreeOnlyState(value); };
  const search = async (offset = 0) => {
    const sequence = ++searchSequence.current;
    setLoading(true); setError(null);
    const params = new URLSearchParams({ q: queryState.trim(), purpose: purposeState, offset: String(offset), limit: "25" });
    if (categoryState) params.set("category", categoryState);
    if (freeOnlyState) params.set("free_only", "true");
    try {
      const data = await responseJson(await fetch(`${base()}/search?${params}`));
      if (mounted.current && sequence === searchSequence.current) setResults(data);
    } catch (e) {
      if (mounted.current && sequence === searchSequence.current) setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      if (mounted.current && sequence === searchSequence.current) setLoading(false);
    }
  };
  const manage = async (id: string, connect: boolean) => {
    if (operations.current.has(id)) return;
    operations.current.add(id); setPending(current => ({ ...current, [id]: true })); setError(null);
    try {
      await responseJson(await fetch(`${base()}/${connect ? "connect" : "disconnect"}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model_id: id }),
      }));
      if (!mounted.current) return;
      await loadConnected();
      await changed.current?.();
    } catch (e) {
      if (mounted.current) setError(e instanceof Error ? e.message : "Request failed");
    } finally {
      operations.current.delete(id);
      if (mounted.current) setPending(current => ({ ...current, [id]: false }));
    }
  };
  return { query: queryState, setQuery, purpose: purposeState, setPurpose, category: categoryState, setCategory, freeOnly: freeOnlyState, setFreeOnly, results, connected, loading, connectedLoading, error, pending, search, manage, loadConnected };
}
