"use client";

import { useEffect, useState } from "react";
import {
  CameraWifi, MAX_KEEP_IMAGES_DAYS, Shelf, UnauthorizedError, WifiStatus, cancelWifi, changeWifi, createShelf,
  deleteShelf, fetchSettings, fetchWifi, knownCameras, nodeLabel, updateAccount, updateSettings, updateShelf,
} from "@/lib/api";
import { useShelfEye } from "@/components/DataProvider";
import { FormError, PasswordInput } from "@/components/AuthFields";
import { BoxIcon, LogOutIcon, PlusIcon, TrashIcon } from "@/components/Icons";
import { EmptyState } from "@/components/ui";

/** "Shelf N" with the lowest N that isn't taken yet. */
function nextShelfName(shelves: Shelf[]) {
  const taken = new Set(shelves.map((s) => s.name.toLowerCase()));
  let n = shelves.length + 1;
  while (taken.has(`shelf ${n}`)) n++;
  return `Shelf ${n}`;
}

function CameraSelect({ value, cameras, onChange, disabled, label }: {
  value: string | null;
  cameras: string[];
  onChange: (nodeId: string | null) => void;
  disabled?: boolean;
  label: string;
}) {
  const nodes = useShelfEye().data?.nodes ?? [];
  const optionLabel = (c: string) => {
    const node = nodes.find((n) => n.node_id === c);
    const label = nodeLabel(node ?? { node_id: c });
    return node?.name && node.name !== c && node.name !== label ? `${label} (${node.name})` : label;
  };
  return (
    <select className="select" aria-label={label} value={value ?? ""} disabled={disabled} onChange={(e) => onChange(e.target.value || null)}>
      <option value="">No node yet</option>
      {cameras.map((c) => <option key={c} value={c}>{optionLabel(c)}</option>)}
    </select>
  );
}

function ShelfRow({ shelf, number, cameras, onError }: {
  shelf: Shelf;
  number: number;
  cameras: string[];
  onError: (message: string) => void;
}) {
  const { refresh } = useShelfEye();
  const [name, setName] = useState(shelf.name);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    onError("");
    try {
      await action();
      await refresh();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
      setName(shelf.name);
    } finally {
      setBusy(false);
    }
  }

  function saveName() {
    const trimmed = name.trim();
    if (!trimmed) return setName(shelf.name);
    if (trimmed !== shelf.name) run(() => updateShelf(shelf.id, { name: trimmed }));
  }

  return (
    <li className="row shelf-row">
      <span className="shelf-number">{number}</span>
      <input
        className="input shelf-name"
        aria-label={`Name of shelf ${number}`}
        value={name}
        maxLength={60}
        disabled={busy}
        onChange={(e) => setName(e.target.value)}
        onBlur={saveName}
        onKeyDown={(e) => {
          if (e.key === "Enter") e.currentTarget.blur();
          if (e.key === "Escape") setName(shelf.name);
        }}
      />
      <CameraSelect
        label={`Camera for ${shelf.name}`}
        value={shelf.node_id}
        cameras={cameras}
        disabled={busy}
        onChange={(nodeId) => run(() => updateShelf(shelf.id, { node_id: nodeId }))}
      />
      {confirming ? (
        <div className="shelf-confirm">
          <span className="small muted">Delete?</span>
          <button className="btn btn-danger" disabled={busy} onClick={() => run(() => deleteShelf(shelf.id))}>Delete</button>
          <button className="btn btn-ghost" disabled={busy} onClick={() => setConfirming(false)}>Cancel</button>
        </div>
      ) : (
        <button className="icon-btn" title={`Delete ${shelf.name}`} aria-label={`Delete ${shelf.name}`} disabled={busy} onClick={() => setConfirming(true)}>
          <TrashIcon size={17} />
        </button>
      )}
    </li>
  );
}

function ShelvesCard() {
  const { data, refresh } = useShelfEye();
  const [name, setName] = useState("");
  const [camera, setCamera] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  if (!data) return <section className="card empty">Loading shelves…</section>;

  const shelves = data.shelves;
  const cameras = knownCameras(data);
  const assigned = new Set(shelves.map((s) => s.node_id).filter(Boolean));
  const freeCameras = cameras.filter((c) => !assigned.has(c));
  const placeholder = nextShelfName(shelves);

  async function addShelf(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await createShelf(name.trim() || placeholder, camera);
      await refresh();
      setName("");
      setCamera(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Shelves</h2>
          <p>Add a shelf for each section a camera watches. These are the shelves you can filter by on Inventory and Activity.</p>
        </div>
      </div>
      <div className="card-body">
        <FormError message={error} />

        <form className="shelf-add" onSubmit={addShelf}>
          <input
            className="input"
            aria-label="New shelf name"
            placeholder={placeholder}
            value={name}
            maxLength={60}
            onChange={(e) => setName(e.target.value)}
          />
          <CameraSelect label="Camera for the new shelf" value={camera} cameras={freeCameras} onChange={setCamera} />
          <button className="btn btn-primary" type="submit" disabled={busy}>
            <PlusIcon size={16} /> Add shelf
          </button>
        </form>

        {!shelves.length ? (
          <EmptyState icon={<BoxIcon />} title="No shelves yet">
            Add your first shelf above. Until then, Inventory shows every camera&apos;s products together.
          </EmptyState>
        ) : (
          <ul className="rows">
            {shelves.map((s, i) => (
              <ShelfRow
                key={`${s.id}:${s.name}`} // remount after a rename so the input shows the saved name
                shelf={s}
                number={i + 1}
                cameras={cameras.filter((c) => c === s.node_id || !assigned.has(c))}
                onError={setError}
              />
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}

function PhotoStorageCard() {
  const [saved, setSaved] = useState<number | null>(null);
  const [days, setDays] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    fetchSettings()
      .then((s) => {
        setSaved(s.keep_images_days);
        setDays(String(s.keep_images_days));
      })
      // An expired session is handled by DataProvider's own polling.
      .catch(() => setError("Couldn't load the photo storage setting. Please refresh the page."));
  }, []);

  const value = Number(days);
  const valid = Number.isInteger(value) && value >= 1 && value <= MAX_KEEP_IMAGES_DAYS;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid) return setError(`Enter a number of days from 1 to ${MAX_KEEP_IMAGES_DAYS}.`);
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const s = await updateSettings({ keep_images_days: value });
      setSaved(s.keep_images_days);
      setDays(String(s.keep_images_days));
      setNotice("Saved. Cameras apply it within 5 minutes.");
    } catch (err) {
      setError(
        err instanceof UnauthorizedError
          ? "Your session has expired. Please log in again."
          : err instanceof Error ? err.message : "Something went wrong. Please try again.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Photo storage</h2>
          <p>How long each camera keeps its shelf photos on its SD card. Older photos are deleted.</p>
        </div>
      </div>
      <div className="card-body">
        <FormError message={error} />
        <form className="retention" onSubmit={save}>
          <label className="retention-field">
            <span className="small muted">Keep photos for</span>
            <input
              className="input"
              type="number"
              inputMode="numeric"
              min={1}
              max={MAX_KEEP_IMAGES_DAYS}
              step={1}
              aria-label="Days to keep photos"
              value={days}
              disabled={saved === null || busy}
              onChange={(e) => {
                setDays(e.target.value);
                setNotice("");
              }}
            />
            <span className="small muted">days</span>
          </label>
          <button className="btn btn-primary" type="submit" disabled={saved === null || busy || value === saved}>
            Save
          </button>
        </form>
        {notice && <p className="small muted retention-note">{notice}</p>}
      </div>
    </section>
  );
}

const WIFI_STATUS: Record<WifiStatus, string> = {
  pending: "Waiting for the camera to come online",
  sent: "Sent, the camera is trying it (up to a minute)…",
  applied: "Connected",
  failed: "Couldn't connect, so it went back to its previous network",
  no_answer: "Sent, but the camera hasn't answered. Check it's on.",
};

function WifiCard() {
  const { user } = useShelfEye();
  const canManage = user.access_admin !== false;
  const [cameras, setCameras] = useState<CameraWifi[] | null>(null);
  const [ssid, setSsid] = useState("");
  const [password, setPassword] = useState("");
  const [target, setTarget] = useState(""); // "" = every camera
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  // Kept fresh while the page is open, so "trying it" turns into "Connected" by itself.
  useEffect(() => {
    let stopped = false;
    const load = () => fetchWifi().then((rows) => !stopped && setCameras(rows)).catch(() => {});
    load();
    const timer = setInterval(load, 5000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, []);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (!ssid.trim()) return setError("Enter the Wi-Fi name.");
    if (password && (password.length < 8 || password.length > 63)) {
      return setError("Wi-Fi passwords are 8 to 63 characters. Leave it empty for an open network.");
    }
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const sent = await changeWifi(ssid.trim(), password, target ? [target] : []);
      setPassword("");
      setNotice(`Sent to ${sent.node_ids.length === 1 ? sent.node_ids[0] : `${sent.node_ids.length} cameras`}. ` +
        "Each camera tries the new network and only keeps it if it can reach ShelfEye from there.");
      setCameras(await fetchWifi());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  async function cancel(nodeId: string) {
    try {
      await cancelWifi(nodeId);
      setCameras(await fetchWifi());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Camera Wi-Fi</h2>
          <p>Move the cameras to a different Wi-Fi network. If the new one doesn&apos;t work, they stay on the old one.</p>
        </div>
      </div>
      <div className="card-body">
        {cameras === null ? (
          <p className="small muted">Loading cameras…</p>
        ) : !cameras.length ? (
          <p className="small muted">No cameras yet.</p>
        ) : (
          <ul className="wifi-list">
            {cameras.map((c) => (
              <li key={c.node_id}>
                <span className={`dot ${c.online ? "" : "stale"}`} />
                <div className="row-main">
                  <div><strong>{nodeLabel(c)}</strong>{c.name !== c.node_id && <> ({c.name})</>} · {c.current_ssid ? <>on <code>{c.current_ssid}</code></> : "network not reported yet"}</div>
                  {c.update && (
                    <div className={`small ${c.update.status === "failed" ? "wifi-failed" : "muted"}`}>
                      Change to <code>{c.update.ssid}</code>: {WIFI_STATUS[c.update.status]}
                      {c.update.status === "failed" && c.update.error && <> ({c.update.error})</>}
                      {c.update.status === "pending" && canManage && (
                        <button className="btn btn-ghost btn-small" onClick={() => cancel(c.node_id)}>Cancel</button>
                      )}
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}

        {canManage && <form className="wifi-form" onSubmit={send}>
          <FormError message={error} />
          <div className="field">
            <label htmlFor="wifi-ssid">New Wi-Fi name</label>
            <input id="wifi-ssid" className="input" value={ssid} maxLength={32} autoComplete="off" disabled={busy}
                   placeholder="e.g. Pharmacy-WiFi" onChange={(e) => setSsid(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="wifi-password">Password</label>
            <PasswordInput id="wifi-password" value={password} onChange={setPassword} autoComplete="new-password" />
            <span className="field-hint">Leave empty for an open network. It&apos;s deleted from ShelfEye once the camera has it.</span>
          </div>
          <div className="field">
            <label htmlFor="wifi-camera">Cameras</label>
            <select id="wifi-camera" className="input" value={target} disabled={busy} onChange={(e) => setTarget(e.target.value)}>
              <option value="">All cameras</option>
              {(cameras ?? []).map((c) => (
                <option key={c.node_id} value={c.node_id}>{nodeLabel(c)}{c.name !== c.node_id ? ` (${c.name})` : ""}</option>
              ))}
            </select>
          </div>
          <div className="account-actions">
            <button className="btn btn-primary" type="submit" disabled={busy || !cameras?.length}>
              {busy ? "Sending…" : "Send to cameras"}
            </button>
          </div>
          {notice && <p className="small muted">{notice}</p>}
          <p className="small muted">
            The network in each board&apos;s settings file stays as a backup, so if the new network goes away the
            camera rejoins that one by itself. The camera and this computer may end up on different networks, so the
            &quot;Fast local view&quot; only works from the camera&apos;s new network.
          </p>
        </form>}
      </div>
    </section>
  );
}

function AccountCard() {
  const { user, signOut, setUser } = useShelfEye();
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(user.name);
  const [email, setEmail] = useState(user.email);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const emailChanged = email.trim().toLowerCase() !== user.email;
  const nameChanged = name.trim() !== user.name;

  function startEditing() {
    setName(user.name);
    setEmail(user.email);
    setPassword("");
    setError("");
    setNotice("");
    setEditing(true);
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setError("Please enter your name.");
    if (!nameChanged && !emailChanged) return setEditing(false);
    setBusy(true);
    setError("");
    try {
      const updated = await updateAccount({
        ...(nameChanged && { name: name.trim() }),
        ...(emailChanged && { email: email.trim(), current_password: password }),
      });
      setUser(updated);
      setEditing(false);
      setNotice(emailChanged ? "Saved. Use your new email the next time you log in." : "Saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h2>Account</h2>
          <p>{editing ? "Change your name or the email you log in with" : "You’re signed in as"}</p>
        </div>
        <button className="btn" onClick={signOut}><LogOutIcon size={16} /> Log out</button>
      </div>
      <div className="card-body">
        {editing ? (
          <form className="account-form" onSubmit={save}>
            <FormError message={error} />
            <div className="field">
              <label htmlFor="account-name">Name</label>
              <input id="account-name" className="input" value={name} maxLength={80} autoComplete="name" required
                     disabled={busy} onChange={(e) => setName(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="account-email">Email</label>
              <input id="account-email" className="input" type="email" value={email} autoComplete="email" required
                     disabled={busy} onChange={(e) => setEmail(e.target.value)} />
            </div>
            {emailChanged && (
              <div className="field">
                <label htmlFor="account-password">Current password</label>
                <PasswordInput id="account-password" value={password} onChange={setPassword} autoComplete="current-password" />
                <span className="field-hint">Needed to change the email you log in with.</span>
              </div>
            )}
            <div className="account-actions">
              <button className="btn btn-primary" type="submit" disabled={busy || (!nameChanged && !emailChanged)}>
                {busy ? "Saving…" : "Save changes"}
              </button>
              <button className="btn btn-ghost" type="button" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </form>
        ) : (
          <>
            <dl className="account">
              <div><dt>Name</dt><dd>{user.name}</dd></div>
              <div><dt>Email</dt><dd>{user.email}</dd></div>
              <div><dt>Account ID</dt><dd><code>{user.id}</code></dd></div>
            </dl>
            <div className="account-actions">
              <button className="btn" onClick={startEditing}>Edit name or email</button>
              {notice && <span className="small muted">{notice}</span>}
            </div>
          </>
        )}
      </div>
    </section>
  );
}

export default function SettingsPage() {
  return (
    <div className="settings">
      <ShelvesCard />
      <PhotoStorageCard />
      <WifiCard />
      <AccountCard />
    </div>
  );
}
