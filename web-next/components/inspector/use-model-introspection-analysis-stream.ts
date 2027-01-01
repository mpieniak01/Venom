"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getApiBaseUrl } from "@/lib/env";
import { useLanguage } from "@/lib/i18n";
import {
  IncompleteAnalysisError,
  processAnalysisStream,
  updateLiveAnalysisResult,
} from "./model-introspection-analysis-stream";
import type { AnalysisResult } from "./model-introspection-dashboard-types";
import { introspectionErrorMessage, introspectionErrors } from "./model-introspection-errors";

type UseModelIntrospectionAnalysisStreamArgs = {
  analysisMechanismEnabled: boolean;
  analysisPrompt: string;
  probeLayer?: number;
  probeHead?: number;
  targetToken?: number;
};

type ActiveRequest = {
  controller: AbortController;
  timer?: ReturnType<typeof setTimeout>;
};

function failedResult(current: AnalysisResult | null, message: string, code: string): AnalysisResult {
  return {
    ...current,
    status: "failed",
    cancelled: code === "cancelled",
    analysis: current?.analysis ? {
      ...current.analysis,
      error: message,
      error_code: code,
    } : null,
  };
}

export function useModelIntrospectionAnalysisStream(args: UseModelIntrospectionAnalysisStreamArgs) {
  const { analysisMechanismEnabled, analysisPrompt, probeLayer, probeHead, targetToken } = args;
  const messages = introspectionErrors[useLanguage().language];
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [analysisResult, setAnalysisResult] = useState<AnalysisResult | null>(null);
  const active = useRef<ActiveRequest | null>(null);
  const running = analysisLoading && analysisResult?.status === "running";

  useEffect(() => {
    if (!running) return;
    const startedAt = performance.now();
    const timer = globalThis.setInterval(() => {
      const elapsed = performance.now() - startedAt;
      setAnalysisResult(current => {
        if (!current?.analysis || current.status !== "running") return current;
        return updateLiveAnalysisResult(current, analysis => ({
          ...analysis,
          elapsed_ms: Math.max(analysis.elapsed_ms, elapsed),
        }));
      });
    }, 200);
    return () => globalThis.clearInterval(timer);
  }, [running]);

  const abortActive = useCallback(() => {
    const request = active.current;
    if (!request) return false;
    active.current = null;
    clearTimeout(request.timer);
    request.controller.abort();
    return true;
  }, []);

  useEffect(() => () => { abortActive(); }, [abortActive]);

  const failAnalysis = useCallback((message: string, code: string) => {
    if (!abortActive()) return;
    setAnalysisResult(current => failedResult(current, message, code));
    setAnalysisError(message);
    setAnalysisLoading(false);
  }, [abortActive]);

  const cancelAnalysis = useCallback(() => {
    failAnalysis(messages.cancelled, "cancelled");
  }, [failAnalysis, messages]);

  const resetAnalysis = useCallback(() => {
    abortActive();
    setAnalysisLoading(false);
    setAnalysisResult(null);
    setAnalysisError(null);
  }, [abortActive]);

  const runAnalysis = useCallback(async () => {
    if (active.current || !analysisMechanismEnabled) return;
    if (!analysisPrompt.trim() || analysisPrompt.length > 50_000) {
      setAnalysisError(analysisPrompt.trim() ? messages.tooLong : messages.empty);
      return;
    }

    const request: ActiveRequest = { controller: new AbortController() };
    active.current = request;
    const { signal } = request.controller;
    const onActivity = () => {
      if (signal.aborted) return;
      clearTimeout(request.timer);
      request.timer = setTimeout(() => {
        if (active.current === request) failAnalysis(messages.timeout, "timeout");
      }, 90_000);
    };
    onActivity();
    setAnalysisLoading(true);
    setAnalysisError(null);
    setAnalysisResult(null);
    try {
      const response = await fetch(
        `${getApiBaseUrl()}/api/v1/models/introspection/analyze/stream`,
        {
          signal,
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Accept: "text/event-stream",
          },
          body: JSON.stringify({
            prompt: analysisPrompt,
            live_analysis_enabled: analysisMechanismEnabled,
            max_tokens: 128,
            temperature: 0.2,
            top_p: 0.9,
            probe_layer: probeLayer,
            probe_head: probeHead,
            target_output_token_index: targetToken,
          }),
        },
      );
      if (!response.ok) throw new Error(await response.text());
      // Parse and apply SSE updates synchronously. React may defer or replay a state updater.
      let live: AnalysisResult | null = null;
      const onSetLiveResult = (result: AnalysisResult) => {
        if (signal.aborted) return;
        if (result.status === "failed") {
          setAnalysisError(introspectionErrorMessage(result.analysis?.error ?? "", messages));
        }
        live = result;
        setAnalysisResult(result);
      };
      await processAnalysisStream({
        response,
        signal,
        onActivity,
        streamStartedAt: performance.now(),
        onSetLiveResult,
        onPatchLiveResult: updater => {
          const updated = updateLiveAnalysisResult(live, updater);
          if (updated) onSetLiveResult(updated);
        },
      });
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof IncompleteAnalysisError || error instanceof TypeError || error instanceof SyntaxError) {
        failAnalysis(messages.interrupted, "interrupted");
      } else {
        const message = error instanceof Error ? introspectionErrorMessage(error.message, messages) : messages.failed;
        failAnalysis(message, "analysis_stream_failed");
      }
    } finally {
      clearTimeout(request.timer);
      if (active.current === request) {
        active.current = null;
        setAnalysisLoading(false);
      }
    }
  }, [analysisMechanismEnabled, analysisPrompt, failAnalysis, messages, probeLayer, probeHead, targetToken]);

  return {
    analysisLoading,
    analysisError,
    analysisResult,
    setAnalysisResult,
    runAnalysis,
    resetAnalysis,
    cancelAnalysis,
  };
}
