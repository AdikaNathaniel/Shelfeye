"use client";

import Link from "next/link";
import { useState } from "react";
import {
  CameraKey, LOW_STOCK, ShelfNode, addCamera, countNow, isReporting, newCameraKey, nodeLabel, removeCamera, renameCamera, timeAgo,
} from "@/lib/api";
import { useShelfEye } from "@/components/DataProvider";
import { FormError } from "@/components/AuthFields";
import { AlertIcon, CameraIcon, CheckIcon, PlusIcon, VideoIcon } from "@/components/Icons";
import LiveView from "@/components/LiveView";
import { EmptyState } from "@/components/ui";

const errorText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong. Please try again.");

/** The camera's ID and key, shown once, with the lines to put in the board's settings file. */
function KeyPanel({ camera, onDone }: { camera: CameraKey; onDone: () => void }) {
  const lines = `SHELFEYE_NODE_ID=${camera.node_id}\nSHELFEYE_CAMERA_KEY=${camera.key}`;
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(lines);
      setCopied(true);
    } catch {
      setCopied(false); // the lines are selectable, so they can still be copied by hand
    }
  }

  return (
    <section className="card key-panel" role="dialog" aria-label={`Settings for node ${camera.node_id}`}>
      <div className="card-head">
        <div>
          <h2>Set up {camera.name || camera.node_id}</h2>
          <p>Put these two lines in this board&apos;s settings file, then upload the settings to the board.</p>
        </div>
      </div>
      <div className="card-body">
        <pre className="key-lines">{lines}</pre>
        <div className="key-actions">
          <button className="btn btn-primary" onClick={copy}>
            {copied ? <><CheckIcon size={16} /> Copied</> : "Copy both lines"}
          </button>
          <button className="btn" onClick={onDone}>Done</button>
        </div>
        <ol className="key-steps small muted">
          <li>On the ESP32: replace the <code>SHELFEYE_NODE_ID</code> line in <code>device/esp32s3/data/.env</code> and
            add the key line, then run <code>python -m platformio run -t uploadfs</code> with the board plugged in.</li>
          <li>On a Raspberry Pi: put them in <code>/etc/shelfeye/shelfeye.env</code> and restart ShelfEye.</li>
          <li>The node shows as Online here once it connects (within a minute or two).</li>
        </ol>
        <p className="key-warning small">
          <AlertIcon size={15} /> This key is shown only now. If it&apos;s lost, make a new one from the node&apos;s card.
          Keep it private because it lets the board send data as this node.
        </p>
      </div>
    </section>
  );
}

function AddCameraForm({ nodeId, onAdded, onCancel }: {
  nodeId: string; // "" = a new camera; otherwise a board already reporting under this ID
  onAdded: (camera: CameraKey) => void;
  onCancel: () => void;
}) {
  const { refresh } = useShelfEye();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setError("Please give the node a name, such as the shelf it watches.");
    setBusy(true);
    setError("");
    try {
      const camera = await addCamera(name.trim(), nodeId);
      await refresh();
      onAdded(camera);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>{nodeId ? `Set up a key for ${nodeId}` : "Set up a node by hand"}</h2>
          <p>
            {nodeId
              ? "This gives the board its own key. Until the key is on the board, it stops sending."
              : "Usually not needed: boards add themselves. Use this for a board that can't, e.g. one without the shared device token."}
          </p>
        </div>
      </div>
      <div className="card-body">
        <form className="add-camera" onSubmit={submit}>
          <FormError message={error} />
          <div className="field">
            <label htmlFor="camera-name">Name</label>
            <input id="camera-name" className="input" placeholder="e.g. Front shelf" value={name} maxLength={60}
                   autoFocus disabled={busy} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="key-actions">
            <button className="btn btn-primary" type="submit" disabled={busy}>
              <PlusIcon size={16} /> {busy ? "Adding…" : "Add node"}
            </button>
            <button className="btn btn-ghost" type="button" disabled={busy} onClick={onCancel}>Cancel</button>
          </div>
        </form>
      </div>
    </section>
  );
}

function CameraCard({ node, onLive, onKey, onAdd }: {
  node: ShelfNode;
  onLive: () => void;
  onKey: (camera: CameraKey) => void;
  onAdd: () => void;
}) {
  const { data, refresh, user } = useShelfEye();
  const canManage = user.access_admin !== false;
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(node.name);
  const [confirm, setConfirm] = useState<"" | "key" | "remove">("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [countNote, setCountNote] = useState("");
  const [counting, setCounting] = useState(false);
  const [previousCount, setPreviousCount] = useState<string>();
  const videoCount = node.video_count?.id === previousCount ? undefined : node.video_count;
  const countInProgress = videoCount?.status === "queued" || videoCount?.status === "processing";
  const countMessages = {
    queued: node.online ? "Waiting for a fresh camera frame." : "Count queued until the camera reconnects.",
    processing: "Counting products from the camera image…",
    complete: "Count complete. Inventory updated.",
    failed: "Could not finish the count. Try again.",
  };
  const countStatus = videoCount ? videoCount.message || countMessages[videoCount.status] : countNote;

  async function askToCount() {
    setCounting(true);
    setError("");
    try {
      const reply = await countNow(node.node_id);
      setCountNote(reply.message);
      if (node.count_from_video) {
        setPreviousCount(reply.pick_id === node.video_count?.id ? undefined : node.video_count?.id);
        void refresh().catch(() => {});
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setCounting(false);
    }
  }

  const isNew = node.auto_added && !!node.added_at && Date.now() - new Date(node.added_at).getTime() < 24 * 3600 * 1000;
  const products = (data?.inventory ?? []).filter((r) => r.node_id === node.node_id);
  const productTotal = node.count_from_video ? products.reduce((sum, product) => sum + product.count, 0) : products.length;
  const low = products.filter((r) => r.count <= LOW_STOCK).length;
  const ok = isReporting(node);
  const shelf = data?.shelves.find((s) => s.node_id === node.node_id)?.name ?? "";
  const label = nodeLabel(node);
  const customName = node.name !== node.node_id && node.name !== label && node.name !== shelf ? node.name : "";

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await refresh();
      setConfirm("");
      setRenaming(false);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card camera-card">
      <div className="camera-top">
        <div className="camera-icon"><CameraIcon size={20} /></div>
        <div className="row-main">
          {renaming ? (
            <form className="camera-rename" onSubmit={(e) => {
              e.preventDefault();
              if (name.trim()) run(() => renameCamera(node.node_id, name.trim()));
            }}>
              <input className="input" aria-label="Node name" value={name} maxLength={60} autoFocus disabled={busy}
                     onChange={(e) => setName(e.target.value)}
                     onKeyDown={(e) => e.key === "Escape" && setRenaming(false)} />
              <button className="btn btn-primary" type="submit" disabled={busy || !name.trim()}>Save</button>
            </form>
          ) : (
            <div className="camera-name">
              {label}
              {isNew && <span className="new-badge" title={`Added itself ${timeAgo(node.added_at)}`}>New</span>}
            </div>
          )}
          {customName && <div className="row-sub">{customName}</div>}
          {shelf && <div className="row-sub">Shelf {shelf}</div>}
          <div className="camera-status">
            <span className={`dot ${ok ? "" : "stale"}`} />
            {!node.last_contact ? "Offline · waiting for it to connect" : ok ? "Online" : <>Offline · last seen {timeAgo(node.last_contact)}</>}
          </div>
          {node.board_id && <div className="row-sub camera-board">Board {node.board_id}</div>}
        </div>
      </div>

      {node.board_clash.length > 0 && (
        <p className="camera-warning">
          <AlertIcon size={15} />
          <span>
            Two boards are using this node ID ({node.board_clash.join(" and ")}), so their counts mix.
            Add a node for the other board and give it its own ID and key.
          </span>
        </p>
      )}
      {!node.added && (
        <p className="camera-note">
          <span>
            This board runs older ShelfEye software, so it shares one token with every board. Update its firmware and
            it gets its own key by itself, or set one up by hand.
          </span>
          {canManage && <button className="btn btn-soft" onClick={onAdd}>Set up its key by hand</button>}
        </p>
      )}
      <FormError message={error} />

      <div className="camera-count">
        <button className="btn btn-soft" disabled={counting || countInProgress} onClick={askToCount}
                title={node.count_from_video ? "Count from a fresh frame of this node’s video" : "Ask this node to take a photo and count now"}>
          {counting ? "Sending…" : "Count now"}
        </button>
        <span className="small muted" role="status">
          {countStatus || (node.last_pick ? `Last pick event ${timeAgo(node.last_pick.at)} (${node.last_pick.source})` : "")}
        </span>
      </div>

      <div className="camera-stats">
        <div className="camera-stat"><div>{node.count_from_video ? "Units counted" : "Products"}</div><div>{productTotal}</div></div>
        <div className="camera-stat"><div>Need restocking</div><div style={{ color: low ? "var(--out)" : undefined }}>{low}</div></div>
      </div>
      {node.can_view_video === false ? (
        <p className="small muted">Viewing access required</p>
      ) : node.live_view && ok ? (
        <button className="btn btn-primary" onClick={onLive}><VideoIcon size={16} /> Open live view</button>
      ) : (
        <button className="btn" disabled title="The node is offline, live view is turned off on it, or it runs older ShelfEye software">
          Live view unavailable
        </button>
      )}
      {node.local_view_url && (
        <div className="camera-local">
          {/* A new tab: this page is https and the camera is plain http on the
              local network, so browsers won't show its video inside this page. */}
          <a className="btn" href={node.local_view_url} target="_blank" rel="noopener noreferrer">
            <VideoIcon size={16} /> Fast local view (same Wi-Fi) ↗
          </a>
        </div>
      )}

      {user.access_admin === true && (
        <Link className="btn" href={`/viewing-access?node=${encodeURIComponent(node.node_id)}`}>
          Manage viewing access
        </Link>
      )}

      {node.added && canManage && (
        <div className="camera-manage">
          {confirm === "key" ? (
            <>
              <span className="small">
                The old key stops working. A board that added itself gets the new key on its own within 5 minutes;
                one set up by hand needs the new key put on it. Continue?
              </span>
              <button className="btn btn-primary" disabled={busy} onClick={() => run(async () => onKey(await newCameraKey(node.node_id)))}>
                New key
              </button>
              <button className="btn btn-ghost" disabled={busy} onClick={() => setConfirm("")}>Cancel</button>
            </>
          ) : confirm === "remove" ? (
            <>
              <span className="small">
                Remove this node and its current counts and photos? Past activity stays. If the board is still
                switched on, it adds itself again.
              </span>
              <button className="btn btn-danger" disabled={busy} onClick={() => run(() => removeCamera(node.node_id))}>Remove</button>
              <button className="btn btn-ghost" disabled={busy} onClick={() => setConfirm("")}>Cancel</button>
            </>
          ) : (
            <>
              <button className="btn btn-ghost" onClick={() => { setName(node.name); setRenaming(true); }}>Rename</button>
              <button className="btn btn-ghost" onClick={() => setConfirm("key")}>New key</button>
              <button className="btn btn-ghost danger" onClick={() => setConfirm("remove")}>Remove</button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export default function NodesPage() {
  const { data } = useShelfEye();
  const [liveNode, setLiveNode] = useState<string | null>(null);
  const [adding, setAdding] = useState<string | null>(null); // null = closed, "" = new camera, else that board's ID
  const [shownKey, setShownKey] = useState<CameraKey | null>(null);

  if (!data) return <div className="card empty">Loading nodes…</div>;

  function startAdding(nodeId: string) {
    setShownKey(null);
    setAdding(nodeId);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function showKey(camera: CameraKey) {
    setAdding(null);
    setShownKey(camera);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  return (
    <div className="cameras">
      {shownKey && <KeyPanel camera={shownKey} onDone={() => setShownKey(null)} />}
      {adding !== null && <AddCameraForm nodeId={adding} onAdded={showKey} onCancel={() => setAdding(null)} />}

      {!data.nodes.length ? (
        <div className="card">
          <EmptyState icon={<CameraIcon />} title="No nodes yet">
            Switch on a board with ShelfEye on it, connected to Wi-Fi. It adds itself and shows up here within a minute.
          </EmptyState>
        </div>
      ) : (
        <div className="camera-grid">
          {data.nodes.map((n) => (
            <CameraCard key={`${n.node_id}:${n.name}`} node={n} onLive={() => setLiveNode(n.node_id)} onKey={showKey}
                        onAdd={() => startAdding(n.node_id)} />
          ))}
        </div>
      )}
      <p className="muted small">
        Some nodes pause counting while their live view is open. Live view closes itself after 10 minutes.
      </p>
      {liveNode && <LiveView key={liveNode} nodeId={liveNode} onClose={() => setLiveNode(null)} />}
    </div>
  );
}
