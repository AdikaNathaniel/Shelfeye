"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import type { FormEvent } from "react";
import { FormError } from "@/components/AuthFields";
import { useShelfEye } from "@/components/DataProvider";
import LiveView from "@/components/LiveView";
import {
  fetchVideoViewers, grantVideoViewer, nodeLabel, revokeVideoViewer,
  type ShelfNode, type VideoViewer,
} from "@/lib/api";

function messageFor(error: unknown) {
  return error instanceof Error && error.message ? error.message : "Could not update viewing access. Try again.";
}

function NodeAccess({ node }: { node: ShelfNode }) {
  const { node_id: nodeId } = node;
  const label = nodeLabel(node);
  const [viewers, setViewers] = useState<VideoViewer[] | null>(null);
  const [email, setEmail] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [preview, setPreview] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetchVideoViewers(nodeId, controller.signal)
      .then(({ viewers }) => setViewers(viewers))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setError(messageFor(error));
      });
    return () => controller.abort();
  }, [nodeId, reload]);

  async function grant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const viewer = await grantVideoViewer(nodeId, email.trim());
      setViewers((rows) => [...(rows ?? []).filter((row) => row.id !== viewer.id), viewer]
        .sort((a, b) => a.email.localeCompare(b.email)));
      setNotice(`Viewing access granted to ${viewer.name}.`);
      setEmail("");
    } catch (error) {
      setError(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(viewer: VideoViewer) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await revokeVideoViewer(nodeId, viewer.id);
      setViewers((rows) => rows?.filter((row) => row.id !== viewer.id) ?? []);
      setNotice(`Viewing access revoked for ${viewer.name}.`);
    } catch (error) {
      setError(messageFor(error));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>{label}</h2>
          <p>Grant access to live video and saved shelf photos for this node.</p>
        </div>
        <button className="btn" type="button" disabled={!node.online || !node.live_view}
          onClick={() => setPreview(true)}>Open live view</button>
      </div>
      <div className="card-body">
        <FormError message={error} />
        {viewers === null ? (
          error
            ? <button className="btn" type="button" onClick={() => { setError(""); setReload((n) => n + 1); }}>Retry</button>
            : <p className="muted" role="status">Loading approved viewers…</p>
        ) : (
          <>
            <form className="wifi-form" onSubmit={grant}>
              <div className="field">
                <label htmlFor="viewer-email">Staff account email</label>
                <input id="viewer-email" className="input" type="email" value={email} required
                  autoComplete="off" maxLength={254} disabled={busy}
                  onChange={(event) => setEmail(event.target.value)} />
              </div>
              <button className="btn btn-primary" disabled={busy || !email.trim()}>Grant access</button>
            </form>
            {notice && <p className="field-hint" role="status">{notice}</p>}
            <h3 className="viewing-access-list-title">Approved viewers</h3>
            {viewers.length === 0 ? (
              <p className="muted">Only administrators can view this node.</p>
            ) : (
              <ul className="rows">
                {viewers.map((viewer) => (
                  <li className="row" key={viewer.id}>
                    <div className="row-main">
                      <div className="row-title">{viewer.name}</div>
                      <div className="row-sub viewing-access-email">{viewer.email}</div>
                    </div>
                    <button className="btn btn-danger" type="button" disabled={busy}
                      aria-label={`Revoke access for ${viewer.name}`}
                      onClick={() => void revoke(viewer)}>Revoke</button>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
      {preview && <LiveView nodeId={nodeId} onClose={() => setPreview(false)} />}
    </section>
  );
}

function ViewingAccess() {
  const { user, data } = useShelfEye();
  const params = useSearchParams();
  const [selection, setSelection] = useState<string>();

  if (!user.access_admin) {
    return <section className="card empty">Administrator access is required to manage viewers.</section>;
  }
  if (!data) {
    return <section className="card empty">Loading nodes…</section>;
  }
  if (!data.nodes.length) {
    return <section className="card empty">Add a node before granting viewing access.</section>;
  }

  const selectedId = selection ?? params.get("node") ?? data.nodes[0].node_id;
  const node = data.nodes.find((item) => item.node_id === selectedId);

  return (
    <div className="settings">
      <section className="card">
        <div className="card-head">
          <h2>Select a node</h2>
          <Link className="btn" href="/cameras">Back to Nodes</Link>
        </div>
        <div className="card-body">
          <div className="field wifi-form">
            <label htmlFor="viewing-node">Node</label>
            <select id="viewing-node" className="input" value={node?.node_id ?? ""}
              onChange={(event) => setSelection(event.target.value)}>
              {!node && <option value="" disabled>Select a node</option>}
              {data.nodes.map((item) => (
                <option key={item.node_id} value={item.node_id}>{nodeLabel(item)}</option>
              ))}
            </select>
          </div>
        </div>
      </section>
      {node && <NodeAccess key={node.node_id} node={node} />}
    </div>
  );
}

export default function ViewingAccessPage() {
  return <Suspense fallback={<div className="card empty">Loading viewing access…</div>}><ViewingAccess /></Suspense>;
}
