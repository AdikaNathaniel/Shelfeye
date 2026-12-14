"use client";

import { useEffect, useRef, useState } from "react";
import { LIVE_VIEW_MAX_MINUTES, nodeLabel } from "@/lib/api";
import { useShelfEye } from "./DataProvider";

type State = "connecting" | "watching" | "retrying" | "gave-up" | "timed-out" | "signed-out" | "denied";

const FIRST_FRAME_TIMEOUT_MS = 125_000;
const STALE_FRAME_MS = 8_000;
const RECOVERY_TIMEOUT_MS = 45_000;
const RETRY_DELAYS_MS = [2_000, 4_000, 8_000];

export default function LiveView({ nodeId, onClose }: { nodeId: string; onClose: () => void }) {
  const [state, setState] = useState<State>("connecting");
  const [session, setSession] = useState(0);
  const imgRef = useRef<HTMLImageElement>(null);
  const { data } = useShelfEye();
  const label = nodeLabel(data?.nodes.find((node) => node.node_id === nodeId) ?? { node_id: nodeId });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    const image = imgRef.current;
    if (!image) return;

    const nodePath = `/api/nodes/${encodeURIComponent(nodeId)}`;
    const dispose = new AbortController();
    const started = Date.now();
    let firstFrame = 0;
    let lastFrame = 0;
    let failures = 0;
    let source: EventSource | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;

    function receivedFrame() {
      lastFrame = Date.now();
      firstFrame ||= lastFrame;
      failures = 0;
      setState("watching");
    }

    function stop() {
      clearInterval(watchdog);
      clearTimeout(retry);
      source?.close();
      dispose.abort();
      image?.removeEventListener("load", receivedFrame);
      image?.removeAttribute("src");
    }

    function finish(next: State) {
      stop();
      setState(next);
    }

    function connect() {
      const connection = new EventSource(`${nodePath}/stream?format=events`);
      source = connection;
      connection.addEventListener("frame", (event: MessageEvent<string>) => {
        if (dispose.signal.aborted || !image) return;
        const frame = `data:image/jpeg;base64,${event.data}`;
        if (image.src === frame && image.naturalWidth > 0) {
          receivedFrame();
        } else {
          image.src = frame;
        }
      });
      connection.addEventListener("access-ended", (event: MessageEvent<string>) => {
        if (!dispose.signal.aborted) finish(event.data === "signed-out" ? "signed-out" : "denied");
      });
      connection.onerror = () => {
        // EventSource retries ordinary disconnects itself. Retry explicitly on terminal HTTP errors.
        if (dispose.signal.aborted || connection.readyState !== EventSource.CLOSED) return;
        const delay = RETRY_DELAYS_MS[failures++];
        void fetch(`${nodePath}/viewing-permission`, { cache: "no-store", signal: dispose.signal })
          .catch(() => undefined)
          .then((response) => {
            if (dispose.signal.aborted) return;
            if (response?.status === 401) {
              finish("signed-out");
            } else if (response?.status === 403) {
              finish("denied");
            } else if (delay === undefined) {
              finish("gave-up");
            } else {
              setState("retrying");
              retry = setTimeout(connect, delay);
            }
          });
      };
    }

    const watchdog = setInterval(() => {
      const now = Date.now();
      if (firstFrame && now - firstFrame >= LIVE_VIEW_MAX_MINUTES * 60_000) {
        finish("timed-out");
      } else if (lastFrame ? now - lastFrame >= RECOVERY_TIMEOUT_MS : now - started >= FIRST_FRAME_TIMEOUT_MS) {
        finish("gave-up");
      } else if (lastFrame && now - lastFrame >= STALE_FRAME_MS) {
        setState("retrying");
      }
    }, 500);
    image.addEventListener("load", receivedFrame);
    setState("connecting");
    connect();
    return stop;
  }, [nodeId, session]);

  const restart = () => setSession((value) => value + 1);

  return (
    <div className="overlay" onClick={onClose}>
      <div className="live-card" role="dialog" aria-label={`Live view of ${label}`} onClick={(e) => e.stopPropagation()}>
        <div className="card-head">
          <h2>
            Live view · {label}
            {state === "watching" && <span className="live-tag">LIVE</span>}
          </h2>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
        <div className="live-body">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            ref={imgRef}
            alt={`Live camera feed from ${label}`}
            style={{ visibility: state === "watching" ? "visible" : "hidden" }}
          />
          {state === "connecting" && (
            <p className="live-message">Connecting to the node… A count in progress can take up to 2 minutes.</p>
          )}
          {state === "retrying" && (
            <p className="live-message">
              <span className="spinner" /> Reconnecting to the node…{" "}
              <button className="link" onClick={restart}>Retry now</button>
            </p>
          )}
          {state === "gave-up" && (
            <p className="live-message">
              The node didn&apos;t send a live image. Check that it&apos;s online and try again.{" "}
              <button className="link" onClick={restart}>Try again</button>
            </p>
          )}
          {state === "signed-out" && (
            <p className="live-message">Your session expired. Sign in again to watch live video.</p>
          )}
          {state === "denied" && (
            <p className="live-message">You need viewing access for {label}. Ask a ShelfEye administrator.</p>
          )}
          {state === "timed-out" && (
            <p className="live-message">
              Live view closed after {LIVE_VIEW_MAX_MINUTES} minutes so counting can continue.{" "}
              <button className="link" onClick={restart}>Watch again</button>
            </p>
          )}
        </div>
        <p className="muted live-note">
          Counting on this shelf pauses while live view is open and resumes when you close it.
        </p>
      </div>
    </div>
  );
}
