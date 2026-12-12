"use client";

import Link from "next/link";
import { useState } from "react";
import { InventoryRow, LOW_STOCK, Shelf, ShelfNode, StockLevel, correctInventoryName, nodeLabel, stockLevel, timeAgo } from "@/lib/api";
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

function ProductName({ row }: { row: InventoryRow }) {
  const { refresh } = useShelfEye();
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
    <>
      <div className="product-name-row">
        <span className="product-name">{row.name}</span>
        <button type="button" className="icon-btn" title="Edit product name"
          aria-label={`Edit name for ${row.name}`} onClick={() => setDraft(row.name)} disabled={busy}>
          <PencilIcon size={15} />
        </button>
      </div>
      {row.name_reference && (
        <a className="link product-label" href={row.name_reference} target="_blank" rel="noopener noreferrer">Name reference</a>
      )}
      {row.label_confirmed && row.label_text && row.label_text !== row.name && (
        <div className="product-label">Read on box · {row.label_text}</div>
      )}
      {!row.label_confirmed && !row.name_corrected && !row.name_reference && row.label_text && row.label_text !== row.name && (
        <div className="product-label">Unverified camera text · {row.label_text}</div>
      )}
    </>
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

function ShelfSection({ group, visible }: { group: Group; visible: InventoryRow[] }) {
  const low = group.rows.filter((r) => r.count <= LOW_STOCK).length;
  const summary = group.rows.length
    ? `${group.rows.length} product${group.rows.length === 1 ? "" : "s"}${low ? ` · ${low} need restocking` : ""}`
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

  const groups = groupRows(rows, shelves, nodes);
  const activeKey = groups.some((g) => g.key === groupKey) ? groupKey : "";
  const shown = groups.filter((g) => !activeKey || g.key === activeKey);

  const q = query.trim().toLowerCase();
  const visibleRows = (group: Group) =>
    group.rows
      .filter((r) => matchesFilter(stockLevel(r.count), filter))
      .filter((r) => !q || r.name.toLowerCase().includes(q) || r.label_text.toLowerCase().includes(q))
      .sort((a, b) => a.count - b.count || a.name.localeCompare(b.name)); // lowest stock first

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
              placeholder="Search products or label text…"
              aria-label="Search products"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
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
      ) : !groups.length ? (
        <div className="card">
          <EmptyState icon={<BoxIcon />} title="No products yet">
            Products appear here once a node sends its first count.
          </EmptyState>
        </div>
      ) : (
        shown.map((g) => <ShelfSection key={g.key} group={g} visible={visibleRows(g)} />)
      )}
    </div>
  );
}
