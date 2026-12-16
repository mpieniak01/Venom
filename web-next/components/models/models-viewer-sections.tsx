import { chatModelLabel, isSelectableChatModel } from "@/lib/chat-model-options";
import React from "react";
import { RemoteProviderCard } from "./remote-provider-card";
import { Search } from "lucide-react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SelectMenu } from "@/components/ui/select-menu";
import {
    SectionHeader,
    EnrichedCatalogCard,
    InstalledCard,
    OperationRow
} from "./models-viewer-components";
import {
    formatDateTime
} from "@/lib/date";
import type { ModelCatalogEntry, ModelInfo, ModelOperation } from "@/lib/types";
import type { NewsItem } from "./models-helpers";
import { useModelsViewerLogic } from "./use-models-viewer-logic";
import { enrichCatalogModel } from "@/lib/model-domain-mapper";

type ModelsViewerLogic = ReturnType<typeof useModelsViewerLogic>;

function buildNewsItemKey(item: NewsItem, fallbackPrefix: string) {
    return item.url || `${fallbackPrefix}-${item.published_at || "no-date"}-${item.title || "untitled"}`;
}

interface RuntimeSectionProps {
    readonly selectedServer: ModelsViewerLogic["selectedServer"];
    readonly setSelectedServer: ModelsViewerLogic["setSelectedServer"];
    readonly serverOptions: ModelsViewerLogic["serverOptions"];
    readonly selectedModel: ModelsViewerLogic["selectedModel"];
    readonly setSelectedModel: ModelsViewerLogic["setSelectedModel"];
    readonly modelOptions: ModelsViewerLogic["modelOptions"];
    readonly activeRuntime: ModelsViewerLogic["activeRuntime"];
    readonly installed: ModelsViewerLogic["installed"];
    readonly handleActivateRuntimeSelection: ModelsViewerLogic["handleActivateRuntimeSelection"];
    readonly t: ModelsViewerLogic["t"];
}

export function RuntimeSection({
    selectedServer,
    setSelectedServer,
    serverOptions,
    selectedModel,
    setSelectedModel,
    modelOptions,
    activeRuntime,
    installed,
    handleActivateRuntimeSelection,
    t
}: RuntimeSectionProps) {
    return (
        <div className="console-panel w-full rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 text-sm text-[color:var(--text-primary)] shadow-card">
            <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                    <p className="text-xs uppercase tracking-[0.35em] text-[color:var(--ui-muted)]">{t("models.runtime.title")}</p>
                    <p className="mt-1 text-sm text-[color:var(--text-primary)]">{t("models.runtime.description")}</p>
                </div>
                {installed.error && <Badge tone="warning">{installed.error}</Badge>}
            </div>
            <div className="console-panel mt-4 rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                <div className="flex w-full flex-nowrap items-center gap-3 overflow-x-auto">
                    <span className="whitespace-nowrap text-[11px] uppercase tracking-[0.3em] text-[color:var(--ui-muted)]">
                        {t("models.runtime.server")}
                    </span>
                    <SelectMenu
                        value={selectedServer || activeRuntime?.provider || ""}
                        options={serverOptions}
                        onChange={(val) => setSelectedServer(val || null)}
                        placeholder={t("models.runtime.select")}
                        className="w-[180px] shrink-0"
                        buttonClassName="w-full justify-between rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-3 py-1.5 text-xs font-medium normal-case tracking-normal text-[color:var(--text-primary)] hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)] overflow-hidden"
                        renderButton={(opt) => <span className="flex-1 truncate text-left text-[color:var(--text-primary)]">{opt?.label ?? t("models.runtime.select")}</span>}
                        renderOption={(opt) => <span className="w-full text-left text-sm normal-case tracking-normal text-[color:var(--text-primary)]">{opt.label}</span>}
                    />
                    <span className="whitespace-nowrap text-[11px] uppercase tracking-[0.3em] text-[color:var(--ui-muted)]">
                        {t("models.runtime.model")}
                    </span>
                    <SelectMenu
                        value={selectedModel || activeRuntime?.model || ""}
                        options={modelOptions}
                        onChange={(val) => setSelectedModel(val || null)}
                        placeholder={t("models.runtime.select")}
                        className="flex-1 min-w-[200px]"
                        buttonClassName="w-full justify-between rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-3 py-1.5 text-xs font-medium normal-case tracking-normal text-[color:var(--text-primary)] hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)] overflow-hidden"
                        renderButton={(opt) => <span className="flex-1 truncate text-left">{opt?.label ?? t("models.runtime.select")}</span>}
                        renderOption={(opt) => <span className="w-full text-left text-sm normal-case tracking-normal text-[color:var(--text-primary)]">{opt.label}</span>}
                    />
                    <Button
                        size="sm"
                        className="shrink-0 rounded-full px-5"
                        variant="secondary"
                        disabled={!selectedServer || !selectedModel}
                        onClick={handleActivateRuntimeSelection}
                    >
                        {t("models.actions.activate")}
                    </Button>
                    <Link className="shrink-0 inline-flex items-center gap-2 text-xs underline underline-offset-2 transition hover:opacity-90 !text-[color:var(--secondary)]" href="/docs/llm-models">
                        <span className="inline-flex h-5 w-5 items-center justify-center rounded-full border border-[color:var(--ui-border-strong)] text-[11px]">?</span>
                        {t("models.ui.instructions")}
                    </Link>
                </div>
            </div>
        </div>
    );
}

interface SearchSectionProps {
    readonly searchCollapsed: ModelsViewerLogic["searchCollapsed"];
    readonly setSearchCollapsed: ModelsViewerLogic["setSearchCollapsed"];
    readonly searchQuery: ModelsViewerLogic["searchQuery"];
    readonly setSearchQuery: ModelsViewerLogic["setSearchQuery"];
    readonly searchProvider: ModelsViewerLogic["searchProvider"];
    readonly setSearchProvider: ModelsViewerLogic["setSearchProvider"];
    readonly searchResults: ModelsViewerLogic["searchResults"];
    readonly handleSearch: ModelsViewerLogic["handleSearch"];
    readonly handleInstall: ModelsViewerLogic["handleInstall"];
    readonly pendingActions: ModelsViewerLogic["pendingActions"];
    readonly trainableModels: ModelsViewerLogic["trainableModels"];
    readonly t: ModelsViewerLogic["t"];
}

export function SearchSection({
    searchCollapsed,
    setSearchCollapsed,
    searchQuery,
    setSearchQuery,
    searchProvider,
    setSearchProvider,
    searchResults,
    handleSearch,
    handleInstall,
    pendingActions,
    trainableModels,
    t
}: SearchSectionProps) {
    return (
        <section className="grid gap-10">
            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 shadow-card">
                <SectionHeader
                    title={t("models.search.title")}
                    subtitle={t("models.search.subtitle")}
                    isCollapsed={searchCollapsed}
                    onToggle={() => setSearchCollapsed(!searchCollapsed)}
                />
                {!searchCollapsed && (
                    <div className="mt-5">
                        <div className="console-panel rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                            <div className="flex flex-col gap-4 sm:flex-row sm:items-center">
                                <div className="console-box console-search flex h-9 min-w-[200px] flex-1 items-center gap-3 rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-4 mr-4">
                                    <Search className="h-4 w-4 shrink-0 text-[color:var(--ui-muted)]" />
                                    <input
                                        type="text"
                                        value={searchQuery}
                                        onChange={(e) => setSearchQuery(e.target.value)}
                                        onKeyDown={(e) => e.key === "Enter" && handleSearch()}
                                        placeholder={t("models.search.placeholder")}
                                        className="h-full w-full border-none !bg-transparent p-0 text-xs text-[color:var(--text-primary)] placeholder:text-[color:var(--ui-muted)] !outline-none !ring-0 z-10"
                                    />
                                </div>
                                <SelectMenu
                                    value={searchProvider}
                                    options={[
                                        { value: "huggingface", label: "HuggingFace" },
                                        { value: "ollama", label: "Ollama" },
                                    ]}
                                    onChange={(val) => setSearchProvider(val === "ollama" ? "ollama" : "huggingface")}
                                    className="w-full sm:w-[160px]"
                                    buttonClassName="w-full justify-between rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-4 py-2 text-xs text-[color:var(--text-primary)] hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)]"
                                    renderButton={(opt) => <span className="flex-1 truncate text-left text-[color:var(--text-primary)] uppercase tracking-wider text-[10px]">{opt?.label ?? "Provider"}</span>}
                                />
                                <Button onClick={handleSearch} disabled={searchResults.loading || !searchQuery.trim()} className="rounded-full px-6 text-xs" size="sm" variant="secondary">
                                    {searchResults.loading ? t("models.search.searching") : t("models.search.button")}
                                </Button>
                            </div>
                        </div>
                        {searchResults.error && <p className="mt-4 text-sm text-amber-200">{searchResults.error}</p>}
                        {searchResults.performed && !searchResults.loading && searchResults.data.length === 0 && !searchResults.error && (
                            <p className="mt-4 text-sm text-[color:var(--ui-muted)]">{t("models.ui.noResults", { query: searchQuery })}</p>
                        )}
                        {searchResults.data.length > 0 && (
                            <div className="mt-6 grid gap-4 lg:grid-cols-2">
                                {searchResults.data.map((model: ModelCatalogEntry) => {
                                    const enriched = enrichCatalogModel(model, trainableModels);
                                    return (
                                        <EnrichedCatalogCard
                                            key={`${model.provider}-${model.model_name}`}
                                            model={enriched}
                                            actionLabel={t("models.actions.install")}
                                            pending={pendingActions[`install:${model.provider}:${model.model_name}`]}
                                            onAction={() => handleInstall(model)}
                                        />
                                    );
                                })}
                            </div>
                        )}
                    </div>
                )}
            </div>
        </section>
    );
}

interface NewsSectionProps {
    readonly newsCollapsed: ModelsViewerLogic["newsCollapsed"];
    readonly setNewsCollapsed: ModelsViewerLogic["setNewsCollapsed"];
    readonly newsHf: ModelsViewerLogic["newsHf"];
    readonly refreshNews: ModelsViewerLogic["refreshNews"];
    readonly newsSort: ModelsViewerLogic["newsSort"];
    readonly setNewsSort: ModelsViewerLogic["setNewsSort"];
    readonly language: ModelsViewerLogic["language"];
    readonly papersCollapsed: ModelsViewerLogic["papersCollapsed"];
    readonly setPapersCollapsed: ModelsViewerLogic["setPapersCollapsed"];
    readonly papersHf: ModelsViewerLogic["papersHf"];
    readonly refreshPapers: ModelsViewerLogic["refreshPapers"];
    readonly t: ModelsViewerLogic["t"];
}

export function NewsSection({
    newsCollapsed, setNewsCollapsed, newsHf, refreshNews, newsSort, setNewsSort, language,
    papersCollapsed, setPapersCollapsed, papersHf, refreshPapers,
    t
}: NewsSectionProps) {
    const sortedNews = newsSort === "oldest" ? [...newsHf.items].reverse() : newsHf.items;
    const sortedPapers = newsSort === "oldest" ? [...papersHf.items].reverse() : papersHf.items;

    const renderNewsBody = () => {
        if (newsHf.loading && !newsHf.items.length) {
            return <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>;
        }
        if (newsHf.error && !newsHf.items.length) {
            return <p className="text-xs text-amber-200/70">{newsHf.error}</p>;
        }
        if (newsHf.items.length === 0) {
            return <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.noData")}</p>;
        }
        return (
            <div className="flex flex-col">
                {sortedNews.slice(0, 5).map((item: NewsItem) => (
                    <div key={buildNewsItemKey(item, "news")} className="flex flex-col gap-1.5 border-b border-[color:var(--ui-border)] py-2.5 last:border-b-0 last:pb-0 first:pt-0 sm:flex-row sm:items-center sm:justify-between sm:gap-3">
                        <p className="line-clamp-2 min-w-0 break-words text-sm font-medium text-[color:var(--text-primary)] sm:line-clamp-1 sm:flex-1">{item.title || "Nowa publikacja"}</p>
                        <div className="flex items-center justify-between gap-3 sm:shrink-0 sm:gap-4">
                            <span className="text-[10px] tabular-nums text-[color:var(--ui-muted)] whitespace-nowrap">{formatDateTime(item.published_at, language, "news")}</span>
                            {item.url && <a className="console-action rounded-full border border-[color:var(--ui-border)] px-2.5 py-0.5 text-[9px] uppercase tracking-[0.1em] text-[color:var(--ui-muted)] hover:border-[color:var(--ui-border-strong)] hover:text-[color:var(--text-primary)]" href={item.url} target="_blank" rel="noreferrer">{t("models.ui.view")}</a>}
                        </div>
                    </div>
                ))}
            </div>
        );
    };

    const renderPapersBody = () => {
        if (papersHf.loading && !papersHf.items.length) {
            return <p className="col-span-full text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>;
        }
        if (papersHf.error && !papersHf.items.length) {
            return <p className="col-span-full text-xs text-amber-200/70">{papersHf.error}</p>;
        }
        if (papersHf.items.length === 0) {
            return <p className="col-span-full text-xs text-[color:var(--ui-muted)]">{t("models.ui.noData")}</p>;
        }
        return sortedPapers.slice(0, 3).map((item: NewsItem) => (
            <div key={buildNewsItemKey(item, "paper")} className="console-panel flex h-full flex-col rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4 text-sm">
                <p className="text-sm font-semibold text-[color:var(--text-primary)] line-clamp-2">{item.title || t("models.sections.papers.defaultTitle")}</p>
                <p className="mt-2 text-[11px] text-[color:var(--ui-muted)] line-clamp-3 leading-relaxed">{item.summary || t("models.sections.papers.noPreview")}</p>
                <div className="mt-auto pt-4 flex items-center justify-between text-[10px] text-[color:var(--ui-muted)]">
                    <span>{formatDateTime(item.published_at, language, "news")}</span>
                    {item.url && <a className="console-action rounded-full border border-[color:var(--ui-border)] px-3 py-1 text-[9px] uppercase tracking-[0.1em] text-[color:var(--ui-muted)] hover:border-[color:var(--ui-border-strong)] hover:text-[color:var(--text-primary)]" href={item.url} target="_blank" rel="noreferrer">{t("models.ui.view")}</a>}
                </div>
            </div>
        ));
    };

    return (
        <section className="grid min-w-0 grid-cols-1 gap-10">
            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4 shadow-card sm:p-6">
                <SectionHeader
                    title={t("models.sections.news.title")}
                    subtitle={t("models.sections.news.subtitle")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={newsHf.loading}
                    onAction={refreshNews}
                    badge={newsHf.stale ? t("models.ui.offlineCache") : undefined}
                    isCollapsed={newsCollapsed}
                    onToggle={() => setNewsCollapsed(!newsCollapsed)}
                    extra={
                        <div className="flex items-center gap-3">
                            <span className="text-[10px] uppercase tracking-[0.2em] text-[color:var(--ui-muted)] whitespace-nowrap">{t("models.ui.sort")}</span>
                            <select
                                className="h-7 rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-3 text-[10px] text-[color:var(--text-primary)] outline-none hover:border-[color:var(--ui-border-strong)]"
                                value={newsSort}
                                onChange={(e) => setNewsSort(e.target.value as "newest" | "oldest")}
                            >
                                <option value="newest">{t("models.ui.newest")}</option>
                                <option value="oldest">{t("models.ui.oldest")}</option>
                            </select>
                        </div>
                    }
                />
                {newsHf.loading && newsHf.items.length > 0 && (
                    <output className="mt-2 block text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</output>
                )}
                {newsHf.error && newsHf.items.length > 0 && (
                    <output className="mt-2 block text-xs text-amber-200/70">{newsHf.error}</output>
                )}
                {!newsCollapsed && (
                    <div className="console-panel mt-5 rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                        {renderNewsBody()}
                    </div>
                )}
            </div>

            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4 shadow-card sm:p-6">
                <SectionHeader
                    title={t("models.sections.papers.title")}
                    subtitle={t("models.sections.papers.subtitle")}
                    actionLabel={t("models.sections.papers.refreshAction")}
                    actionDisabled={papersHf.loading}
                    onAction={refreshPapers}
                    badge={papersHf.stale ? t("models.ui.offlineCache") : undefined}
                    isCollapsed={papersCollapsed}
                    onToggle={() => setPapersCollapsed(!papersCollapsed)}
                />
                {papersHf.loading && papersHf.items.length > 0 && (
                    <output className="mt-2 block text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</output>
                )}
                {papersHf.error && papersHf.items.length > 0 && (
                    <output className="mt-2 block text-xs text-amber-200/70">{papersHf.error}</output>
                )}
                {!papersCollapsed && (
                    <div className="mt-5 grid gap-4 lg:grid-cols-3">
                        {renderPapersBody()}
                    </div>
                )}
            </div>
        </section>
    );
}

interface RecommendedAndCatalogProps {
    readonly trendingCollapsed: ModelsViewerLogic["trendingCollapsed"];
    readonly setTrendingCollapsed: ModelsViewerLogic["setTrendingCollapsed"];
    readonly trendingHf: ModelsViewerLogic["trendingHf"];
    readonly trendingOllama: ModelsViewerLogic["trendingOllama"];
    readonly refreshTrending: ModelsViewerLogic["refreshTrending"];
    readonly catalogCollapsed: ModelsViewerLogic["catalogCollapsed"];
    readonly setCatalogCollapsed: ModelsViewerLogic["setCatalogCollapsed"];
    readonly catalogHf: ModelsViewerLogic["catalogHf"];
    readonly catalogOllama: ModelsViewerLogic["catalogOllama"];
    readonly refreshCatalog: ModelsViewerLogic["refreshCatalog"];
    readonly handleInstall: ModelsViewerLogic["handleInstall"];
    readonly pendingActions: ModelsViewerLogic["pendingActions"];
    readonly trainableModels: ModelsViewerLogic["trainableModels"];
    readonly t: ModelsViewerLogic["t"];
}

export function RecommendedAndCatalog({
    trendingCollapsed, setTrendingCollapsed, trendingHf, trendingOllama, refreshTrending,
    catalogCollapsed, setCatalogCollapsed, catalogHf, catalogOllama, refreshCatalog,
    handleInstall, pendingActions, trainableModels,
    t
}: RecommendedAndCatalogProps) {
    return (
        <div className="flex flex-col gap-10">
            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 shadow-card">
                <SectionHeader
                    title={t("models.sections.recommended.title")}
                    subtitle={t("models.sections.recommended.subtitle")}
                    description={t("models.sections.recommended.description")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={trendingHf.loading || trendingOllama.loading}
                    onAction={refreshTrending}
                    isCollapsed={trendingCollapsed}
                    onToggle={() => setTrendingCollapsed(!trendingCollapsed)}
                />
                {!trendingCollapsed && (
                    <div className="mt-5 grid gap-6 lg:grid-cols-2">
                        {[{ label: 'Ollama', res: trendingOllama }, { label: 'HuggingFace', res: trendingHf }].map(p => (
                            <div key={p.label} className="flex flex-col gap-4">
                                <div className="flex items-center justify-between">
                                    <h3 className="text-xs uppercase tracking-widest text-[color:var(--ui-muted)] font-semibold">{p.label}</h3>
                                    {p.res.stale && <Badge tone="warning" className="text-[9px]">{t("models.ui.offlineCache")}</Badge>}
                                </div>
                                {p.res.loading ? <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p> : (
                                    <div className="grid gap-4">
                                        {p.res.data.slice(0, 4).map((m: ModelCatalogEntry) => {
                                            const enriched = enrichCatalogModel(m, trainableModels);
                                            return (
                                                <EnrichedCatalogCard
                                                    key={m.model_name}
                                                    model={enriched}
                                                    actionLabel={t("models.actions.install")}
                                                    pending={pendingActions[`install:${m.provider}:${m.model_name}`]}
                                                    onAction={() => handleInstall(m)}
                                                />
                                            );
                                        })}
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                )}
            </div>

            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 shadow-card">
                <SectionHeader
                    title={t("models.sections.catalog.title")}
                    subtitle={t("models.sections.catalog.subtitle")}
                    description={t("models.sections.catalog.description")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={catalogHf.loading || catalogOllama.loading}
                    onAction={refreshCatalog}
                    isCollapsed={catalogCollapsed}
                    onToggle={() => setCatalogCollapsed(!catalogCollapsed)}
                />
                {!catalogCollapsed && (
                    <div className="mt-5 grid gap-6 lg:grid-cols-2">
                        {[{ label: 'Ollama', res: catalogOllama }, { label: 'HuggingFace', res: catalogHf }].map(p => (
                            <div key={p.label} className="flex flex-col gap-4">
                                <h3 className="text-xs uppercase tracking-widest text-[color:var(--ui-muted)] font-semibold">{p.label}</h3>
                                {p.res.loading ? <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p> : (
                                    <div className="grid gap-4">
                                        {p.res.data.slice(0, 6).map((m: ModelCatalogEntry) => {
                                            const enriched = enrichCatalogModel(m, trainableModels);
                                            return (
                                                <EnrichedCatalogCard
                                                    key={m.model_name}
                                                    model={enriched}
                                                    actionLabel={t("models.actions.install")}
                                                    pending={pendingActions[`install:${m.provider}:${m.model_name}`]}
                                                    onAction={() => handleInstall(m)}
                                                />
                                            );
                                        })}
                                    </div>
                                )}
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </div>
    );
}

interface InstalledAndOperationsProps {
    readonly installedCollapsed: ModelsViewerLogic["installedCollapsed"];
    readonly setInstalledCollapsed: ModelsViewerLogic["setInstalledCollapsed"];
    readonly installed: ModelsViewerLogic["installed"];
    readonly installedBuckets: ModelsViewerLogic["installedBuckets"];
    readonly installedModels: ModelsViewerLogic["installedModels"];
    readonly handleActivate: ModelsViewerLogic["handleActivate"];
    readonly handleRemove: ModelsViewerLogic["handleRemove"];
    readonly pendingActions: ModelsViewerLogic["pendingActions"];
    readonly operationsCollapsed: ModelsViewerLogic["operationsCollapsed"];
    readonly setOperationsCollapsed: ModelsViewerLogic["setOperationsCollapsed"];
    readonly operations: ModelsViewerLogic["operations"];
    readonly t: ModelsViewerLogic["t"];
}

export function InstalledAndOperations({
    installedCollapsed, setInstalledCollapsed, installed, installedBuckets, installedModels,
    handleActivate, handleRemove, pendingActions,
    operationsCollapsed, setOperationsCollapsed, operations,
    t
}: InstalledAndOperationsProps) {
    const allowRemoveProviders = new Set(["ollama", "huggingface"]);
    const runtimeLabels: Record<string, string> = {
        ollama: "Ollama",
        vllm: "vLLM",
        onnx: "ONNX",
        other: t("models.sections.installed.other"),
    };
    const providerSections = Object.entries(installedBuckets).map(([provider, data]) => ({
        provider,
        label: runtimeLabels[provider] ?? provider.toUpperCase(),
        data,
    }));
    const installedBadge = installed.error ? t("models.status.engine.unverified") : t("models.sections.installed.count", { count: installedModels.length });

    const renderOperationsBody = () => {
        if (operations.loading) {
            return <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>;
        }
        if (operations.data?.operations?.length) {
            return operations.data.operations.map((op: ModelOperation) => (
                <OperationRow key={op.operation_id} op={op} />
            ));
        }
        return <p className="text-xs text-[color:var(--ui-muted)]">{t("models.sections.operations.noOperations")}</p>;
    };

    return (
        <div className="flex flex-col gap-10">
            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 shadow-card">
                <SectionHeader
                    title={t("models.sections.installed.title")}
                    subtitle={t("models.sections.installed.subtitle")}
                    badge={installedBadge}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={installed.loading}
                    onAction={installed.refresh}
                    isCollapsed={installedCollapsed}
                    onToggle={() => setInstalledCollapsed(!installedCollapsed)}
                />
                {!installedCollapsed && (
                    <div className="mt-5 space-y-6">
                        {installed.error && <p role="alert" className="text-sm text-amber-300">{t("models.sections.installed.fetchError")}</p>}
                        {installed.loading && !installed.data ? <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p> : (
                            <>
                                {providerSections.length === 0 && (
                                    <p className="text-[11px] text-[color:var(--ui-muted)]">{t("models.sections.installed.noModels")}</p>
                                )}
                                <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-4">
                                    {providerSections.map(p => (
                                        <div key={p.label} className="console-box rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-3">
                                            <div className="mb-2 flex items-center justify-between">
                                                <p className="text-sm font-semibold uppercase tracking-[0.18em] text-[color:var(--text-primary)]">{p.label}</p>
                                                <div className="flex items-center gap-2">
                                                    {p.provider !== "other" && <Badge tone={installed.data?.engine_statuses?.[p.provider]?.status === "online" ? "success" : "neutral"} className="text-[9px]">{t(`models.status.engine.${installed.data?.engine_statuses?.[p.provider]?.status ?? "unverified"}`)}</Badge>}
                                                    <Badge tone="neutral" className="text-[9px]">{p.data.length}</Badge>
                                                </div>
                                            </div>
                                            <div className="space-y-2">
                                                {p.data.length ? p.data.map((m: ModelInfo) => (
                                                    <InstalledCard
                                                        key={`${m.provider}:${m.name}:${m.path ?? ""}:${m.revision ?? ""}`} model={m}
                                                        pendingActivate={pendingActions[`activate:${m.name}`]}
                                                        pendingRemove={pendingActions[`remove:${m.name}`]}
                                                        onActivate={() => handleActivate(m)}
                                                        onRemove={allowRemoveProviders.has(m.provider ?? m.source ?? "") ? () => handleRemove(m) : undefined}
                                                        allowRemoveProviders={allowRemoveProviders}
                                                    />
                                                )) : <p className="text-[11px] text-[color:var(--ui-muted)]">{t("models.sections.installed.noModels")}</p>}
                                            </div>
                                        </div>
                                    ))}
                                </div>
                            </>
                        )}
                    </div>
                )}
            </div>

            <div className="console-panel rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 shadow-card">
                <SectionHeader
                    title={t("models.sections.operations.title")}
                    subtitle={t("models.sections.operations.subtitle")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={operations.loading}
                    onAction={operations.refresh}
                    isCollapsed={operationsCollapsed}
                    onToggle={() => setOperationsCollapsed(!operationsCollapsed)}
                />
                {!operationsCollapsed && (
                    <div className="mt-5 flex flex-col gap-3">
                        {renderOperationsBody()}
                    </div>
                )}
            </div>
        </div>
    );
}

export function RemoteModelsSection(props: Readonly<ModelsViewerLogic>) {
    const {
        t,
        remoteProviders,
        remoteProvidersLoading,
        remoteProvidersError,
        fetchRemoteProviders,
        remoteProviderActions,
        remoteProviderActionError,
        manageRemoteProvider,
        connectVastProvider,
        remoteCatalog,
        remoteCatalogLoading,
        remoteCatalogError,
        remoteCatalogRefreshedAt,
        remoteCatalogSource,
        fetchRemoteCatalog,
        handleActivateRuntimeModel,
        pendingActions,
        remoteBindings,
        remoteBindingsLoading,
        remoteBindingsError,
        fetchRemoteBindings,
    } = props;

    const [selectedProvider, setSelectedProvider] = React.useState<string | null>(null);

    // Fetch catalog when provider is selected
    React.useEffect(() => {
        if (selectedProvider) {
            fetchRemoteCatalog(selectedProvider);
        }
    }, [selectedProvider, fetchRemoteCatalog]);

    return (
        <div className="space-y-10">
            {/* Provider Status Section */}
            <div className="console-panel w-full rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 text-sm text-[color:var(--text-primary)] shadow-card">
                <SectionHeader
                    title={t("models.sections.remote.providerStatus.title")}
                    subtitle={t("models.sections.remote.providerStatus.subtitle")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={remoteProvidersLoading}
                    onAction={fetchRemoteProviders}
                />
                <div className="mt-5 space-y-3">
                    {remoteProvidersLoading && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>
                    )}
                    {remoteProvidersError && (
                        <Badge tone="danger">{remoteProvidersError}</Badge>
                    )}
                    {!remoteProvidersLoading && !remoteProvidersError && remoteProviders.length === 0 && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.sections.remote.providerStatus.noProviders")}</p>
                    )}
                    {remoteProviderActionError && <Badge tone="danger">{remoteProviderActionError}</Badge>}
                    {remoteProviders.map((provider) => <RemoteProviderCard key={provider.provider} provider={provider} pending={Boolean(remoteProviderActions[provider.provider])} manage={manageRemoteProvider} connectVast={connectVastProvider} t={t} />)}
                </div>
            </div>

            {/* Remote Models Catalog Section */}
            <div className="console-panel w-full rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 text-sm text-[color:var(--text-primary)] shadow-card">
                <SectionHeader
                    title={t("models.sections.remote.catalog.title")}
                    subtitle={t("models.sections.remote.catalog.subtitle")}
                />
                <div className="mt-4 flex items-center gap-3">
                    <span className="whitespace-nowrap text-[11px] uppercase tracking-[0.3em] text-[color:var(--ui-muted)]">
                        {t("models.sections.remote.catalog.provider")}
                    </span>
                    <SelectMenu
                        value={selectedProvider || ""}
                        options={[
                            { value: "openai", label: "OpenAI" },
                            { value: "google", label: "Google" },
                            { value: "vast_ollama", label: "VAST · Ollama" },
                        ]}
                        onChange={(val) => setSelectedProvider(val || null)}
                        placeholder={t("models.runtime.select")}
                        className="w-[180px]"
                        buttonClassName="w-full justify-between rounded-full border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] px-3 py-1.5 text-xs font-medium normal-case tracking-normal text-[color:var(--text-primary)] hover:border-[color:var(--ui-border-strong)] hover:bg-[color:var(--ui-surface-hover)]"
                        renderButton={(opt) => <span className="flex-1 truncate text-left">{opt?.label ?? t("models.runtime.select")}</span>}
                        renderOption={(opt) => <span className="w-full text-left text-sm normal-case tracking-normal text-[color:var(--text-primary)]">{opt.label}</span>}
                    />
                </div>
                <div className="mt-5 space-y-3">
                    {remoteCatalogLoading && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>
                    )}
                    {remoteCatalogError && (
                        <Badge tone="danger">{remoteCatalogError}</Badge>
                    )}
                    {!remoteCatalogLoading && !remoteCatalogError && remoteCatalog.length === 0 && selectedProvider && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.sections.remote.catalog.noModels")}</p>
                    )}
                    {remoteCatalog.map((model) => (
                        <div key={model.id} className="console-panel flex items-start justify-between rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                            <div className="flex-1">
                                <div className="flex items-center gap-3">
                                    <span className="text-sm font-medium">{chatModelLabel(model.name, undefined, model.provider, t("models.status.unresolvedVariant"))}</span>
                                    <Badge tone="neutral" className="text-[10px]">{model.provider}</Badge>
                                </div>
                                {model.model_alias && (
                                    <p className="mt-1 text-xs text-[color:var(--ui-muted)]">{model.model_alias}</p>
                                )}
                                <div className="mt-2 flex flex-wrap gap-1.5">
                                    {model.capabilities.map((cap) => (
                                        <Badge key={cap} tone="success" className="text-[10px]">
                                            {cap}
                                        </Badge>
                                    ))}
                                </div>
                            </div>
                            <Button
                                size="sm"
                                variant="secondary"
                                className="ml-4 shrink-0 rounded-full px-4"
                                disabled={!isSelectableChatModel({name:model.id,provider:model.provider}) || !selectedProvider || pendingActions[`activate:${selectedProvider}:${model.id}`] || Boolean(remoteProviderActions[selectedProvider]) || ((selectedProvider === "openrouter" || selectedProvider === "vast_ollama") && !remoteProviders.some((provider) => provider.provider === selectedProvider && provider.enabled && provider.available))}
                                onClick={async () => {
                                    if (!selectedProvider) return;
                                    await handleActivateRuntimeModel(selectedProvider, model.id);
                                    await fetchRemoteProviders();
                                }}
                            >
                                {t("models.actions.activate")}
                            </Button>
                        </div>
                    ))}
                    {remoteCatalogRefreshedAt && remoteCatalogSource && (
                        <div className="mt-3 flex items-center justify-between text-xs text-[color:var(--ui-muted)]">
                            <span>{t("models.sections.remote.catalog.source")}: {remoteCatalogSource}</span>
                            <span>{t("models.sections.remote.catalog.refreshed")}: {formatDateTime(remoteCatalogRefreshedAt)}</span>
                        </div>
                    )}
                </div>
            </div>

            {/* Connectivity Map Section */}
            <div className="console-panel w-full rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 text-sm text-[color:var(--text-primary)] shadow-card">
                <SectionHeader
                    title={t("models.sections.remote.connectivity.title")}
                    subtitle={t("models.sections.remote.connectivity.subtitle")}
                    actionLabel={t("models.ui.refresh")}
                    actionDisabled={remoteBindingsLoading}
                    onAction={fetchRemoteBindings}
                />
                <div className="mt-5">
                    {remoteBindingsLoading && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.ui.loading")}</p>
                    )}
                    {remoteBindingsError && (
                        <Badge tone="danger">{remoteBindingsError}</Badge>
                    )}
                    {!remoteBindingsLoading && !remoteBindingsError && remoteBindings.length === 0 && (
                        <p className="text-xs text-[color:var(--ui-muted)]">{t("models.sections.remote.connectivity.noBindings")}</p>
                    )}
                    {!remoteBindingsLoading && !remoteBindingsError && remoteBindings.length > 0 && (
                        <div className="overflow-x-auto">
                            <table className="w-full border-collapse">
                                <thead>
                                    <tr className="border-b border-[color:var(--ui-border)]">
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.service")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.endpoint")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.method")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.provider")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.model")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.routing")}
                                        </th>
                                        <th className="px-3 py-2 text-left text-xs uppercase tracking-wider text-[color:var(--ui-muted)]">
                                            {t("models.sections.remote.connectivity.status")}
                                        </th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {remoteBindings.map((binding) => (
                                        <tr
                                            key={`${binding.service_id}:${binding.endpoint}:${binding.http_method}:${binding.provider}:${binding.model}`}
                                            className="border-b border-[color:var(--ui-border)] hover:bg-[color:var(--ui-surface)]"
                                        >
                                            <td className="px-3 py-3 text-xs">{binding.service_id}</td>
                                            <td className="px-3 py-3 text-xs font-mono">{binding.endpoint}</td>
                                            <td className="px-3 py-3 text-xs">
                                                <Badge tone="neutral" className="text-[10px]">{binding.http_method}</Badge>
                                            </td>
                                            <td className="px-3 py-3 text-xs capitalize">{binding.provider}</td>
                                            <td className="px-3 py-3 text-xs">{binding.model}</td>
                                            <td className="px-3 py-3 text-xs">
                                                <Badge tone="neutral" className="text-[10px]">{binding.routing_mode}</Badge>
                                                {binding.fallback_order && binding.fallback_order.length > 0 && (
                                                    <span className="ml-2 text-[10px] text-[color:var(--ui-muted)]">
                                                        ({binding.fallback_order.join(" → ")})
                                                    </span>
                                                )}
                                            </td>
                                            <td className="px-3 py-3 text-xs">
                                                <Badge tone={binding.status === "active" ? "success" : "neutral"}>
                                                    {binding.status}
                                                </Badge>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </div>
            </div>

            {/* Policy/Runtime Section */}
            <div className="console-panel w-full rounded-[24px] border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-6 text-sm text-[color:var(--text-primary)] shadow-card">
                <SectionHeader
                    title={t("models.sections.remote.policy.title")}
                    subtitle={t("models.sections.remote.policy.subtitle")}
                />
                <div className="mt-5 space-y-3">
                    <div className="console-panel flex items-center justify-between rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                        <span className="text-sm">{t("models.sections.remote.policy.localFirst")}</span>
                        <Badge tone="success">Enabled</Badge>
                    </div>
                    <div className="console-panel flex items-center justify-between rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                        <span className="text-sm">{t("models.sections.remote.policy.fallback")}</span>
                        <span className="text-xs text-[color:var(--ui-muted)]">ollama → vllm → openai → google</span>
                    </div>
                    <div className="console-panel flex items-center justify-between rounded-2xl border border-[color:var(--ui-border)] bg-[color:var(--ui-surface)] p-4">
                        <span className="text-sm">{t("models.sections.remote.policy.rateClass")}</span>
                        <Badge tone="neutral">Standard</Badge>
                    </div>
                </div>
            </div>
        </div>
    );
}
