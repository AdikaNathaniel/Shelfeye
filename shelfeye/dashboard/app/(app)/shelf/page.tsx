"use client";

import { useCallback, useEffect, useState } from "react";
import { BoxCorners, Removal, ShelfViewData, UnauthorizedError, clockTime, fetchShelfViews, markRemovalsSeen, timeAgo, timeAndDate } from "@/lib/api";
import { useShelfEye, useShelfName } from "@/components/DataProvider";
import { ArrowDownIcon, CheckIcon, ShelfIcon } from "@/components/Icons";
import { EmptyState } from "@/components/ui";

const REFRESH_MS = 10000;

/** Position a box (0-1000 corners) over the photo, in percent. */
function boxStyle([x0, y0, x1, y1]: BoxCorners): React.CSSProperties {
  return { left: `${x0 / 10}%`, top: `${y0 / 10}%`, width: `${(x1 - x0) / 10}%`, height: `${(y1 - y0) / 10}%` };
}

/** Taken boxes grouped by product (over one or more counts), for the list under the photo. */
function groupRemovals(removals: Removal[]) {
  const groups = new Map<string, { name: string; taken: number; from: number; to: number; at: string }>();
  for (const r of removals) {  // newest first
    const g = groups.get(r.name);
    if (!g) {
      groups.set(r.name, { name: r.name, taken: r.taken, from: r.previous, to: r.current, at: r.captured_at });
    } else {
      g.taken += r.taken;
      g.from = Math.max(g.from, r.previous); // from the highest count before to the lowest after
      g.to = Math.min(g.to, r.current);
    }
  }
  return [...groups.values()];
}

function ShelfCard({ view, onSeen }: { view: ShelfViewData; onSeen: () => Promise<void> }) {
  const shelfName = useShelfName();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const taken = view.removals.reduce((sum, r) => sum + r.taken, 0);
  const groups = groupRemovals(view.removals);

  async function seen() {
    setSaving(true);
    setError("");
    try {
      await markRemovalsSeen(view.node_id);
      await onSeen();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't save. Please try again.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card shelf-card">
      <div className="card-head">
        <div>
          <h2>
            {shelfName(view.node_id)}
            {taken > 0 && <span className="taken-badge">{taken} taken</span>}
          </h2>
          <p>
            {view.photo
              ? <>Photo from {clockTime(view.photo.captured_at)} · {timeAgo(view.photo.captured_at)}</>
              : "No photo yet"}
            {shelfName(view.node_id) !== view.node_id && <> · Camera {view.node_id}</>}
          </p>
        </div>
        <div className="shelf-actions">
          {taken > 0 && (
            <button className="btn btn-primary" onClick={seen} disabled={saving}>
              <CheckIcon size={16} /> {saving ? "Saving…" : "Seen"}
            </button>
          )}
        </div>
      </div>

      <div className="card-body">
        {view.newer_photo_waiting && (
          <p className="shelf-note">
            A newer photo is waiting. This one stays up so you can see what was taken; click <strong>Seen</strong> to move on.
          </p>
        )}
        {error && <p className="shelf-note error">{error}</p>}

        {view.photo ? (
          <div className="shelf-photo">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={view.photo.url} alt={`Shelf photo from ${shelfName(view.node_id)}`} />
            {view.marks.map((m) => (
              // Labels stay inside the photo: inside the box at the top edge, right-aligned near the right edge.
              <div key={m.id} style={boxStyle(m.box)}
                   className={`shelf-taken${m.box[1] < 80 ? " label-inside" : ""}${m.box[0] > 600 ? " label-right" : ""}`}>
                <span>{m.label} taken at {timeAndDate(m.captured_at)}</span>
              </div>
            ))}
          </div>
        ) : (
          <EmptyState icon={<ShelfIcon />} title="No shelf photo yet">
            The camera sends a photo with its next count, after something on the shelf changes or at its regular recount.
          </EmptyState>
        )}

        {view.photo && taken > 0 && (
          <div className="shelf-legend">
            <span><i className="swatch taken" /> Where boxes were taken since you last clicked Seen</span>
            {view.marks.length === 0 && <span>The spot couldn&apos;t be pinned down (the camera moved or its view changed, or the lighting changed)</span>}
            <a className="link" href={`${view.photo.url}/compare`} target="_blank" rel="noopener noreferrer">
              See what the camera compared ↗
            </a>
          </div>
        )}

        {groups.length > 0 && (
          <ul className="rows shelf-taken-list">
            {groups.map((g) => (
              <li key={g.name} className="row">
                <span className="delta taken"><ArrowDownIcon /></span>
                <div className="row-main">
                  <div className="row-title">{g.name}</div>
                  <div className="row-sub">{g.taken} taken · {g.from} → {g.to}</div>
                </div>
                <div className="row-end"><div className="row-sub">{timeAgo(g.at)}</div></div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export default function ShelfViewPage() {
  const { refresh } = useShelfEye();
  const [views, setViews] = useState<ShelfViewData[] | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(async () => {
    try {
      setViews(await fetchShelfViews());
      setFailed(false);
    } catch (err) {
      if (err instanceof UnauthorizedError) return refresh(); // the app's data loader sends the user to log in
      setFailed(true);
    }
  }, [refresh]);

  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  if (!views) {
    return <div className="card empty">{failed ? "Can't reach the ShelfEye server. Retrying…" : "Loading shelf photos…"}</div>;
  }
  if (!views.length) {
    return (
      <div className="card">
        <EmptyState icon={<ShelfIcon />} title="No cameras yet">
          Shelf photos appear here once a camera has checked in and counted.
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="shelf-list">
      {failed && <p className="shelf-note error">Can&apos;t reach the server right now, showing the last photos. Retrying…</p>}
      {views.map((v) => <ShelfCard key={v.node_id} view={v} onSeen={load} />)}
      <p className="muted small">
        Red marks outline the boxes that are gone from the earlier photo when a count dropped. If no box can be
        picked out, they show the part of the picture that changed instead, which can also cover something else
        that moved. No marks appear when the camera&apos;s view changed too much to compare.
      </p>
    </div>
  );
}
