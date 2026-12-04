import { useState, useEffect, useSyncExternalStore } from "react";
import { apiFetch } from "@/lib/api-client";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { readStorageJson, writeStorageJson, readStorageItem, type NewsCachePayload } from "../models-helpers";

type FeedResult = NewsCachePayload & { language: LanguageCode; revision: number };
type FeedKind = "blog" | "papers";

function useNewsFeed(kind: FeedKind, language: LanguageCode, enabled: boolean) {
    const [feed, setFeed] = useState<FeedResult | null>(null);
    const [revision, setRevision] = useState(0);

    useEffect(() => {
        if (!enabled) return;
        const controller = new AbortController();
        const key = `models-${kind}-hf-${language}`;
        const cached = readStorageJson<NewsCachePayload>(key);

        async function load() {
            try {
                const limit = kind === "papers" ? 3 : 5;
                const response = await apiFetch<Partial<NewsCachePayload>>(
                    `/api/v1/models/news?provider=huggingface&type=${kind}&lang=${language}&limit=${limit}`,
                    { signal: controller.signal },
                );
                if (controller.signal.aborted) return;
                const items = response.items ?? [];
                const payload = {
                    items: response.error && items.length === 0 ? cached?.items ?? [] : items,
                    stale: response.stale,
                    error: response.error,
                };
                if (!response.error) writeStorageJson(key, payload);
                setFeed({ language, revision, ...payload });
            } catch (error) {
                if (controller.signal.aborted) return;
                setFeed({
                    language,
                    revision,
                    items: cached?.items ?? [],
                    stale: cached?.stale,
                    error: error instanceof Error ? error.message : String(error),
                });
            }
        }

        void load();
        return () => controller.abort();
    }, [enabled, kind, language, revision]);

    const result = feed?.language === language ? feed : null;
    const currentFeed = {
        items: result?.items ?? [],
        stale: result?.stale,
        error: result?.revision === revision ? result.error : null,
        loading: enabled && result?.revision !== revision,
    };
    return [currentFeed, () => setRevision((value) => value + 1)] as const;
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
