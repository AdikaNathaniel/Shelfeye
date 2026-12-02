"use client";

import { useEffect, useState } from "react";
import { useShelfEye } from "@/components/DataProvider";
import { ActivityIcon } from "@/components/Icons";
import { EmptyState, EventList } from "@/components/ui";

type Filter = "all" | "taken" | "added";

const PAGE_SIZE = 20;

/** Page numbers to show: the first, the last, and the ones around the current page, with gaps as "…". */
function pageNumbers(current: number, total: number): (number | "…")[] {
  const pages: (number | "…")[] = [];
  for (let p = 1; p <= total; p++) {
    if (p === 1 || p === total || Math.abs(p - current) <= 1) pages.push(p);
    else if (pages[pages.length - 1] !== "…") pages.push("…");
  }
  return pages;
}

function Pagination({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  return (
    <nav className="pagination" aria-label="Pages">
      <button className="btn" onClick={() => onPage(page - 1)} disabled={page <= 1}>‹ Newer</button>
      <div className="pagination-pages">
        {pageNumbers(page, pages).map((p, i) =>
          p === "…" ? (
            <span key={`gap${i}`} className="pagination-gap">…</span>
          ) : (
            <button key={p} className={`btn${p === page ? " btn-soft" : " btn-ghost"}`} aria-current={p === page ? "page" : undefined}
                    onClick={() => onPage(p)}>
              {p}
            </button>
          ),
        )}
      </div>
      <span className="pagination-short">Page {page} of {pages}</span>
      <button className="btn" onClick={() => onPage(page + 1)} disabled={page >= pages}>Older ›</button>
    </nav>
  );
}

export default function ActivityPage() {
  const { data } = useShelfEye();
  const [filter, setFilter] = useState<Filter>("all");
  const [shelfId, setShelfId] = useState(""); // "" means all shelves
  const [page, setPage] = useState(1);

  useEffect(() => setPage(1), [filter, shelfId]); // a new filter starts from the newest

  const events = data?.events ?? [];
  const shelves = data?.shelves ?? [];
  const activeShelf = shelves.find((s) => String(s.id) === shelfId) ?? null;
  const visible = events
    .filter((e) => filter === "all" || (filter === "taken" ? e.delta < 0 : e.delta > 0))
    .filter((e) => !activeShelf || e.node_id === activeShelf.node_id);
  const pages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const current = Math.min(page, pages); // stays valid if the list gets shorter
  const first = (current - 1) * PAGE_SIZE;
  const shown = visible.slice(first, first + PAGE_SIZE);

  function goTo(p: number) {
    setPage(p);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Stock changes</h2>
          <p>
            Newest first
            {visible.length > PAGE_SIZE && <> · showing {first + 1}–{first + shown.length} of {visible.length}</>}
          </p>
        </div>
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
          <select className="select" aria-label="Filter by shelf" value={activeShelf ? shelfId : ""} onChange={(e) => setShelfId(e.target.value)}>
            <option value="">All shelves</option>
            {shelves.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <div className="segmented" role="group" aria-label="Filter by change">
            {(["all", "taken", "added"] as Filter[]).map((f) => (
              <button key={f} aria-pressed={filter === f} onClick={() => setFilter(f)}>
                {f === "all" ? "All" : f === "taken" ? "Taken" : "Added"}
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="card-body">
        {!data ? (
          <div className="empty">Loading activity…</div>
        ) : !visible.length ? (
          <EmptyState icon={<ActivityIcon />} title={events.length ? "Nothing matches" : "No activity yet"}>
            {events.length ? "Try a different filter." : "When an item is taken or added, it shows up here."}
          </EmptyState>
        ) : (
          <>
            <EventList events={shown} groupByDay />
            {pages > 1 && <Pagination page={current} pages={pages} onPage={goTo} />}
          </>
        )}
      </div>
    </section>
  );
}
