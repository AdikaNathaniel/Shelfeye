"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { InventoryRow, InventorySearch, LOW_STOCK, Shelf, ShelfNode, StockLevel, correctInventoryName, nodeLabel, searchInventory, stockLevel, timeAgo } from "@/lib/api";
import { useShelfEye } from "./DataProvider";
import { BoxIcon, CameraIcon, PencilIcon, SearchIcon } from "./Icons";
import { EmptyState, StockPill } from "./ui";

type Filter = "all" | "low" | "out";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "low", label: "Low" },
  { value: "out", label: "Out of stock" },
];

function matchesFilter(level: StockLevel, filter: Filter) {
  if (filter === "all") return true;
  if (filter === "out") return level === "out";
  return level !== "ok"; // "Low" includes out-of-stock items, which are the lowest of all
}

type Group = { key: string; name: string; nodeId: string | null; shelfName?: string; rows: InventoryRow[] };

function groupRows(rows: InventoryRow[], shelves: Shelf[], nodes: ShelfNode[]): Group[] {
  const nodeById = new Map(nodes.map((node) => [node.node_id, node]));
  const shelfByNode = new Map(shelves.map((shelf) => [shelf.node_id, shelf]));
  const nodeIds = new Set([...nodeById.keys(), ...rows.map((row) => row.node_id)]);
  for (const shelf of shelves) {
    if (shelf.node_id) nodeIds.add(shelf.node_id);
  }
  const numberFor = (id: string) => nodeById.get(id)?.number ?? Number.MAX_SAFE_INTEGER;
  const orderedIds = [...nodeIds].sort((a, b) => numberFor(a) - numberFor(b) || a.localeCompare(b));
  const groups: Group[] = orderedIds.map((nodeId) => ({
    key: `node-${nodeId}`,
    name: nodeLabel(nodeById.get(nodeId) ?? { node_id: nodeId }),
    nodeId,
    shelfName: shelfByNode.get(nodeId)?.name,
    rows: rows.filter((row) => row.node_id === nodeId),
  }));
  return groups.concat(shelves.filter((shelf) => !shelf.node_id).map((shelf) => ({
    key: `shelf-${shelf.id}`, name: shelf.name, nodeId: null, rows: [],
  })));
}

function displayProductName(row: InventoryRow) {
  if (row.display_name) return row.display_name;
  if (row.label_confirmed && !row.name_corrected) {
    return row.label_text.trim() || row.name;
  }
  return row.name;
}

function ProductName({ row }: { row: InventoryRow }) {
  const { refresh } = useShelfEye();
  const name = displayProductName(row);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!draft?.trim()) return;
    setBusy(true);
    setError("");
    try {
      await correctInventoryName(row, draft.trim());
      setDraft(null);
      await refresh().catch(() => {});
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to save the product name.");
    } finally {
      setBusy(false);
    }
  }

  return draft === null ? (
    <div className="product-name-row">
      <span className="product-name">{name}</span>
      <button type="button" className="icon-btn" title="Edit product name"
        aria-label={`Edit name for ${name}`} onClick={() => setDraft(name)} disabled={busy}>
        <PencilIcon size={15} />
      </button>
    </div>
  ) : (
    <form className="product-name-edit" onSubmit={save}>
      <input className="input" value={draft} onChange={(event) => setDraft(event.target.value)}
        aria-label="Product name" maxLength={160} autoFocus disabled={busy} />
      <button className="btn btn-soft btn-small" type="submit" disabled={busy || !draft.trim()}>
        {busy ? "Saving…" : "Save"}
      </button>
      <button className="btn btn-ghost btn-small" type="button" disabled={busy} onClick={() => { setDraft(null); setError(""); }}>Cancel</button>
      {error && <span className="product-label" role="alert">{error}</span>}
    </form>
  );
}

function ShelfSection({ group, visible, searching }: { group: Group; visible: InventoryRow[]; searching: boolean }) {
  const summarizedRows = searching ? visible : group.rows;
  const low = summarizedRows.filter((r) => r.count <= LOW_STOCK).length;
  const summary = summarizedRows.length
    ? `${summarizedRows.length} product${summarizedRows.length === 1 ? "" : "s"}${low ? ` · ${low} need restocking` : ""}`
    : "No products yet";

  return (
    <section className="card shelf-section">
      <div className="card-head">
        <div>
          <h2>{group.name}</h2>
          <p>{summary}</p>
        </div>
        {group.nodeId && (
          <span className="tag" title={group.shelfName ? "Assigned shelf" : undefined}>
            <CameraIcon size={13} /> {group.shelfName ?? "Not on a shelf yet"}
          </span>
        )}
      </div>

      {!group.nodeId ? (
        <EmptyState icon={<CameraIcon />} title="No node on this shelf yet">
          Assign a node to {group.name} in <Link href="/settings" className="link">Settings</Link> and its products will appear here.
        </EmptyState>
      ) : !group.rows.length ? (
        <EmptyState icon={<BoxIcon />} title="Waiting for the first count">
          Products appear here as soon as {group.name} sends its first count.
        </EmptyState>
      ) : !visible.length ? (
        <div className="empty small">No products on this shelf match your search or filter.</div>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Product</th><th>Status</th><th className="num">Count</th><th>Last updated</th></tr>
            </thead>
            <tbody>
              {visible.map((r) => (
                <tr key={`${r.node_id}/${r.source_name ?? r.name}`}>
                  <td className="product">
                    <ProductName row={r} />
                  </td>
                  <td><StockPill level={stockLevel(r.count)} /></td>
                  <td className="num">{r.count}</td>
                  <td className="muted" title={new Date(r.updated_at).toLocaleString()}>{timeAgo(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

type Props = { rows: InventoryRow[]; shelves: Shelf[]; nodes: ShelfNode[]; loading: boolean };

export default function InventoryTable({ rows, shelves, nodes, loading }: Props) {
  const [query, setQuery] = useState("");
  const [groupKey, setGroupKey] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState<{ query: string; matches: InventorySearch | null }>();
  const q = query.trim();

  useEffect(() => {
    if (loading || !q) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const matches = await searchInventory(q, controller.signal);
        if (!controller.signal.aborted) setSearch({ query: q, matches });
      } catch {
        if (!controller.signal.aborted) setSearch({ query: q, matches: null });
      }
    }, 180);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q, loading, rows, shelves, nodes]);

  const groups = groupRows(rows, shelves, nodes);
  const activeKey = groups.some((g) => g.key === groupKey) ? groupKey : "";
  const currentSearch = q && search?.query === q ? search : undefined;
  const matches = currentSearch?.matches;
  const directGroups = new Set([
    ...(matches?.node_ids ?? []).map((id) => `node-${id}`),
    ...(matches?.shelf_ids ?? []).map((id) => `shelf-${id}`),
  ]);
  const matchedRows = new Map<string, InventoryRow[]>();
  for (const row of matches?.rows ?? []) {
    const group = matchedRows.get(row.node_id) ?? [];
    group.push(row);
    matchedRows.set(row.node_id, group);
  }
  const shown = groups
    .filter((group) => !activeKey || group.key === activeKey)
    .map((group) => ({
      group,
      visible: (q ? matchedRows.get(group.nodeId ?? "") ?? [] : group.rows)
        .filter((row) => matchesFilter(stockLevel(row.count), filter))
        .sort((a, b) => a.count - b.count || displayProductName(a).localeCompare(displayProductName(b))),
    }))
    .filter(({ group, visible }) => !q || visible.length > 0 || directGroups.has(group.key));

  return (
    <div className="inventory">
      <section className="card">
        <div className="card-head">
          <div>
            <h2>All products</h2>
            <p>Grouped by node, lowest stock first</p>
          </div>
          <div className="segmented" role="group" aria-label="Filter by stock level">
            {FILTERS.map((f) => (
              <button key={f.value} aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>
                {f.label}
              </button>
            ))}
          </div>
        </div>
        <div className="toolbar">
          <div className="input-icon">
            <SearchIcon size={16} />
            <input
              className="input"
              type="search"
              placeholder="Search by product, shelf, or node number"
              aria-label="Search inventory"
              maxLength={120}
              value={query}
              onChange={(e) => {
                if (e.target.value.trim()) setGroupKey("");
                setQuery(e.target.value);
              }}
            />
          </div>
          <select className="select" aria-label="Filter by node or shelf" value={activeKey} onChange={(e) => setGroupKey(e.target.value)}>
            <option value="">All nodes and shelves</option>
            {groups.map((g) => <option key={g.key} value={g.key}>{g.shelfName ? `${g.name} (${g.shelfName})` : g.name}</option>)}
          </select>
        </div>
      </section>

      {loading ? (
        <div className="card empty">Loading stock…</div>
      ) : q && !currentSearch ? (
        <div className="card empty" role="status">Searching inventory…</div>
      ) : currentSearch && !matches ? (
        <div className="card empty" role="status">Couldn&apos;t search inventory. Retrying…</div>
      ) : q && !shown.length ? (
        <div className="card empty" role="status">No nodes, shelves, or products match this search and stock filter.</div>
      ) : !groups.length ? (
        <div className="card">
          <EmptyState icon={<BoxIcon />} title="No products yet">
            Products appear here once a node sends its first count.
          </EmptyState>
        </div>
      ) : (
        shown.map(({ group, visible }) => <ShelfSection key={group.key} group={group} visible={visible} searching={!!q} />)
      )}
    </div>
  );
}
