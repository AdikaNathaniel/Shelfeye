"use client";

import { useCallback, useEffect, useState } from "react";
import { BoxCorners, MarkedShelfPhoto, Removal, ShelfViewData, UnauthorizedError, clockTime, fetchShelfViews, markRemovalsSeen, nodeLabel, timeAgo, timeAndDate } from "@/lib/api";
import { useShelfEye } from "@/components/DataProvider";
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

function RemovalPhoto({ photo, marks, alt, showMarks }: MarkedShelfPhoto & { alt: string; showMarks: boolean }) {
  const caption = (event: { label: string; captured_at: string }) =>
    `${event.label} taken at ${timeAndDate(event.captured_at)}`;
  const onPhoto = new Map<string, string>();
  for (const mark of marks) {
    const text = caption(mark);
    if (!onPhoto.has(text)) onPhoto.set(text, mark.id);
  }
  const earlierCaptions = Array.from(new Set(
    marks.flatMap((mark) => mark.earlier_events ?? [])
      .sort((a, b) => b.captured_at.localeCompare(a.captured_at))
      .map(caption)
      .filter((text) => !onPhoto.has(text))
  ));
  return (
    <figure className="shelf-figure">
      <div className="shelf-photo">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={photo.url} alt={alt} />
        {showMarks && marks.map((mark) => {
          const text = caption(mark);
          const showLabel = onPhoto.get(text) === mark.id;
          return (
            <div key={mark.id} style={boxStyle(mark.box)} aria-hidden={!showLabel || undefined}
              className={`shelf-taken${mark.carried ? " shelf-taken-earlier" : ""}${mark.box[1] < 80 ? " label-inside" : ""}${mark.box[0] > 600 ? " label-right" : ""}`}>
              {showLabel && <span>{text}</span>}
            </div>
          );
        })}
      </div>
      {earlierCaptions.length > 0 && (
        <figcaption className="shelf-photo-caption">
          {earlierCaptions.map((text) => <div key={text}>{text}</div>)}
        </figcaption>
      )}
    </figure>
  );
}

function ShelfCard({ view, label, onSeen }: { view: ShelfViewData; label: string; onSeen: () => Promise<void> }) {
  const [saving, setSaving] = useState(false);
  const [showMarks, setShowMarks] = useState(true);
  const [error, setError] = useState("");
  const taken = view.removals.reduce((sum, r) => sum + r.taken, 0);
  const groups = groupRemovals(view.removals);
  const earlier = view.earlier_removal_photos ?? [];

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
            {label}
            {taken > 0 && <span className="taken-badge">{taken} taken</span>}
          </h2>
          <p>
            {view.photo
              ? <>Photo from {clockTime(view.photo.captured_at)} · {timeAgo(view.photo.captured_at)}</>
              : "No photo yet"}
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
          <RemovalPhoto photo={view.photo} marks={view.marks} alt={`Shelf photo from ${label}`} showMarks={showMarks} />
        ) : (
          <EmptyState icon={<ShelfIcon />} title="No shelf photo yet">
            The camera sends a photo with its next count, after something on the shelf changes or at its regular recount.
          </EmptyState>
        )}

        {view.photo && taken > 0 && (
          <div className="shelf-legend">
            {(view.marks.length > 0 || earlier.length > 0) && (
              <button type="button" className="btn btn-ghost btn-small" aria-pressed={showMarks}
                onClick={() => setShowMarks((value) => !value)}>
                {showMarks ? "Hide removal outlines" : "Show removal outlines"}
              </button>
            )}
            {view.marks.length === 0 && earlier.length === 0 && <span>The spot couldn&apos;t be pinned down in this photo.</span>}
            <a className="link" href={`${view.photo.url}/compare`} target="_blank" rel="noopener noreferrer">
              See what the camera compared ↗
            </a>
          </div>
        )}

        {earlier.length > 0 && (
          <section className="shelf-earlier-photos" aria-label="Earlier removals">
            <p className="small muted">These earlier outlines are shown on their original photos because the photos couldn&apos;t be lined up.</p>
            {earlier.map(({ photo, marks }) => (
              <RemovalPhoto key={photo.reading_id} photo={photo} marks={marks} showMarks={showMarks}
                alt={`Earlier shelf photo from ${label}, ${timeAndDate(photo.captured_at)}`} />
            ))}
          </section>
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
                <div className="row-end"><time className="row-sub" dateTime={g.at}>{timeAndDate(g.at)}</time></div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

export default function ShelfViewPage() {
  const { data, refresh } = useShelfEye();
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
        <EmptyState icon={<ShelfIcon />} title="No nodes yet">
          Shelf photos appear here once a node has checked in and counted.
        </EmptyState>
      </div>
    );
  }

  const nodesById = new Map(data?.nodes.map((node) => [node.node_id, node]));
  return (
    <div className="shelf-list">
      {failed && <p className="shelf-note error">Can&apos;t reach the server right now, showing the last photos. Retrying…</p>}
      {views.map((view) => (
        <ShelfCard
          key={view.node_id}
          view={view}
          label={nodeLabel(nodesById.get(view.node_id) ?? { node_id: view.node_id })}
          onSeen={load}
        />
      ))}
    </div>
  );
}
