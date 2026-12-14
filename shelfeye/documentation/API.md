# ShelfEye API reference

**Base URL:** `https://shelfeye-server.onrender.com`

- Application API endpoints are under `/api`. Requests and responses are JSON unless stated otherwise.
- Times are ISO 8601 in UTC, for example `2026-12-08T19:03:03+00:00`.
- Backend errors usually include a `detail` field with a message or a list of validation errors. See [Status codes](#14-status-codes).
- Allow for the hosting service to wake up after inactivity when setting client timeouts.

## Contents

1. [Authentication](#1-authentication)
2. [Camera IDs and camera numbers](#2-camera-ids-and-camera-numbers)
3. [Account](#3-account)
4. [Stock data](#4-stock-data)
5. [Cameras](#5-cameras)
6. [Shelves](#6-shelves)
7. [Settings](#7-settings)
8. [Shelf photos and red marks](#8-shelf-photos-and-red-marks)
9. [Pick events](#9-pick-events)
10. [Camera Wi-Fi](#10-camera-wi-fi)
11. [Live view](#11-live-view)
12. [Chat assistant](#12-chat-assistant)
13. [Device endpoints](#13-device-endpoints)
14. [Status codes](#14-status-codes)
15. [All endpoints](#15-all-endpoints)
16. [Dashboard and server routes](#16-dashboard-and-server-routes)
17. [Local device endpoints](#17-local-device-endpoints)
18. [Windows hotspot firewall](#18-windows-hotspot-firewall)
19. [Counting from a relay video frame](#19-counting-from-a-relay-video-frame)
20. [Viewing permissions](#20-viewing-permissions)

---

## 1. Authentication

The tables mark session authentication as **Login**, Bearer authentication as **Device**, and public requests as **None**. **Firewall admin** and **Firewall agent** have separate access requirements described in [Windows hotspot firewall](#18-windows-hotspot-firewall). **Access admin** requires a signed-in account listed in the server's `SHELFEYE_ACCESS_ADMIN_IDS` setting.
**Viewer** requires an access admin or a signed-in account approved for the node. See [Viewing permissions](#20-viewing-permissions).

### Login: a session cookie (people and apps acting for a user)

`POST /api/auth/login` (or `/register`) sets a cookie named `shelfeye_session`. It is Secure, HttpOnly and SameSite=Lax by default, and valid for 30 days. Send it with every **Login** request.

```bash
curl -c cookies.txt -X POST https://shelfeye-server.onrender.com/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "you@example.com", "password": "your-password"}'

curl -b cookies.txt https://shelfeye-server.onrender.com/api/inventory
```

The server sends no CORS headers. A browser app on another domain must call the API through its own backend or a same-origin proxy.

Account limits use ten-minute windows shared across server workers. Signups allow 10 attempts per client address. Logins allow 60 per client address and 10 per normalized email. Forgot-password and reset-password each allow 30 per client address. Browser writes marked cross-site by Fetch Metadata are denied.

### Device: a Bearer token (cameras, sensors and other machines)

```
Authorization: Bearer <token>
```

| Token | What it is | What it allows |
|---|---|---|
| Shared device token | The server's `SHELFEYE_DEVICE_TOKEN` | Enrolling a new camera; sending pick events to any camera; acting as a camera that has no key of its own |
| Camera key (`sek_...`) | Issued once per camera by `/api/cameras/enroll`, `POST /api/cameras` or `POST /api/cameras/{id}/key` | Acting as that one camera only. Once a camera has a key, its device endpoints accept only that key. |

Keep tokens on servers and devices. Never put them in a web page or mobile app that others can read.

---

## 2. Camera IDs and camera numbers

Each camera has two identifiers:

| | Example | Notes |
|---|---|---|
| **Camera ID** (`node_id`) | `shelf-2` | Lowercase letters, digits and dashes, up to 40 characters, never only digits. All data is stored under it. |
| **Camera number** (`number`) | `1` | Camera 1, 2, 3… in the order cameras first joined. Permanent and never reused: after Camera 2 is removed, the next new camera is Camera 3. |

Anywhere a path contains `{node_id}`, either one works:

```
POST /api/nodes/1/pick    ≡    POST /api/nodes/shelf-2/pick
```

---

## 3. Account

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/auth/register` | None | Create an account and log in |
| POST | `/api/auth/login` | None | Log in |
| POST | `/api/auth/logout` | None | Clear the cookie and revoke the supplied session, if any |
| GET | `/api/auth/me` | Login | The logged-in user |
| PATCH | `/api/auth/me` | Login | Change name and/or email |
| POST | `/api/auth/forgot-password` | None | Email a password-reset link |
| POST | `/api/auth/reset-password` | None | Set a new password from the link |

### POST `/api/auth/register` → `201`
Request:
```json
{ "name": "Ama Mensah", "email": "ama@example.com", "password": "<15 or more characters>" }
```
Response (also sets the cookie):
```json
{ "id": "6750c1...", "name": "Ama Mensah", "email": "ama@example.com", "access_admin": false }
```
Errors:
- `400`: name missing, invalid email, or password under 15 characters.
- `409`: the email already has an account.
- `429`: the signup limit was reached. Use `Retry-After` to determine when to retry.

### POST `/api/auth/login`
Request: `{"email": "...", "password": "..."}`. The response is the user, and the cookie is set.
Errors: `401 Incorrect email or password`. This is the same for an unknown email and a wrong password.

### POST `/api/auth/logout`
Response: `{"status": "ok"}`. Clears the cookie.

### GET `/api/auth/me`
Response: `{"id", "name", "email", "access_admin"}`.
Errors: `401` if the session is missing or expired.

### PATCH `/api/auth/me`
Send only the fields to change:
```json
{ "name": "New Name" }
{ "email": "new@example.com", "current_password": "..." }
```
The response is the updated user.
Errors:
- `400`: invalid value (names up to 80 characters).
- `403`: `current_password` missing or wrong; it's needed to change the email.
- `409`: the email is already used by another account.

### POST `/api/auth/forgot-password`
Request: `{"email": "..."}`. A valid email address returns `{"status": "ok"}` whether or not the account exists. An invalid email address returns `400`.
If it does exist, the server emails a link to `<dashboard>/reset-password?token=...`. The link is single-use, expires in 60 minutes, and is sent at most once a minute per account.

### POST `/api/auth/reset-password`
Request: `{"token": "<from the link>", "password": "<new, 15+ characters>"}`.
The response is the user. It logs in this client and logs out all other sessions.
Errors: `400`: the link is invalid, expired or used, or the password is too short.

---

## 4. Stock data

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/inventory` | Login | Current count of every product |
| GET | `/api/inventory/search?q=...` | Login | Find nodes, shelves or displayed product names |
| GET | `/api/events` | Login | History of stock changes |
| GET | `/api/nodes` | Login | Every camera and its status |
| PATCH | `/api/nodes/{node_id}/inventory/name` | Login | Correct the name of one inventory row |

### GET `/api/inventory`
```json
[
  { "node_id": "shelf-2", "name": "Epilim Chrono 500", "count": 2,
    "label_text": "Epilim Chrono 500", "updated_at": "2026-12-08T19:06:05+00:00" }
]
```
- One row per product per camera.
- The dashboard treats a count of 2 or fewer as **Low** and 0 as **Out**. The API returns plain counts.
- `source_name` identifies the original inventory row. `name` is the display name after any staff correction. `name_corrected` marks a staff correction, and `name_reference` links to a published name match when available. Camera label text is an observation.
- `display_name` is the name shown in Inventory, including confirmed text read from the box or a staff correction.

### GET `/api/inventory/search?q=...`

Returns `{"node_ids": [], "shelf_ids": [], "rows": []}`. Search `Node` or `Nodes` to list all nodes, including nodes with no products yet. A number such as `13` or a label such as `Node-13` matches the exact permanent node number. An exact internal device ID also selects that node. Text queries match word beginnings in the displayed product name, node label, camera name, or shelf name. Numbers in a product query must match a whole number. The group IDs include matching nodes and unassigned shelves even when they have no inventory rows. The query can contain up to 120 characters.

### PATCH `/api/nodes/{node_id}/inventory/name`

Send `{"source_name": "<from GET /api/inventory>", "name": "Epilim"}` to edit only the product name. The response contains the updated row with its existing count and count timestamp. ShelfEye remembers the correction for that node and applies it to future exact matches of the original name or captured label. A missing row returns `404`. A name already used by another product on the node returns `409`.

### GET `/api/events?limit=50`
Newest first. `limit` is 1–500, default 50.
```json
[
  { "id": "8f0c3c2e-...:Epilim Chrono 500", "node_id": "shelf-2", "name": "Epilim Chrono 500",
    "previous": 2, "current": 0, "delta": -2, "captured_at": "2026-12-08T19:03:03+00:00" }
]
```
`delta < 0` means items were taken; `delta > 0` means items were added.

### GET `/api/nodes`
Sorted by camera number.
```json
[
  {
    "node_id": "shelf-2",
    "number": 1,
    "node_label": "Node-1",
    "name": "shelf-2",
    "added": true,
    "auto_added": true,
    "added_at": "2026-11-30T10:12:00+00:00",
    "last_seen": "2026-12-08T21:20:50+00:00",
    "last_contact": "2026-12-08T21:21:15+00:00",
    "online": true,
    "last_pick": { "id": "a258f4c7...", "at": "2026-12-08T21:30:00+00:00", "source": "weight-sensor", "note": "" },
    "live_view": true,
    "local_ip": "192.168.43.100",
    "local_view_url": "http://192.168.43.100/?key=...",
    "board_id": "D8:85:AC:DF:A7:80",
    "board_clash": [],
    "wifi_ssid": "gogoplus"
  }
]
```

| Field | Meaning |
|---|---|
| `number` | Camera number (see section 2) |
| `node_label` | Dashboard label derived from the permanent number, or `null` while unnumbered. Requests and records still use the existing `node_id`. |
| `name` | Default display name is the ID for self-enrolled cameras. Manually added cameras have the name supplied at creation. Unregistered cameras return an empty string. |
| `added` | `true` if the camera has its own key |
| `auto_added`, `added_at` | The camera enrolled itself, and when |
| `last_seen` | Last check-in or reading; `""` if never |
| `last_contact` | Last time the camera reached the server in any way |
| `online` | **On and connected now**, decided by the server. With live view on, a camera is offline after 90 s of silence; without it, after 7 minutes. |
| `last_pick` | The latest pick event sent to it, or `null` |
| `live_view` | The camera can stream live video through the server |
| `can_view_video` | The signed-in account can view this node's live video and shelf photos |
| `count_from_video` | The relay supports counting from a fresh JPEG frame |
| `video_count` | Latest relay count, with `id`, `status` and `message`, or `null` |
| `local_ip`, `local_view_url` | Local view address and URL for access admins. Empty for other accounts or when the node does not report local viewing. |
| `board_id` | The board's MAC address |
| `board_clash` | Two MAC addresses if two boards reported under this ID in the last 2 hours |
| `wifi_ssid` | The Wi-Fi network the camera last reported |

---

## 5. Cameras

Cameras normally enroll themselves (section 13), so these endpoints are for naming cameras and managing their keys.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/cameras` | Access admin | Add a camera by hand |
| PATCH | `/api/cameras/{node_id}` | Access admin | Rename |
| POST | `/api/cameras/{node_id}/key` | Access admin | Issue a new key |
| DELETE | `/api/cameras/{node_id}` | Access admin | Remove |

### POST `/api/cameras` → `201`
Request:
```json
{ "name": "Front shelf", "node_id": "" }
```
Leave `node_id` empty to have one made from the name.
Response:
```json
{ "node_id": "front-shelf", "name": "Front shelf", "key": "sek_...", "number": 2 }
```
Store the returned key securely. Management endpoints never read back an existing key. The key endpoint issues a replacement.
Errors:
- `400`: invalid name or ID (names up to 60 characters; IDs can't be only digits).
- `409`: the ID is already added.

### PATCH `/api/cameras/{node_id}`
Request: `{"name": "Back shelf"}`. Response: `{"node_id", "name"}`.
Errors: `404`: no such camera.

### POST `/api/cameras/{node_id}/key`
Response: `{"node_id", "key"}`. The old key stops working immediately. A camera that enrolled itself picks up a new key on its own within 5 minutes.

### DELETE `/api/cameras/{node_id}`
Response: `{"status": "ok"}`.
- Removes the camera's current counts, photos and marks. Its past events stay.
- Any shelf the camera was assigned to is left without a camera.
- The camera's number is not reused.
- A camera that is still running enrolls again as a new camera.

---

## 6. Shelves

A shelf is a named location, optionally linked to one camera.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/shelves` | Login | List, oldest first |
| POST | `/api/shelves` | Login | Create → `201` |
| PATCH | `/api/shelves/{shelf_id}` | Login | Rename or change its camera |
| DELETE | `/api/shelves/{shelf_id}` | Login | Delete → `204` |

Request (POST):
```json
{ "name": "Pharmacy aisle 1", "node_id": "shelf-2" }
```
Response:
```json
{ "id": "6750...", "name": "Pharmacy aisle 1", "node_id": "shelf-2", "created_at": "2026-12-01T09:00:00+00:00" }
```
- PATCH accepts `name` and/or `node_id`. `"node_id": null` unlinks the camera.
- Errors: `404` no such shelf; `409` the name is taken, or the camera is already on another shelf.

---

## 7. Settings

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/settings` | Login | `{"keep_images_days": 365}` |
| PATCH | `/api/settings` | Login | `{"keep_images_days": 90}`: 1–3650 days. Cameras apply it within 5 minutes. |

---

## 8. Shelf photos and red marks

When a device uploads a count photo, ShelfEye can show it with outlines for boxes that were taken. The marks stay visible until someone marks them as seen.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/shelf-views` | Login | Photos and marks for nodes the account can view |
| GET | `/api/photos/{reading_id}` | Viewer | A photo (`image/jpeg`) |
| GET | `/api/photos/{reading_id}/compare` | Viewer | Before/after comparison image (`image/jpeg`) |
| POST | `/api/nodes/{node_id}/removals/seen` | Viewer | Clear a camera's marks |

### GET `/api/shelf-views`
```json
[
  {
    "node_id": "shelf-2",
    "photo": { "reading_id": "8f0c3c2e-...", "captured_at": "2026-12-08T19:03:03+00:00", "url": "/api/photos/8f0c3c2e-..." },
    "newer_photo_waiting": false,
    "marks": [ { "id": "8f0c...:m0", "box": [120, 340, 260, 610], "label": "Epilim Chrono 500", "captured_at": "..." } ],
    "removals": [ { "id": "8f0c...:Epilim Chrono 500", "name": "Epilim Chrono 500", "taken": 2,
                    "previous": 2, "current": 0, "captured_at": "..." } ]
  }
]
```
- `box` is `[x0, y0, x1, y1]`, each 0–1000 across the photo's width and height. To draw it on an image of width `W` and height `H`, use `x = x0 * W / 1000`, and so on.
- `photo` is `null` if no photo has been uploaded. When an unseen removal has a photo, the response holds that photo. `newer_photo_waiting` is `true` if a newer upload exists.
- `marks` contains outlines in the selected photo's coordinates, including earlier unseen outlines that can be aligned to it. Repeated outlines from different counts for the same spot share the newest outline and preserve their original times in `earlier_events`. `carried` marks an outline projected from an older photo. `earlier_removal_photos` contains original photos and outlines for marks that cannot be safely aligned. `removals` includes all unseen stock changes for the node.
- The 5 newest photos per camera are kept, plus any photo with unseen marks.

### POST `/api/nodes/{node_id}/removals/seen`
Response: `{"status": "ok", "marked": 2}`.

### GET `/api/photos/{reading_id}/compare`
Errors: `404` if the earlier photo is no longer kept; `503` if image comparison is unavailable on the server.

---

## 9. Pick events

A **pick event** tells a camera "items were just taken, count now". Use it to connect a weight or door sensor, a till or POS, a script, or any other system to ShelfEye.

### POST `/api/nodes/{node_id}/pick` → `202`

**Auth:** Device (the shared device token or that camera's key), or Login.

Request (body optional):
```json
{ "source": "weight-sensor", "note": "Bay 3" }
```

| Field | Type | Notes |
|---|---|---|
| `source` | string, ≤ 60 characters | What sent it; shown on the dashboard. Default: `"device"`, or the user's name with Login. |
| `note` | string, ≤ 200 characters | Optional free text |

Response:
```json
{
  "status": "queued",
  "pick_id": "a258f4c7d4ee40b6a1706a52a7a48445",
  "camera_online": true,
  "message": "The camera will count within a few seconds; the result shows on the dashboard in about a minute."
}
```
Errors: `401` (missing or wrong token); `404` (no such camera); `422` (field too long).

The server delivers a queued pick in a live-wait response or at the next heartbeat. On ESP32-S3, a pick triggers two captures 10 seconds apart before counting. Counts appear in `/api/inventory` after upload, and any changes appear in `/api/events`. The time depends on camera availability, motion, and the counting and upload requests. The current Raspberry Pi client does not act on queued picks.

**Behaviour to rely on:**
- An offline camera has one pending pick slot. A newer request replaces that slot, and each accepted request is recorded in pick history.
- ESP32-S3 can defer counting while live view is active. It waits up to 30 seconds between settling retries and can count after three motion retries.
- Each POST creates a new pick ID. Repeating the request can trigger another count.

**Examples**

curl:
```bash
curl -X POST https://shelfeye-server.onrender.com/api/nodes/1/pick \
  -H "Authorization: Bearer $SHELFEYE_DEVICE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"source": "weight-sensor"}'
```

JavaScript (server-side):
```js
const res = await fetch("https://shelfeye-server.onrender.com/api/nodes/1/pick", {
  method: "POST",
  headers: {
    Authorization: `Bearer ${process.env.SHELFEYE_DEVICE_TOKEN}`,
    "Content-Type": "application/json",
  },
  body: JSON.stringify({ source: "till" }),
});
if (res.status !== 202) throw new Error((await res.json()).detail);
```

Python:
```python
import os, requests
r = requests.post(
    "https://shelfeye-server.onrender.com/api/nodes/1/pick",
    headers={"Authorization": f"Bearer {os.environ['SHELFEYE_DEVICE_TOKEN']}"},
    json={"source": "door-sensor"},
    timeout=60,
)
r.raise_for_status()
```

Arduino / ESP32:
```cpp
HTTPClient http;
http.begin("https://shelfeye-server.onrender.com/api/nodes/1/pick");
http.addHeader("Authorization", "Bearer " + deviceToken);
http.addHeader("Content-Type", "application/json");
int status = http.POST("{\"source\":\"weight-sensor\"}");   // 202 = queued
http.end();
```

### GET `/api/nodes/{node_id}/picks?limit=20`
**Login.** Recent pick events for the camera, newest first (`limit` up to 100).
```json
[ { "id": "a258f4c7...", "at": "2026-12-08T21:30:00+00:00", "source": "weight-sensor", "note": "", "node_id": "shelf-2" } ]
```

---

## 10. Camera Wi-Fi

Moves cameras to a different Wi-Fi network remotely.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/wifi` | Login | Each camera's network and the status of the latest change |
| POST | `/api/wifi` | Access admin | Send a new network → `202` |
| DELETE | `/api/wifi/{node_id}` | Access admin | Cancel a change not yet delivered |

### POST `/api/wifi` → `202`
Request:
```json
{ "ssid": "Pharmacy-WiFi", "password": "secret-pass", "node_ids": ["1"] }
```

| Field | Notes |
|---|---|
| `ssid` | 1–32 UTF-8 bytes after trimming |
| `password` | 8–63 characters, or `""` for an open network |
| `node_ids` | Camera IDs or numbers. Empty (`[]`) sends it to **every** camera. |

Response: `{"status": "queued", "node_ids": ["shelf-2"]}`.
Errors: `400` (invalid name or password); `404` (unknown camera).

### GET `/api/wifi`
```json
[
  { "node_id": "shelf-2", "number": 1, "name": "shelf-2", "online": true, "current_ssid": "gogoplus",
    "update": { "id": "4dd84e62...", "ssid": "Pharmacy-WiFi", "status": "applied", "error": "",
                "requested_at": "...", "requested_by": "Ama Mensah", "finished_at": "..." } }
]
```
`update` is `null` if no change has been sent. Its `status` is one of:

| `status` | Meaning |
|---|---|
| `pending` | Waiting for the camera to come online. Can be cancelled. |
| `sent` | Delivered; the camera is trying the network (up to about a minute) |
| `applied` | Connected, and the camera reached the server over the new network |
| `failed` | Didn't work. The camera stayed on its previous network, and `error` gives the reason. |
| `no_answer` | Delivered more than 3 minutes ago with no result |

**Safety rules built into the camera:**
- The camera keeps the new network only once it has connected **and** reached the server over it. Otherwise it goes back to its previous network.
- Its original network, from its settings file, always remains a fallback.
- The server removes the stored password when it hands the update to the camera. Only the authenticated device delivery response includes it. Dashboard Wi-Fi responses omit passwords.

### DELETE `/api/wifi/{node_id}`
Response: `{"status": "ok"}`.
Errors: `409` if the camera has already received the change.

---

## 11. Live view

### GET `/api/nodes/{node_id}/stream`
**Viewer.** Live video as MJPEG (`multipart/x-mixed-replace; boundary=FRAME`). Use it directly as an image source:
```html
<img src="/api/nodes/1/stream">
```
- The first frame can take up to 2 minutes if the camera is in the middle of a count.
- The stream ends if no frame arrives in that time, or when frames stop for 15 s. Reconnect to resume.
- Standard camera firmware can pause counting during live view. Relay frame counts can run with live view open or closed.

The dashboard uses `?format=events` for playback on phones and other browsers. This returns
`text/event-stream` over HTTPS with the same ShelfEye session requirement. Each `frame`
event contains one base64-encoded JPEG. Comment lines keep the connection active while the
camera prepares its first frame. The connection renews about every 45 seconds. An
`EventSource` client reconnects automatically and the server briefly keeps the camera
streaming across the renewal. Close the event source when the viewer closes.
Both formats recheck the session and node permission roughly every five seconds while
streaming. If access ends, the server closes the stream. The event format first sends
`access-ended` with `signed-out` or `denied`.

---

## 12. Chat assistant

### POST `/api/assistant/chat`
**Login.** Answers read-only questions about stock, activity, node status and counts, shelf assignments, picks, Wi-Fi changes, and photo and removal records.

Request: the conversation so far, ending with the user's question:
```json
{ "messages": [
  { "role": "user", "content": "What is running low?" },
  { "role": "assistant", "content": "Epilim Chrono 500 has 2 left." },
  { "role": "user", "content": "What is Node-1 reporting?" }
] }
```
Response: `{"reply": "..."}`.

Limits:
- The last message must be from the user, up to 1,500 characters.
- Only the last 16 messages are used.
- 20 questions per user per minute.

Errors: `400`, `429`, `502`, `503`.

---

## 13. Device endpoints

All of these endpoints use **Device** authentication. Send `X-Board-Id: <MAC address>` on heartbeat, reading, and Wi-Fi result requests. Enrollment takes `board_id` in the request body. The live and photo routes do not use that header.

ESP32-S3 uses WebSockets for live video and supports picks, Wi-Fi updates and count-photo uploads. The current Raspberry Pi client enrolls, sends heartbeats and automatic counts, and uses HTTP JPEG frames for live video. It keeps counted stills locally and does not apply dashboard picks or Wi-Fi changes.

| Method | Path | When |
|---|---|---|
| POST | `/api/cameras/enroll` | First start-up: obtain a camera ID, number and key |
| POST | `/api/nodes/{node_id}/heartbeat` | Every 5 minutes |
| POST | `/api/nodes/{node_id}/readings` | After each count |
| POST | `/api/nodes/{node_id}/readings/{reading_id}/photo` | After each count |
| GET | `/api/nodes/{node_id}/live/wait` | Continuously: receive viewers, pick events and Wi-Fi changes |
| WS | `/api/nodes/{node_id}/live/ws` | While someone watches: send video frames |
| POST | `/api/nodes/{node_id}/live/frame` | Alternative to the WebSocket: one frame per request |
| POST | `/api/nodes/{node_id}/wifi/result` | After trying a new Wi-Fi network |

### POST `/api/cameras/enroll`
**Auth:** the shared device token only.
Request: `{"board_id": "D8:85:AC:DF:A7:80", "node_id": "shelf-2"}`. `node_id` is the ID the device would like, and is optional.
Response: `{"node_id": "shelf-2", "name": "shelf-2", "key": "sek_...", "number": 1}`.
- The same `board_id` always gets the same camera back, with a new key.
- If the requested ID belongs to another board, a different ID is assigned.

Store the key on the device and use it for every other call.

### POST `/api/nodes/{node_id}/heartbeat`
Request:
```json
{ "live_view": true, "local_ip": "192.168.43.100", "local_view_key": "...", "wifi_ssid": "gogoplus" }
```
Response:
```json
{ "status": "ok", "settings": { "keep_images_days": 365 }, "count": false, "number": 3 }
```
- `number` is included when the camera has an assigned number. ESP32-S3 uses it in its network name, for example `Node-3`.
- `count: true` means a pick event is waiting: count now.
- A `wifi` object (see `/live/wait`) means a new network is waiting.
- `401` means the key was replaced or the camera removed: enroll again.

### POST `/api/nodes/{node_id}/readings`
A complete snapshot of the shelf. Products missing from `items` are removed from the inventory.
```json
{
  "reading_id": "8f0c3c2e-...",
  "captured_at": "2026-12-08T19:03:03+00:00",
  "items":   [ { "name": "Epilim Chrono 500", "count": 0, "label_text": "" } ],
  "changes": [ { "name": "Epilim Chrono 500", "previous": 2, "current": 0, "delta": -2 } ],
  "changed_grid": "0001100...", "grid_w": 32, "grid_h": 24
}
```
- Response: `{"status": "ok"}`, or `{"status": "duplicate"}` for a `reading_id` already received. Retrying is safe.
- `changed_grid` is optional: one character per cell, row by row, `"1"` = changed since the last count.

### POST `/api/nodes/{node_id}/readings/{reading_id}/photo?captured_at=...`
- The body is the raw JPEG (`Content-Type: image/jpeg`), up to 4 MiB. Omit `captured_at` to use the server receipt time.
- Response: `{"status": "ok"}`.
- Errors: `400` if it isn't a JPEG; `413` if it's too large.

### GET `/api/nodes/{node_id}/live/wait`
Held open for up to 25 seconds when quiet. A viewer or pick signal wakes the wait. Call again when idle.
```json
{ "watching": false, "count": true, "pick": { "id": "a258f4c7...", "source": "weight-sensor" },
  "wifi": { "id": "4dd84e62...", "ssid": "Pharmacy-WiFi", "password": "secret-pass" } }
```

| Field | Action |
|---|---|
| `watching: true` | Start sending video frames |
| `count: true` | A pick event: count now |
| `wifi` (only when present) | Switch to this network, then report to `/wifi/result` |

### WS `/api/nodes/{node_id}/live/ws`
- Send the `Authorization` header in the WebSocket handshake.
- Send each JPEG frame (up to 2 MiB) as a binary message.
- The server sends `{"watching": false}` when the last viewer leaves; stop then.

### POST `/api/nodes/{node_id}/live/frame`
Send one JPEG as `Content-Type: image/jpeg` (up to 2 MiB). The response has a boolean `watching` field. Stop sending frames when it is `false`. An empty or oversized frame returns `400`.

### POST `/api/nodes/{node_id}/wifi/result`
Request: `{"id": "<wifi id>", "ok": true, "ssid": "Pharmacy-WiFi", "error": ""}`. Response: `{"status": "ok"}`.

---

## 14. Status codes

| Code | Meaning |
|---|---|
| 200 | OK |
| 201 | Created |
| 202 | Accepted (queued for the camera) |
| 204 | Deleted (no body) |
| 400 | Invalid request; `detail` explains |
| 401 | Not logged in or session expired; or a missing or wrong device token or camera key |
| 403 | Logged in, but the current password is missing or wrong (changing email) |
| 404 | No such camera, shelf or photo |
| 409 | Already exists, or conflicts with the current state |
| 413 | Shelf photo larger than 4 MiB |
| 422 | Request validation failed. FastAPI typically returns a list of field errors in `detail`. |
| 429 | Too many requests. Account routes include a `Retry-After` header. |
| 502 | An upstream service (OpenAI) couldn't be reached |
| 503 | A feature isn't configured on the server, or the database is unavailable |

---

## 15. All endpoints

| # | Method | Path | Auth |
|---|---|---|---|
| 1 | POST | `/api/auth/register` | None |
| 2 | POST | `/api/auth/login` | None |
| 3 | POST | `/api/auth/logout` | None |
| 4 | GET | `/api/auth/me` | Login |
| 5 | PATCH | `/api/auth/me` | Login |
| 6 | POST | `/api/auth/forgot-password` | None |
| 7 | POST | `/api/auth/reset-password` | None |
| 8 | GET | `/api/inventory` | Login |
| 9 | GET | `/api/events` | Login |
| 10 | GET | `/api/nodes` | Login |
| 11 | POST | `/api/cameras` | Access admin |
| 12 | PATCH | `/api/cameras/{node_id}` | Access admin |
| 13 | POST | `/api/cameras/{node_id}/key` | Access admin |
| 14 | DELETE | `/api/cameras/{node_id}` | Access admin |
| 15 | GET | `/api/shelves` | Login |
| 16 | POST | `/api/shelves` | Login |
| 17 | PATCH | `/api/shelves/{shelf_id}` | Login |
| 18 | DELETE | `/api/shelves/{shelf_id}` | Login |
| 19 | GET | `/api/settings` | Login |
| 20 | PATCH | `/api/settings` | Login |
| 21 | GET | `/api/shelf-views` | Login |
| 22 | GET | `/api/photos/{reading_id}` | Viewer |
| 23 | GET | `/api/photos/{reading_id}/compare` | Viewer |
| 24 | POST | `/api/nodes/{node_id}/removals/seen` | Viewer |
| 25 | POST | `/api/nodes/{node_id}/pick` | Device or Login |
| 26 | GET | `/api/nodes/{node_id}/picks` | Login |
| 27 | GET | `/api/wifi` | Login |
| 28 | POST | `/api/wifi` | Access admin |
| 29 | DELETE | `/api/wifi/{node_id}` | Access admin |
| 30 | GET | `/api/nodes/{node_id}/stream` | Viewer |
| 31 | POST | `/api/assistant/chat` | Login |
| 32 | POST | `/api/cameras/enroll` | Device (shared token) |
| 33 | POST | `/api/nodes/{node_id}/heartbeat` | Device |
| 34 | POST | `/api/nodes/{node_id}/readings` | Device |
| 35 | POST | `/api/nodes/{node_id}/readings/{reading_id}/photo` | Device |
| 36 | GET | `/api/nodes/{node_id}/live/wait` | Device |
| 37 | WS | `/api/nodes/{node_id}/live/ws` | Device |
| 38 | POST | `/api/nodes/{node_id}/live/frame` | Device |
| 39 | POST | `/api/nodes/{node_id}/wifi/result` | Device |
| 40 | GET | `/api/nodes/{node_id}/firewall` | Firewall admin |
| 41 | PUT | `/api/nodes/{node_id}/firewall` | Firewall admin |
| 42 | POST | `/api/nodes/{node_id}/firewall/agent-key` | Firewall admin |
| 43 | DELETE | `/api/nodes/{node_id}/firewall/agent-key` | Firewall admin |
| 44 | GET | `/api/nodes/{node_id}/firewall/agent/policy` | Firewall agent |
| 45 | PUT | `/api/nodes/{node_id}/firewall/agent/report` | Firewall agent |
| 46 | GET | `/api/nodes/{node_id}/video-count` | Device (camera key) |
| 47 | PUT | `/api/nodes/{node_id}/video-count/{pick_id}` | Device (camera key) |
| 48 | POST | `/api/nodes/{node_id}/video-count/{pick_id}/failed` | Device (camera key) |
| 49 | PATCH | `/api/nodes/{node_id}/inventory/name` | Login |
| 50 | GET | `/api/inventory/search` | Login |
| 51 | GET | `/api/nodes/{node_id}/viewing-permission` | Viewer |
| 52 | GET | `/api/nodes/{node_id}/viewing-access` | Access admin |
| 53 | PUT | `/api/nodes/{node_id}/viewing-access` | Access admin |
| 54 | DELETE | `/api/nodes/{node_id}/viewing-access/{user_id}` | Access admin |

## 16. Dashboard and server routes

The dashboard at `https://shelfeye-gogoplus.vercel.app` forwards `/api/*` to `SHELFEYE_API_URL`. Its dedicated `GET /api/nodes/{node_id}/stream` handler forwards the session cookie and relays the MJPEG response. Next.js also supplies `HEAD` and `OPTIONS` for that handler. Devices connect directly to the backend for WebSockets.

| Dashboard route | Access and purpose |
|---|---|
| `/` | Session. Overview |
| `/inventory` | Session. Current stock by node |
| `/activity` | Session. Stock changes |
| `/shelf` | Session. Shelf photos and removal marks |
| `/cameras` | Session. Nodes, count requests and live view |
| `/viewing-access` | Access admin. Assign or revoke viewing access and preview feeds. Optional `node` query selects a node ID. |
| `/chat` | Session. ShelfEye assistant |
| `/settings` | Session. Shelves, Wi-Fi and account |
| `/login` | Public. Sign in |
| `/register` | Create an account |
| `/forgot-password` | Public. Request a reset link |
| `/reset-password` | Public. Set a password using the reset token |
| `/icon.svg` | Public. Dashboard icon |

FastAPI serves `GET` and `HEAD` for `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, and `/redoc` on the backend. The OpenAPI schema covers HTTP routes. Use section 13 for the device WebSocket.

## 17. Local device endpoints

The production ESP32-S3 serves these routes on the local network with `LOCAL_VIEW` enabled. The node's **Fast local view** link supplies its address and view key.

| Method and port | Path and query | Purpose |
|---|---|---|
| GET / 80 | `/?key={view_key}` | HTML page with local video and rotation controls |
| GET / 80 | `/rotate?key={view_key}&turn={direction}` | Rotate by 90 degrees using `left` or `right`. Saves and returns the angle. |
| GET / 81 | `/stream?key={view_key}` | MJPEG video. A missing or incorrect key returns `403`. |

The Raspberry Pi production client relays live video through the backend. The separate diagnostic preview, `device/preview.py`, serves the following on port 8080 by default without authentication.

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Diagnostic preview page |
| GET | `/index.html` | Alternate diagnostic preview page URL |
| GET | `/stream.mjpg` | Diagnostic MJPEG feed |

The separate ESP32-S3 AI test firmware serves these routes on its local network without the production view key.

| Method and port | Path and query | Purpose |
|---|---|---|
| GET / 80 | `/` | Test interface |
| GET / 80 | `/status` | Latest test state and results as JSON |
| GET / 80 | `/cmd?line={command}` | Queue a test command and return the queue status |
| GET / 80 | `/mask` | Latest binary detection mask, when available |
| GET / 81 | `/stream` | Test MJPEG stream |

## 18. Windows hotspot firewall

The backend stores the approved policy and the Windows service's reported status. The Windows service must be installed with local administrator approval and must apply the rule on the PC that hosts the hotspot. The policy describes a single supported rule, `windows_hotspot_camera_gateway_block`, that targets the registered camera's traffic to the Windows hotspot gateway. Local peer access requires separate controls. The API accepts structured approval and status messages.

**Firewall admin** uses a regular ShelfEye session plus the account ID in the server's comma-separated `SHELFEYE_FIREWALL_ADMIN_IDS` environment variable. Obtain the account ID from `GET /api/auth/me`. An empty allowlist denies firewall administration. **Firewall agent** uses a separate `Authorization: Bearer sef_...` key for one camera, provisioned locally when setting up the Windows service. The camera key and shared device token are only for existing device routes.

| Method | Path under `/api/nodes/{node_id}/firewall` | Request and result |
|---|---|---|
| GET | `/` (omit trailing slash) | Returns policy, pairing state, and last report. |
| PUT | `/` (omit trailing slash) | Send `{ "enabled": true }` to approve the rule or `{ "enabled": false }` to withdraw approval. Enabling requires a paired agent. Repeating the same setting keeps its revision. |
| POST | `/agent-key` | Pairs a service for a registered camera with a known unicast MAC. Returns `201` and `agent_key` once, with the status. Reissuing the key invalidates the previous key and resets approval to disabled. |
| DELETE | `/agent-key` | Revokes the key and disables approval. Unpair the service before removing the camera record. |
| GET | `/agent/policy` | Returns `node_id`, `camera_mac`, `kind`, `enabled`, `revision`, `poll_seconds` and `lease_seconds`. |
| PUT | `/agent/report` | Send `{ "revision": 2, "state": "active" }` with the revision fetched from the policy. The other valid states are `inactive` and `error`. Success returns `{ "status": "ok" }`. A superseded revision or an active report for a disabled policy returns `409`. |

The admin response includes `policy`, `agent_paired`, `status`, `last_report`, `updated_at`, and `updated_by`. The `status` is `unpaired`, `pending`, `active`, `inactive`, `disabled`, `error`, or `stale`. A new revision invalidates the old report. A report for the current revision becomes stale after 120 seconds. `active` reflects the Windows service's report, so live playback and remote iWFCam access still require a separate test.

The service polls every 30 seconds and reports its observed state after reconciliation, including when it stays the same. It verifies that the registered `camera_mac` matches its locally approved camera on the intended hotspot before installing the rule. A successful enabled policy grants a 120-second lease. On disablement or key revocation, the service removes the local rule. When the backend is unreachable, it removes the rule when the last lease expires. See the [Windows service setup](../device/firewall-service/README.md).

## 19. Counting from a relay video frame

An enrolled relay signals support with `"count_from_video": true` in its heartbeat. The backend echoes the accepted capability. Existing cameras can keep their usual on-device counting flow.

**Count now** uses the existing `POST /api/nodes/{node_id}/pick` endpoint. For a video-count relay, this queues one job for the node. Additional pick requests during an active count return the same pick ID. The job remains queued when the relay cannot reach the camera.

The relay sends its dedicated camera key with each request.

| Method | Path after `/api/nodes/{node_id}` | Result |
|---|---|---|
| GET | `/video-count` | Returns `{"pick_id": "..."}` or `{"pick_id": null}`. Reading the queue does not remove the job. |
| PUT | `/video-count/{pick_id}` | Sends one fresh complete JPEG with `Content-Type: image/jpeg`, at most 2 MiB. The backend counts the photo once and returns its status. |
| POST | `/video-count/{pick_id}/failed` | Marks the queued request failed when the relay could not capture a fresh frame. |

The dashboard reads `video_count` from `GET /api/nodes`. Its status is `queued`, `processing`, `complete` or `failed`. A captured JPEG is saved under `pick-{pick_id}` before analysis. Each visible box counts as one unit. Dosage and pack size do not split the product total. If capture or analysis fails, the prior inventory stays visible. Counting uses the backend's `OPENAI_API_KEY` and the optional `SHELFEYE_VIDEO_COUNT_MODEL` setting.

The server checks detected names against [DailyMed](https://dailymed.nlm.nih.gov/dailymed/webservices-help/v2/drugnames_api.cfm) for exact matches. Epilim Chrono uses a formulation-level inventory name so a recognized label variation does not create a stock movement. The reference links to the printed strength when the current reading includes it, such as [Epilim Chrono 500](https://www.medicines.org.uk/emc/product/1444/smpc), and to the product family otherwise. Local registration can be checked separately in the [Ghana FDA Products Register](https://verifypermit.fdaghana.gov.gh/publicsearch).

The analyzer sends one vision request with the full frame and four overlapping, enlarged crops. It counts individual packages in the original frame and reads strength separately from the product name. Repeated detections of the same carton are collapsed using their positions. A shared strength is only displayed when it applies to every visible box in the product row. The default model is `gpt-5.4`. [OpenAI images and vision guide](https://developers.openai.com/api/docs/guides/images-vision)

## 20. Viewing permissions

Access admins listed in `SHELFEYE_ACCESS_ADMIN_IDS` can view all nodes and manage approvals. Other accounts need explicit approval for each node. Stock counts and activity remain visible to signed-in inventory users.

| Method | Path under `/api/nodes/{node_id}` | Access and result |
|---|---|---|
| GET | `/viewing-permission` | Returns `204` for an approved viewer, `401` for a missing or expired session, or `403` if viewing access is required. |
| GET | `/viewing-access` | Access admin. Returns `{"viewers":[{"id":"<account id>","name":"<staff name>","email":"<email>"}]}`. |
| PUT | `/viewing-access` | Access admin. Sends `{"email":"<existing account email>"}` and returns the approved account. Sending the same grant again is safe. |
| DELETE | `/viewing-access/{user_id}` | Access admin. Revokes the account's grant and returns `204`. |

Administrators can use **Nodes → Manage viewing access**. Use **Open live view** for remote playback. The **Fast local view** link on eligible ESP32 nodes is a separate local connection that uses the device's key.
