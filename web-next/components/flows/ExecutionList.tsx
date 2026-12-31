import { useState } from "react";
import { Clock3, Search } from "lucide-react";
import { type ListPage, type Status, useLabels, statuses } from "./flow-data";
import { useFlowQuery } from "./use-flow-query";
import { Badge, Notice } from "./shared";

export function Counters({
  counts,
  status,
  onFilter,
}: {
  counts?: ListPage["counts"];
  status: string;
  onFilter: (value: Status | "") => void;
}) {
  const { t, number } = useLabels();
  return (
    <div className="counts">
      {statuses
        .filter((s, i) => i < 4 || counts?.[s] || status === s)
        .map((s) => (
          <button
            key={s}
            type="button"
            className="action"
            aria-pressed={status === s}
            onClick={() => onFilter(status === s ? "" : s)}
          >
            <Badge status={s} />
            <b>{counts ? number(counts[s] ?? 0) : "—"}</b>
          </button>
        ))}
      <span className="sr-only">{t("filter")}</span>
    </div>
  );
}

interface PageProps {
  page: ListPage;
  path: string;
  query: string;
  version: number;
  selected: string | null;
  select: (id: string) => void;
  seen: Set<string>;
}
function More({ cursor, ...props }: PageProps & { cursor: string }) {
  const { t } = useLabels();
  const [version, retry] = useState(0);
  const next = useFlowQuery<ListPage>(
    props.path + "&cursor=" + encodeURIComponent(cursor),
    version + props.version,
    0,
    props.query,
  );
  return (
    <>
      <Notice error={next.error} loading={!next.data} />
      {next.error && (
        <button
          type="button"
          className="action"
          onClick={() => retry((v) => v + 1)}
        >
          {t("refresh")}
        </button>
      )}
      {next.data && <Rows {...props} page={next.data} />}
    </>
  );
}
function Rows(props: PageProps) {
  const { page, selected, select } = props;
  const { t, time } = useLabels();
  const [expanded, setExpanded] = useState(false);
  const seen = new Set(props.seen);
  const items = page.items.filter((item) => !seen.has(item.request_id));
  items.forEach((item) => seen.add(item.request_id));
  return (
    <>
      {items.map((item) => (
        <button
          type="button"
          className="row"
          key={item.request_id}
          aria-pressed={selected === item.request_id}
          onClick={() => select(item.request_id)}
        >
          <strong>{item.title || "#" + item.request_id.slice(0, 8)}</strong>
          <span className="line">
            <Badge status={item.display_status} />
            <time dateTime={item.created_at}>
              {time(item.created_at, false, !props.path.includes("from="))}
            </time>
          </span>
        </button>
      ))}
      {expanded && page.next_cursor ? (
        <More {...props} cursor={page.next_cursor} seen={seen} />
      ) : (
        page.next_cursor && (
          <button
            className="action"
            type="button"
            onClick={() => setExpanded(true)}
          >
            {t("more")}
          </button>
        )
      )}
    </>
  );
}

type Props = Omit<PageProps, "page" | "seen"> & {
  page?: ListPage;
  error?: string;
  stamp?: string;
  today: boolean;
  setToday: (today: boolean) => void;
  search: string;
  setSearch: (v: string) => void;
};
export function ExecutionList({
  page,
  error,
  stamp,
  today,
  setToday,
  search,
  setSearch,
  ...rows
}: Props) {
  const { t, number } = useLabels();
  return (
    <section className="panel console-panel list" aria-label={t("executions")}>
      <header>
        <div className="line">
          <h2>
            {t("executions")} <small>{page && number(page.total)}</small>
          </h2>
          <select
            aria-label={t("range")}
            value={today ? "today" : "all"}
            onChange={(e) => setToday(e.target.value === "today")}
          >
            <option value="today">{t("today")}</option>
            <option value="all">{t("all")}</option>
          </select>
        </div>
        <label className="search">
          <Search size={16} />
          <input
            aria-label={t("search")}
            type="search"
            autoComplete="off"
            maxLength={128}
            placeholder={t("search")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
        {today && !!page?.active_outside_range && (
          <button
            className="outside"
            type="button"
            onClick={() => setToday(false)}
          >
            {t("outside")} {number(page.active_outside_range)}
          </button>
        )}
      </header>
      <div className="scroll rows">
        <Notice error={error} stamp={stamp} loading={!page} />
        {page && !page.items.length && (
          <p className="hint">
            {t(
              rows.query || rows.path.includes("status=")
                ? "noResults"
                : "empty",
            )}
          </p>
        )}
        {page && (
          <Rows
            {...rows}
            key={JSON.stringify([rows.path, rows.query])}
            page={page}
            seen={new Set()}
          />
        )}
      </div>
      <footer>
        <Clock3 size={15} />
        {t("local")}
      </footer>
    </section>
  );
}
