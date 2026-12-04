import { useState, useEffect, useSyncExternalStore } from "react";
import { apiFetch } from "@/lib/api-client";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { readStorageJson, writeStorageJson, readStorageItem, type NewsCachePayload } from "../models-helpers";

type FeedKind = "blog" | "papers";
type FeedRequest = { language: LanguageCode; enabled: boolean };
type FeedResult = NewsCachePayload & { request: FeedRequest };

function useNewsFeed(kind: FeedKind, language: LanguageCode, enabled: boolean) {
    const [feeds, setFeeds] = useState<Partial<Record<LanguageCode, FeedResult>>>({});
    const [request, setRequest] = useState<FeedRequest>({ language, enabled });

    // Reopening the tab starts a fresh request while keeping its last entries.
    if (request.language !== language || request.enabled !== enabled) {
        setRequest({ language, enabled });
    }

    useEffect(() => {
        if (!request.enabled) return;
        const { language } = request;
        const controller = new AbortController();
        const key = `models-${kind}-hf-${language}`;

        async function load() {
            let payload: NewsCachePayload;
            try {
                const limit = kind === "papers" ? 3 : 5;
                const response = await apiFetch<Partial<NewsCachePayload>>(
                    `/api/v1/models/news?provider=huggingface&type=${kind}&lang=${language}&limit=${limit}`,
                    { signal: controller.signal },
                );
                payload = { items: response.items ?? [], stale: response.stale, error: response.error };
            } catch (error) {
                payload = { items: [], error: error instanceof Error ? error.message : String(error) };
            }
            if (controller.signal.aborted) return;

            if (payload.error && payload.items.length === 0) {
                let cached: NewsCachePayload | null = null;
                try {
                    cached = readStorageJson<NewsCachePayload>(key);
                } catch {
                    // The feed can refresh with storage unavailable.
                }
                setFeeds((current) => {
                    const previous = current[language] ?? cached;
                    return {
                        ...current,
                        [language]: {
                            ...payload,
                            items: previous?.items ?? [],
                            stale: payload.stale ?? previous?.stale,
                            request,
                        },
                    };
                });
                return;
            }

            setFeeds((current) => ({ ...current, [language]: { ...payload, request } }));
            if (!payload.error) {
                try {
                    writeStorageJson(key, payload);
                } catch {
                    // Storage failure does not invalidate the response.
                }
            }
        }

        void load();
        return () => controller.abort();
    }, [kind, request]);

    const result = feeds[language];
    const currentFeed = {
        items: result?.items ?? [],
        stale: result?.stale,
        error: result?.request === request ? result.error : null,
        loading: enabled && result?.request !== request,
    };
    return [currentFeed, () => setRequest({ language, enabled })] as const;
}

const subscribeToSort = (notify: () => void) => {
    window.addEventListener("storage", notify);
    return () => window.removeEventListener("storage", notify);
};
const readSort = () => readStorageItem("models-news-sort") === "oldest" ? "oldest" : "newest";
const defaultSort = () => "newest" as const;

export function useNews(enabled: boolean) {
    const { language } = useLanguage();
    const [newsHf, refreshNews] = useNewsFeed("blog", language, enabled);
    const [papersHf, refreshPapers] = useNewsFeed("papers", language, enabled);
    const savedSort = useSyncExternalStore(subscribeToSort, readSort, defaultSort);
    const [chosenSort, setChosenSort] = useState<"newest" | "oldest" | null>(null);
    const newsSort = chosenSort ?? savedSort;
    const [newsCollapsed, setNewsCollapsed] = useState(false);
    const [papersCollapsed, setPapersCollapsed] = useState(false);

    function setNewsSort(sort: "newest" | "oldest") {
        setChosenSort(sort);
        window.localStorage.setItem("models-news-sort", sort);
    }

    return {
        newsHf, refreshNews,
        papersHf, refreshPapers,
        newsSort, setNewsSort,
        newsCollapsed, setNewsCollapsed,
        papersCollapsed, setPapersCollapsed,
    };
}
