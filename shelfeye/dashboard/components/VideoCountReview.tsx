"use client";

import { useState } from "react";
import { CountReview, fetchCountReview, saveCountReview } from "@/lib/api";
import { useShelfEye } from "./DataProvider";
import { FormError } from "./AuthFields";

type DraftRow = { id: number; name: string; count: string; label_text: string };

export default function VideoCountReview({ nodeId, pickId, needsReview }: {
  nodeId: string; pickId: string; needsReview: boolean;
}) {
  const { refresh } = useShelfEye();
  const [review, setReview] = useState<CountReview | null>(null);
  const [rows, setRows] = useState<DraftRow[]>([]);
  const [nextId, setNextId] = useState(0);
  const [empty, setEmpty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function open() {
    setBusy(true);
    setError("");
    try {
      const result = await fetchCountReview(nodeId, pickId);
      setRows(result.items.map((item, id) => ({ ...item, id, count: String(item.count) })));
      setNextId(result.items.length);
      setEmpty(false);
      setReview(result);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to load the photo.");
    } finally {
      setBusy(false);
    }
  }

  function changeRow(id: number, changes: Partial<Omit<DraftRow, "id">>) {
    setRows((current) => current.map((row) => row.id === id ? { ...row, ...changes } : row));
  }

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!review || (!rows.length && !empty)) return;
    setBusy(true);
    setError("");
    try {
      await saveCountReview(nodeId, pickId, review.revision, rows.map((row) => ({
        name: row.name.trim(), count: Number(row.count), label_text: row.label_text.trim(),
      })), empty);
      setReview(null);
      await refresh().catch(() => {});
    } catch (error) {
      setError(error instanceof Error ? error.message : "Unable to save the reviewed count.");
    } finally {
      setBusy(false);
    }
  }

  if (!review) return (
    <div>
      <button type="button" className="btn btn-soft" disabled={busy} onClick={open}>
        {busy ? "Loading…" : needsReview ? "Review photo and count" : "Check or correct count"}
      </button>
      <FormError message={error} />
    </div>
  );

  return (
    <form className="video-count-review" aria-label="Review shelf count" onSubmit={save}>
      <a href={review.photo_url} target="_blank" rel="noopener noreferrer" title="Open full-size count photo">
        {/* The picture belongs to this exact count, including when the Shelf view is holding an older photo. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={review.photo_url} alt="Shelf photo used for this count" />
      </a>
      <p className="small muted">Check each visible package against this photo. Edit the names and quantities before saving.</p>
      {rows.map((row, index) => (
        <fieldset className="video-count-review-item" key={row.id} disabled={busy}>
          <legend>Product {index + 1}</legend>
          <label className="field">Product name
            <input className="input" value={row.name} onChange={(e) => changeRow(row.id, { name: e.target.value })}
              maxLength={160} required />
          </label>
          <label className="field">Units
            <input className="input" type="number" value={row.count} onChange={(e) => changeRow(row.id, { count: e.target.value })}
              min={1} max={500} required />
          </label>
          <label className="field">Readable label text (optional)
            <input className="input" value={row.label_text} onChange={(e) => changeRow(row.id, { label_text: e.target.value })}
              maxLength={500} />
          </label>
          <button type="button" className="btn btn-ghost btn-small" onClick={() => setRows(rows.filter((item) => item.id !== row.id))}>
            Remove product {index + 1}
          </button>
        </fieldset>
      ))}
      {!rows.length && <label className="small">
        <input type="checkbox" checked={empty} disabled={busy} onChange={(e) => setEmpty(e.target.checked)} /> The shelf is visibly empty
      </label>}
      <FormError message={error} />
      <div className="video-count-review-actions">
        <button className="btn btn-soft" type="button" disabled={busy || rows.length >= 100} onClick={() => {
          setRows([...rows, { id: nextId, name: "", count: "1", label_text: "" }]);
          setNextId(nextId + 1);
          setEmpty(false);
        }}>Add product</button>
        <button className="btn btn-primary" type="submit" disabled={busy || (!rows.length && !empty)}>
          {busy ? "Saving…" : "Save reviewed count"}
        </button>
        <button className="btn btn-ghost" type="button" disabled={busy} onClick={() => { setReview(null); setError(""); }}>Cancel</button>
      </div>
    </form>
  );
}
