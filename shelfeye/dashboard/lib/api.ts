// Types and helpers for the ShelfEye server API (see server/app.py and server/auth.py).
// Ids are MongoDB ids, so they are strings.

export type InventoryRow = {
  node_id: string;
  name: string;
  display_name?: string;
  count: number;
  label_text: string;
  label_confirmed?: boolean;
  source_name?: string;
  name_corrected?: boolean;
  name_reference?: string | null;
  updated_at: string;
};

export type StockEvent = {
  id: string;
  node_id: string;
  name: string;
  previous: number;
  current: number;
  delta: number;
  captured_at: string;
};

export type ShelfNode = {
  node_id: string;
  number: number | null; // Permanent and never reused (null from an older server)
  node_label?: string | null; // Node-1, Node-2, ...
  name: string; // optional name set on the Nodes page
  added: boolean; // has its own key (added itself, or by hand); false = reporting with the shared token
  auto_added: boolean; // the board added itself on its first start-up
  added_at: string; // when it was added ("" if not added)
  last_seen: string; // "" until its first check-in
  last_contact: string; // latest time it reached the server at all ("" if never)
  online: boolean; // on and connected right now (the server decides, within about a minute)
  last_pick?: PickEvent | null; // the latest pick event sent to it
  count_from_video?: boolean;
  video_count?: {
    id: string;
    status: "queued" | "processing" | "complete" | "failed";
    message: string;
  } | null;
  live_view: boolean; // the camera relays a live view through the server
  can_view_video?: boolean; // permissions sent by the server for this account
  // The camera's own video page (ESP32), reachable only from its Wi-Fi network.
  // Missing or "" for cameras without one.
  local_ip?: string;
  local_view_url?: string;
  board_id: string; // the board's MAC address, as last reported
  board_clash: string[]; // two boards reported under this camera ID recently
};

/** "Someone took something, count now", sent to a camera (server picks.py). */
export type PickEvent = { id: string; at: string; source: string; note: string };
export type PickReply = { status: string; pick_id: string; camera_online: boolean; message: string };

/** A camera's ID and its own key; the key is only shown when it's made. */
export type CameraKey = { node_id: string; name?: string; key: string };

/** A shelf set up on the Settings page, optionally watched by one camera. */
export type Shelf = {
  id: string;
  name: string;
  node_id: string | null;
  created_at: string;
};

export type DashboardData = {
  inventory: InventoryRow[];
  events: StockEvent[];
  nodes: ShelfNode[];
  shelves: Shelf[];
};

export type User = {
  access_admin?: boolean;
  id: string; // MongoDB id
  name: string;
  email: string;
};

export const LOW_STOCK = 2; // counts at or below this are "Low"
export const STALE_MINUTES = 35; // cameras re-count every 30 min, so silence beyond this is a problem
export const LIVE_VIEW_MAX_MINUTES = 10; // matches LIVE_VIEW_MAX_MINUTES on the Pi

/** Thrown when the session is missing or expired, so the app can send the user to the login page. */
export class UnauthorizedError extends Error {}

async function errorMessage(response: Response) {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
  } catch {}
  return response.status >= 500 ? "The ShelfEye server isn't responding. Please try again." : "Please check the form and try again.";
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { cache: "no-store", signal });
  if (response.status === 401) throw new UnauthorizedError();
  if (!response.ok) throw new Error(`${path} returned ${response.status}`);
  return response.json();
}

async function sendJson<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    method,
    signal,
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401 && !path.startsWith("/api/auth/")) throw new UnauthorizedError();
  if (!response.ok) throw new Error(await errorMessage(response));
  return response.status === 204 ? (undefined as T) : response.json();
}

const postJson = <T>(path: string, body?: unknown) => sendJson<T>("POST", path, body);

export type VideoViewer = Pick<User, "id" | "name" | "email">;

const viewingAccessPath = (nodeId: string) => `/api/nodes/${encodeURIComponent(nodeId)}/viewing-access`;
export const fetchVideoViewers = (nodeId: string, signal?: AbortSignal) =>
  sendJson<{ viewers: VideoViewer[] }>("GET", viewingAccessPath(nodeId), undefined, signal);
export const grantVideoViewer = (nodeId: string, email: string) =>
  sendJson<VideoViewer>("PUT", viewingAccessPath(nodeId), { email });
export const revokeVideoViewer = (nodeId: string, userId: string) =>
  sendJson<void>("DELETE", `${viewingAccessPath(nodeId)}/${encodeURIComponent(userId)}`);

export type InventorySearch = { node_ids: string[]; shelf_ids: string[]; rows: InventoryRow[] };

export function searchInventory(query: string, signal: AbortSignal) {
  const params = new URLSearchParams({ q: query });
  return getJson<InventorySearch>(`/api/inventory/search?${params}`, signal);
}

export async function fetchDashboard(): Promise<DashboardData> {
  const [inventory, events, nodes, shelves] = await Promise.all([
    getJson<InventoryRow[]>("/api/inventory"),
    getJson<StockEvent[]>("/api/events?limit=500"),
    getJson<ShelfNode[]>("/api/nodes"),
    getJson<Shelf[]>("/api/shelves"),
  ]);
  // Defaults for fields an older server doesn't send (e.g. while the server is still
  // redeploying after the dashboard), so no page breaks on a missing field.
  const fullNodes = nodes.map((n) => ({
    ...n,
    name: n.name ?? "",
    added: n.added ?? false,
    auto_added: n.auto_added ?? false,
    added_at: n.added_at ?? "",
    board_id: n.board_id ?? "",
    board_clash: n.board_clash ?? [],
    number: n.number ?? null,
    last_seen: n.last_seen ?? "",
    last_contact: n.last_contact ?? n.last_seen ?? "",
    // An older server doesn't send `online`: fall back to the old check-in rule.
    online: n.online ?? (!!n.last_seen && minutesAgo(n.last_seen) <= STALE_MINUTES),
  }));
  return { inventory, events, nodes: fullNodes, shelves };
}

export const createShelf = (name: string, node_id: string | null) => postJson<Shelf>("/api/shelves", { name, node_id });
export const updateShelf = (id: string, changes: { name?: string; node_id?: string | null }) =>
  sendJson<Shelf>("PATCH", `/api/shelves/${id}`, changes);
export const deleteShelf = (id: string) => sendJson<void>("DELETE", `/api/shelves/${id}`);

/** Settings the cameras pick up on their next heartbeat (within 5 minutes). */
export type Settings = {
  keep_images_days: number;
};

export const MAX_KEEP_IMAGES_DAYS = 3650; // matches server/settings.py
export const fetchSettings = () => getJson<Settings>("/api/settings");
export const updateSettings = (changes: Partial<Settings>) => sendJson<Settings>("PATCH", "/api/settings", changes);

/** A camera's Wi-Fi: the network it's on, and the latest change sent to it (server wifi.py). */
export type WifiStatus = "pending" | "sent" | "applied" | "failed" | "no_answer";
export type CameraWifi = {
  node_id: string;
  number?: number;
  name: string;
  online: boolean;
  current_ssid: string; // "" until the camera reports it
  update: {
    id: string; ssid: string; status: WifiStatus; error: string;
    requested_at: string; requested_by: string; finished_at: string;
  } | null;
};
export const fetchWifi = () => getJson<CameraWifi[]>("/api/wifi");
/** `nodeIds` empty = every camera. */
export const changeWifi = (ssid: string, password: string, nodeIds: string[]) =>
  postJson<{ status: string; node_ids: string[] }>("/api/wifi", { ssid, password, node_ids: nodeIds });
export const cancelWifi = (nodeId: string) => sendJson("DELETE", `/api/wifi/${encodeURIComponent(nodeId)}`);

/** The shelf name for a camera, or the camera ID when no shelf is assigned to it. */
/** What to call a camera: its shelf's name, else the name it was added under, else its ID. */
export function shelfName(nodeId: string, shelves: Shelf[], nodes: ShelfNode[] = []) {
  return shelves.find((s) => s.node_id === nodeId)?.name || nodes.find((n) => n.node_id === nodeId)?.name || nodeId;
}

/** Every camera ID the dashboard knows about: checked-in cameras plus any that sent stock. */
export function knownCameras(data: DashboardData) {
  return [...new Set([...data.nodes.map((n) => n.node_id), ...data.inventory.map((r) => r.node_id)])].sort();
}

/** An area of the photo, corners each 0-1000 across its width/height: [x0, y0, x1, y1]. */
export type BoxCorners = [number, number, number, number];

/** Boxes of one product taken in one count, since someone last clicked Seen (see server/snapshots.py). */
export type Removal = {
  id: string;
  name: string;
  taken: number;
  previous: number;
  current: number;
  captured_at: string;
};

/** A red mark: an area of the picture that changed when boxes were taken. */
export type TakenMark = {
  id: string;
  box: BoxCorners;
  label: string; // the product (or products) whose count dropped
  captured_at: string;
  carried?: boolean;
  earlier_events?: { label: string; captured_at: string }[];
};

export type ShelfPhoto = { reading_id: string; captured_at: string; url: string };
export type MarkedShelfPhoto = { photo: ShelfPhoto; marks: TakenMark[] };

/** What the Shelf view page shows for one camera. */
export type ShelfViewData = {
  node_id: string;
  photo: ShelfPhoto | null;
  // The photo is held on the one where boxes were taken until someone clicks Seen.
  newer_photo_waiting: boolean;
  marks: TakenMark[];
  earlier_removal_photos?: MarkedShelfPhoto[];
  removals: Removal[];
};

export const fetchShelfViews = () => getJson<ShelfViewData[]>("/api/shelf-views");
export const markRemovalsSeen = (nodeId: string) =>
  postJson<{ marked: number }>(`/api/nodes/${encodeURIComponent(nodeId)}/removals/seen`);

/** One turn in the Chat assistant conversation. */
export type ChatMessage = { role: "user" | "assistant"; content: string };

/** Ask the inventory assistant. Sends the conversation so far; returns its reply. */
export const sendChat = (messages: ChatMessage[]) =>
  postJson<{ reply: string }>("/api/assistant/chat", { messages }).then((r) => r.reply);

export const fetchMe = () => getJson<User>("/api/auth/me");
export const correctInventoryName = (row: InventoryRow, name: string) =>
  sendJson<InventoryRow>("PATCH", `/api/nodes/${encodeURIComponent(row.node_id)}/inventory/name`,
    { source_name: row.source_name ?? row.name, name });
export const login = (email: string, password: string) => postJson<User>("/api/auth/login", { email, password });
export const register = (name: string, email: string, password: string) =>
  postJson<User>("/api/auth/register", { name, email, password });
/** Changes the account's name and/or email; changing the email needs the current password. */
export const updateAccount = (changes: { name?: string; email?: string; current_password?: string }) =>
  sendJson<User>("PATCH", "/api/auth/me", changes);
export const logout = () => postJson("/api/auth/logout").catch(() => undefined);
/** Emails a reset link if the account exists. Succeeds either way, so it reveals nothing. */
export const forgotPassword = (email: string) => postJson("/api/auth/forgot-password", { email });
/** Sets a new password with the token from the emailed link, and logs this browser in. */
export const resetPassword = (token: string, password: string) =>
  postJson<User>("/api/auth/reset-password", { token, password });

export function minutesAgo(iso: string) {
  return (Date.now() - new Date(iso).getTime()) / 60000;
}

export function timeAgo(iso: string) {
  const mins = minutesAgo(iso);
  if (mins < 1) return "just now";
  if (mins < 60) return `${Math.floor(mins)} min ago`;
  if (mins < 24 * 60) return `${Math.floor(mins / 60)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

export function clockTime(iso: string) {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

const SHORT_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug", "Sept", "Oct", "Nov", "Dec"];

/** "9:15 AM, Sept 4": the time, then the date (with the year if it isn't this year). */
export function timeAndDate(iso: string) {
  const d = new Date(iso);
  const year = d.getFullYear() !== new Date().getFullYear() ? `, ${d.getFullYear()}` : "";
  return `${clockTime(iso)}, ${SHORT_MONTHS[d.getMonth()]} ${d.getDate()}${year}`;
}

export function dayLabel(iso: string) {
  const day = new Date(iso);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (day.toDateString() === today.toDateString()) return "Today";
  if (day.toDateString() === yesterday.toDateString()) return "Yesterday";
  return day.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
}

export function isToday(iso: string) {
  return new Date(iso).toDateString() === new Date().toDateString();
}

export function isReporting(node: ShelfNode) {
  return node.online;
}

const cameraPath = (nodeId: string) => `/api/cameras/${encodeURIComponent(nodeId)}`;
/** Adds a camera; `nodeId` only when adding a board that already reports under that ID. */
export const addCamera = (name: string, nodeId = "") => postJson<CameraKey>("/api/cameras", { name, node_id: nodeId });
export const renameCamera = (nodeId: string, name: string) => sendJson<{ name: string }>("PATCH", cameraPath(nodeId), { name });
export const newCameraKey = (nodeId: string) => postJson<CameraKey>(`${cameraPath(nodeId)}/key`);
export const removeCamera = (nodeId: string) => sendJson("DELETE", cameraPath(nodeId));
/** The node's numbered display name, including when an older API sends only its number. */
export const nodeLabel = (node: { node_label?: string | null; number?: number | null; node_id: string }) =>
  node.node_label || (node.number ? `Node-${node.number}` : node.node_id);

/** Sends a pick event: the camera takes a photo and counts within seconds. */
export const countNow = (nodeId: string) =>
  postJson<PickReply>(`/api/nodes/${encodeURIComponent(nodeId)}/pick`, { source: "", note: "Count now on the dashboard" });

export type StockLevel = "ok" | "low" | "out";

export function stockLevel(count: number): StockLevel {
  if (count === 0) return "out";
  if (count <= LOW_STOCK) return "low";
  return "ok";
}

export const STOCK_LABEL: Record<StockLevel, string> = { ok: "In stock", low: "Low", out: "Out of stock" };
