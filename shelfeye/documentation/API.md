# ShelfEye API reference

**Base URL:** `https://shelfeye-server.onrender.com`

Every endpoint lives under `/api`. Requests and responses are JSON unless stated otherwise. Errors come back as `{"detail": "a message you can show to people"}` with a matching HTTP status.

> The server is on Render's free tier, so the first request after a quiet spell can take up to a minute while it wakes up.

FastAPI also generates interactive docs from the code:
- Swagger UI: `https://shelfeye-server.onrender.com/docs`
- OpenAPI JSON: `https://shelfeye-server.onrender.com/openapi.json`

### Camera numbers

Every camera has a permanent **number** (Camera 1, Camera 2, …), given out in the order cameras first join. Wherever a URL has `{node_id}`, you can use either the camera's ID or its number:

```
POST /api/nodes/1/pick        is the same as        POST /api/nodes/shelf-2/pick
```

- Numbers never change. Restarting, re-flashing or moving a board to new Wi-Fi keeps its number.
- Numbers are **never reused**: if Camera 2 is removed, the next new camera is Camera 3, so a number saved in a sensor or script can't end up pointing at a different shelf.
- The camera ID stays what counts, photos and history are filed under, and what the board itself sends.
- Camera IDs can't be only digits, because those are kept for numbers.

---

## Contents

1. [Authentication](#1-authentication)
2. [Account](#2-account-apiauth)
3. [Stock data](#3-stock-data)
4. [Cameras](#4-cameras-dashboard)
5. [Shelves](#5-shelves)
6. [Settings](#6-settings)
7. [Shelf view: photos and red marks](#7-shelf-view-photos-and-red-marks)
8. [Pick events: count now](#8-pick-events-count-now)
9. [Live view](#9-live-view)
10. [Chat assistant](#10-chat-assistant)
11. [Board endpoints](#11-board-endpoints-called-by-the-esp32--raspberry-pi)
12. [Camera Wi-Fi](#12-camera-wi-fi)
13. [Status codes](#13-status-codes)
14. [All endpoints at a glance](#14-all-endpoints-at-a-glance)

---

## 1. Authentication

There are two kinds of caller, and they authenticate differently.

### People (the dashboard): a session cookie

Logging in or registering sets a cookie called `shelfeye_session`. It is `HttpOnly` and lasts 30 days. Send it with every dashboard request. In the tables below these endpoints are marked **Login**.

```bash
# Log in and keep the cookie in a file
curl -c cookies.txt -X POST https://shelfeye-server.onrender.com/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "you@example.com", "password": "your-password"}'

# Send the cookie on later requests
curl -b cookies.txt https://shelfeye-server.onrender.com/api/inventory
```

The dashboard on Vercel calls `/api/...` on its own address, and Next.js forwards those calls to this server. That's why the server needs no CORS setup.

### Boards and other devices: a Bearer token

Boards send `Authorization: Bearer <token>`. The token is one of:

| Token | Where it comes from | What it can do |
|---|---|---|
| **Camera key** (`sek_...`) | Made by the server when a board adds itself (`/api/cameras/enroll`) or when someone adds a camera on the dashboard | Act as that one camera only |
| **Shared device token** | `SHELFEYE_DEVICE_TOKEN` on the server and in the board's `.env` | Add a new board (`/enroll`); act as a camera that hasn't been added yet; send pick events to any camera |

Once a camera has its own key, the server accepts board data for it **only** with that key. Boards also send `X-Board-Id: <MAC address>`, so the server can notice two boards using the same camera ID.

In the tables below these endpoints are marked **Device**.

> Keep both kinds of token private. Anyone who has one can send data as your cameras.

---

## 2. Account (`/api/auth`)

| Method | Path | Auth | What it does |
|---|---|---|---|
| POST | `/api/auth/register` | None | Create an account and log in |
| POST | `/api/auth/login` | None | Log in |
| POST | `/api/auth/logout` | Login | Log out (deletes the session) |
| GET | `/api/auth/me` | Login | The logged-in user |
| PATCH | `/api/auth/me` | Login | Change your name and/or email |
| POST | `/api/auth/forgot-password` | None | Email a password-reset link |
| POST | `/api/auth/reset-password` | None | Set a new password from the link |

### POST `/api/auth/register` → `201`
```json
{ "name": "Ama Mensah", "email": "ama@example.com", "password": "at-least-8-chars" }
```
Returns the user, `{"id": "...", "name": "Ama Mensah", "email": "ama@example.com"}`, and sets the session cookie.
Errors: `400` (missing name, bad email, password shorter than 8 characters); `409` (email already has an account).

### POST `/api/auth/login`
```json
{ "email": "ama@example.com", "password": "..." }
```
Returns the user and sets the cookie. A wrong email and a wrong password both give `401 Incorrect email or password`, so the form never reveals which emails have accounts.

### POST `/api/auth/logout`
Returns `{"status": "ok"}` and clears the cookie.

### GET `/api/auth/me`
Returns `{"id", "name", "email"}`, or `401` if the session is missing or expired.

### PATCH `/api/auth/me`
Send only the fields you want to change:
```json
{ "name": "New Name" }
{ "email": "new@example.com", "current_password": "..." }
```
- Changing the email needs `current_password`, otherwise you get `403`. A wrong password also gives `403`.
- `409`: another account already uses that email.
- Names can be up to 80 characters.
- Changing the email cancels any reset links already sent to the old address.

### POST `/api/auth/forgot-password`
```json
{ "email": "ama@example.com" }
```
Always returns `{"status": "ok"}`, whether or not the account exists. If it does exist, the server emails a link to `<dashboard>/reset-password?token=...`. The link works once and expires after 60 minutes, and the server sends at most one email per account per minute.

### POST `/api/auth/reset-password`
```json
{ "token": "from-the-email-link", "password": "new-password" }
```
Sets the new password, logs out every other device, logs this browser in and returns the user.
`400` if the link is invalid, expired or already used, or the password is too short.

---

## 3. Stock data

All of these need **Login**.

### GET `/api/inventory`
The latest count of every product, per camera.
```json
[
  { "node_id": "shelf-2", "name": "Epilim Chrono 500", "count": 2,
    "label_text": "Epilim Chrono 500", "updated_at": "2026-12-08T19:06:05+00:00" }
]
```
A product is **Low** at a count of 2 or fewer and **Out** at 0. The dashboard decides this (`LOW_STOCK` in `dashboard/lib/api.ts`), not the server.

### GET `/api/events?limit=50`
Stock changes, newest first. `limit` can be 1–500 (default 50).
```json
[
  { "id": "<reading_id>:Epilim Chrono 500", "node_id": "shelf-2", "name": "Epilim Chrono 500",
    "previous": 2, "current": 0, "delta": -2, "captured_at": "2026-12-08T19:03:03+00:00" }
]
```
A negative `delta` means items were taken; a positive one means items were added.

### GET `/api/nodes`
Every camera and its status.
```json
[
  {
    "node_id": "shelf-2",
    "number": 1,
    "name": "shelf-2",
    "added": true,
    "auto_added": true,
    "added_at": "2026-11-30T10:12:00+00:00",
    "last_seen": "2026-12-08T21:20:50+00:00",
    "last_contact": "2026-12-08T21:21:15+00:00",
    "online": true,
    "last_pick": { "id": "...", "at": "...", "source": "weight-sensor", "note": "" },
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
| `number` | Its camera number (Camera 1, 2, 3, …). Permanent and never reused. The list is sorted by it. |
| `added` | The camera has its own key. `false` means it still uses the shared token (older firmware). |
| `auto_added` | The board added itself when it first started up. |
| `last_seen` | Time of its last check-in or reading. `""` if it has never reported. |
| `last_contact` | The last time it reached the server in any way. |
| `online` | **On and connected now.** A board with live view counts as offline after 90 s of silence; one without live view after 7 minutes. The server works this out, so the viewer's clock doesn't matter. |
| `last_pick` | The latest pick event sent to it, or `null`. |
| `local_view_url` | Its fast video page, which only works on the same Wi-Fi network. |
| `wifi_ssid` | The Wi-Fi network the board is on, as it last reported |
| `board_clash` | Two MAC addresses if two boards reported under this camera ID in the last 2 hours. Their counts mix. |

---

## 4. Cameras (dashboard)

All need **Login**. Boards normally add themselves (see [`/api/cameras/enroll`](#post-apicamerasenroll)), so these are for naming cameras and managing their keys.

| Method | Path | What it does |
|---|---|---|
| POST | `/api/cameras` | Add a camera by hand (returns its key, once) |
| PATCH | `/api/cameras/{node_id}` | Rename it |
| POST | `/api/cameras/{node_id}/key` | Make a new key (the old one stops working at once) |
| DELETE | `/api/cameras/{node_id}` | Remove it |

### POST `/api/cameras` → `201`
```json
{ "name": "Front shelf", "node_id": "" }
```
Leave `node_id` empty to have one made from the name (for example `front-shelf`). Camera IDs use lowercase letters, numbers and dashes, up to 40 characters, and can't be only digits.
Returns `{"node_id": "front-shelf", "name": "Front shelf", "key": "sek_...", "number": 2}`. **The key is shown only in this reply.**
Errors: `400` (bad name or ID); `409` (that ID has already been added).

### PATCH `/api/cameras/{node_id}`
`{"name": "Back shelf"}` → `{"node_id", "name"}`. Names can be up to 60 characters. `404` if there's no such camera.

### POST `/api/cameras/{node_id}/key`
Returns `{"node_id", "key"}`. A board that added itself notices the old key has stopped working at its next check-in, and gets a new one by itself.

### DELETE `/api/cameras/{node_id}`
Removes the camera and its current counts, photos and red marks. Its past changes stay in `/api/events`, and any shelf it was assigned to is left without a camera. Returns `{"status": "ok"}`. A board that is still switched on adds itself again.

---

## 5. Shelves

All need **Login**. A shelf is a named place, optionally linked to one camera.

| Method | Path | What it does |
|---|---|---|
| GET | `/api/shelves` | List shelves, oldest first |
| POST | `/api/shelves` | Create a shelf → `201` |
| PATCH | `/api/shelves/{shelf_id}` | Rename it, or change its camera |
| DELETE | `/api/shelves/{shelf_id}` | Delete it → `204` |

```json
// POST /api/shelves
{ "name": "Pharmacy aisle 1", "node_id": "shelf-2" }
// reply
{ "id": "6750...", "name": "Pharmacy aisle 1", "node_id": "shelf-2", "created_at": "..." }
```
- In PATCH, `"node_id": null` removes the camera from the shelf.
- `409`: the name is already used, or the camera is already on another shelf.
- Deleting a shelf keeps its stock; the stock just shows under the camera ID again.

---

## 6. Settings

| Method | Path | Auth | What it does |
|---|---|---|---|
| GET | `/api/settings` | Login | `{"keep_images_days": 365}` |
| PATCH | `/api/settings` | Login | `{"keep_images_days": 90}` (1–3650 days) |

Boards receive these settings with their next check-in, within 5 minutes.

---

## 7. Shelf view: photos and red marks

| Method | Path | Auth | What it does |
|---|---|---|---|
| GET | `/api/shelf-views` | Login | Per camera: the photo to show, red marks and what was taken |
| GET | `/api/photos/{reading_id}` | Login | A shelf photo (JPEG) |
| GET | `/api/photos/{reading_id}/compare` | Login | How this photo was compared with the one before (JPEG, for checking a mark) |
| POST | `/api/nodes/{node_id}/removals/seen` | Login | Mark this camera's red marks as seen |

### GET `/api/shelf-views`
```json
[
  {
    "node_id": "shelf-2",
    "photo": { "reading_id": "...", "captured_at": "...", "url": "/api/photos/..." },
    "newer_photo_waiting": false,
    "marks": [ { "id": "...", "box": [120, 340, 260, 610], "label": "Epilim Chrono 500", "captured_at": "..." } ],
    "removals": [ { "id": "...", "name": "Epilim Chrono 500", "taken": 2, "previous": 2, "current": 0, "captured_at": "..." } ]
  }
]
```
- `box` is `[x0, y0, x1, y1]` on a scale of 0–1000 across the photo's width and height.
- While a camera has unseen removals, its photo stays on the one where they were spotted, and `newer_photo_waiting` is `true`.
- The server keeps the 5 newest photos per camera, plus any photo that an unseen mark is drawn on.

### POST `/api/nodes/{node_id}/removals/seen`
Returns `{"status": "ok", "marked": 2}`. The photo then moves on to the newest one.

### GET `/api/photos/{reading_id}/compare`
`404` if the earlier photo is no longer kept; `503` if OpenCV isn't available on the server.

---

## 8. Pick events: count now

A **pick event** means "someone just took something from this shelf, count it now". Anything can send one: a weight or door sensor, a till, a script, another app, or the dashboard's **Count now** button.

With `COUNT_MODE=pick` in the board's `.env`, the board counts **only** when a pick event arrives, plus once when it starts up. With `COUNT_MODE=auto` it also checks the shelf every `CAPTURE_INTERVAL_SECONDS` (180 s by default).

### POST `/api/nodes/{node_id}/pick` → `202`

**Auth:** `Authorization: Bearer <shared device token or the camera's key>`, **or** a dashboard login cookie.

```json
{ "source": "weight-sensor", "note": "optional, up to 200 characters" }
```
The body is optional. `source` is up to 60 characters and is shown on the dashboard.

Reply:
```json
{
  "status": "queued",
  "pick_id": "a258f4c7d4ee40b6a1706a52a7a48445",
  "camera_online": true,
  "message": "The camera will count within a few seconds; the result shows on the dashboard in about a minute."
}
```
Errors: `401` (no token, or the wrong token); `404` (no camera with that ID).

**What happens next:**
1. The server saves the event and wakes up the board's open `/live/wait` request at once, so the board hears about it within about a second.
2. The board takes a photo, waits 10 seconds for the hand to leave, takes a second photo, and counts it with OpenAI.
3. The new counts arrive through `/readings`, and the dashboard shows them about a minute after the pick.

**Details:**
- If the camera is offline, the event waits on the server and is delivered when the board reconnects, or with its next check-in.
- Several picks before the board gets to them become one count, because one photo covers them all.
- If the shelf is still moving or live view is open, the board keeps the event and tries again 30 s later.

**Examples**
```bash
curl -X POST https://shelfeye-server.onrender.com/api/nodes/1/pick \
  -H "Authorization: Bearer $SHELFEYE_DEVICE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"source": "weight-sensor"}'
```
```js
// JavaScript (Node, a server, or an app that can keep the token secret)
await fetch("https://shelfeye-server.onrender.com/api/nodes/1/pick", {   // Camera 1
  method: "POST",
  headers: { Authorization: `Bearer ${process.env.SHELFEYE_DEVICE_TOKEN}`, "Content-Type": "application/json" },
  body: JSON.stringify({ source: "till" }),
});
```
```cpp
// From another ESP32 (a sensor board)
HTTPClient http;
http.begin("https://shelfeye-server.onrender.com/api/nodes/1/pick");  // Camera 1
http.addHeader("Authorization", "Bearer " + deviceToken);
http.addHeader("Content-Type", "application/json");
http.POST("{\"source\":\"weight-sensor\"}");
http.end();
```
> Don't put the device token in a web page or mobile app that other people use, because they could read it there. From a browser, use the dashboard's login cookie instead.

### GET `/api/nodes/{node_id}/picks?limit=20`
**Login.** The latest pick events for this camera, newest first (`limit` up to 100):
```json
[ { "id": "...", "at": "2026-12-08T21:30:00+00:00", "source": "weight-sensor", "note": "", "node_id": "shelf-2" } ]
```

---

## 9. Live view

The board can't be reached from the internet, so it comes to the server instead. Video goes **board → server → viewer**:

| Method | Path | Auth | Who calls it |
|---|---|---|---|
| GET | `/api/nodes/{node_id}/stream` | Login | **Viewer.** An MJPEG stream (`multipart/x-mixed-replace; boundary=FRAME`). Put it straight into an `<img src>`. |
| GET | `/api/nodes/{node_id}/live/wait` | Device | **Board.** Held open for up to 25 s. Answers at once when someone opens the stream or a pick event arrives. |
| WS | `/api/nodes/{node_id}/live/ws` | Device (header) | **Board.** Sends JPEG frames as binary messages. The server replies `{"watching": false}` when the last viewer leaves. |
| POST | `/api/nodes/{node_id}/live/frame` | Device | **Board (fallback / Pi).** One JPEG per request (max 2 MB). The reply is `{"watching": true\|false}`. |

`/live/wait` reply:
```json
{ "watching": false, "count": true, "pick": { "id": "...", "source": "weight-sensor" },
  "wifi": { "id": "...", "ssid": "Pharmacy-WiFi", "password": "..." } }
```
- `watching: true` → start streaming.
- `count: true` → a pick event: count now.
- `wifi` (only when there is one) → a new network to switch to (see [Camera Wi-Fi](#12-camera-wi-fi)).

**Notes:**
- The first frame can take up to 2 minutes if the board is in the middle of a count. The stream ends if no frame arrives in that time, or if frames stop for 15 s.
- Counting pauses while anyone is watching. The board ends live view by itself after 10 minutes.
- Frames are only held in the server's memory, so run the server with **one worker**.

**Local view (same Wi-Fi, no server):** the board also serves `http://<board IP>/?key=...`, the "Fast local view" link from `/api/nodes`. That page has Turn left / Turn right buttons (`/rotate?key=...&turn=left|right`), and the video is at `http://<board IP>:81/stream?key=...`.

---

## 10. Chat assistant

### POST `/api/assistant/chat`
**Login.** Answers questions about the stock, using OpenAI with the live inventory and history.
```json
{ "messages": [
  { "role": "user", "content": "What is running low?" },
  { "role": "assistant", "content": "..." },
  { "role": "user", "content": "And what was taken today?" }
] }
```
Reply: `{"reply": "..."}`.

**Limits:**
- The last message must come from the user, and be up to 1,500 characters.
- Up to 16 messages are used.
- Up to 20 questions per user per minute; beyond that you get `429`.

Errors: `503` (no `OPENAI_API_KEY` on the server); `502` (OpenAI couldn't be reached).
The assistant only ever sees inventory, events, shelves and camera data, never accounts or passwords.

---

## 11. Board endpoints (called by the ESP32 / Raspberry Pi)

All of these are **Device** endpoints. The board firmware already calls them; you only need this section if you build a new kind of device.

| Method | Path | When the board calls it |
|---|---|---|
| POST | `/api/cameras/enroll` | First start-up (shared token): get its own camera ID and key |
| POST | `/api/nodes/{node_id}/heartbeat` | Every 5 minutes |
| POST | `/api/nodes/{node_id}/readings` | After each count |
| POST | `/api/nodes/{node_id}/readings/{reading_id}/photo` | After each count: the counted photo |
| GET / WS / POST | `/api/nodes/{node_id}/live/...` | Always waiting / streaming (see [Live view](#9-live-view)) |
| POST | `/api/nodes/{node_id}/wifi/result` | After trying a new network from the Settings page (see [Camera Wi-Fi](#12-camera-wi-fi)) |

### POST `/api/cameras/enroll`
**Auth:** the shared device token only.
```json
{ "board_id": "D8:85:AC:DF:A7:80", "node_id": "shelf-2" }
```
- `board_id` is the board's MAC address, and is required.
- `node_id` is optional: the ID the board would like.

Reply: `{"node_id": "shelf-2", "name": "shelf-2", "key": "sek_...", "number": 1}`.

How the ID is chosen:
- A board that enrolled before gets a new key for **the same** camera, and keeps its number.
- A new board gets the next camera number.
- A requested ID that's only digits is ignored, because those are kept for camera numbers.
- If another board already uses the ID it asked for, it gets a different one (for example `shelf-2-a780`). Two boards never share an ID.

The board keeps the key in its own memory (NVS), so the key survives re-flashing.

### POST `/api/nodes/{node_id}/heartbeat`
```json
{ "live_view": true, "local_ip": "192.168.43.100", "local_view_key": "...", "wifi_ssid": "gogoplus" }
```
Reply:
```json
{ "status": "ok", "settings": { "keep_images_days": 365 }, "count": false }
```
- `count: true` means a pick event was waiting: count now.
- A `wifi` object appears when a new network is waiting, the same as in `/live/wait`. A `401` reply tells a self-enrolled board to enroll again.

### POST `/api/nodes/{node_id}/readings`
A full snapshot of the shelf after a count. Every product the camera sees is listed, so products left out are removed from the inventory.
```json
{
  "reading_id": "8f0c3c2e-...",
  "captured_at": "2026-12-08T19:03:03+00:00",
  "image": "",
  "items": [ { "name": "Epilim Chrono 500", "count": 0, "label_text": "" } ],
  "changes": [ { "name": "Epilim Chrono 500", "previous": 2, "current": 0, "delta": -2 } ],
  "changed_grid": "0001100...",
  "grid_w": 32,
  "grid_h": 24
}
```
- The reply is `{"status": "ok"}`, or `{"status": "duplicate"}` if this `reading_id` already arrived. Boards keep unsent readings and retry them, so sending the same reading twice is safe.
- `changed_grid` marks which cells of the picture changed since the last count (`"1"` = changed). The server uses it for red marks only when it has no photos to compare.

### POST `/api/nodes/{node_id}/readings/{reading_id}/photo?captured_at=...`
- The body is the raw JPEG (`Content-Type: image/jpeg`), up to 4 MB.
- The server compares it with the previous photo (OpenCV and a box detector) to place the red marks.
- Errors: `400` if it isn't a JPEG; `413` if it's too large.

---

## 12. Camera Wi-Fi

Moves cameras to a different Wi-Fi network from the dashboard's Settings page.

| Method | Path | Auth | What it does |
|---|---|---|---|
| GET | `/api/wifi` | Login | Per camera: the network it's on, and the latest change sent to it |
| POST | `/api/wifi` | Login | Send a new network to one camera or all of them → `202` |
| DELETE | `/api/wifi/{node_id}` | Login | Cancel a change the camera hasn't picked up yet |
| POST | `/api/nodes/{node_id}/wifi/result` | Device | **Board.** Reports whether the switch worked |

### POST `/api/wifi` → `202`
```json
{ "ssid": "Pharmacy-WiFi", "password": "8-to-63-chars", "node_ids": [] }
```
- `node_ids` takes camera IDs or numbers, for example `["1", "3"]`.
- Leave `node_ids` empty to send the network to **every** camera.
- Leave `password` empty for an open network.

Reply: `{"status": "queued", "node_ids": ["shelf-2"]}`.
Errors: `400` (name missing or over 32 characters; password not 8–63 characters); `404` (unknown camera).

### GET `/api/wifi`
```json
[ { "node_id": "shelf-2", "number": 1, "name": "shelf-2", "online": true, "current_ssid": "gogoplus",
    "update": { "id": "...", "ssid": "Pharmacy-WiFi", "status": "applied", "error": "",
                "requested_at": "...", "requested_by": "Ama", "finished_at": "..." } } ]
```

| `status` | Meaning |
|---|---|
| `pending` | Waiting for the camera (it's offline). Can still be cancelled. |
| `sent` | The camera has it and is trying it |
| `applied` | Connected, and the camera reached the server from the new network |
| `failed` | It didn't work. The camera went back to its previous network, and `error` says why. |
| `no_answer` | Sent over 3 minutes ago with no result |

The password is never returned by any endpoint.

**What happens:**
1. The network reaches the camera within seconds, in the reply to its open `/live/wait` request (as `"wifi": {"id", "ssid", "password"}`), or with its next check-in. **The server deletes the password from the database at that moment.**
2. The camera tries the network for 30 s, then checks that it can reach the server from there.
3. If both work, it keeps the network in its memory, so it survives restarts. If not (wrong password, out of range, no internet), it rejoins the previous network.
4. Either way it reports the result to `/wifi/result`: `{"id", "ok", "ssid", "error"}`.

The network in the board's settings file (`WIFI_SSID` / `WIFI_PASSWORD` in `.env`) always stays as a fallback. If the new network disappears, the camera rejoins that one by itself. Uploading a settings file with a different `WIFI_SSID` makes the board forget the network set from the dashboard.

---

## 13. Status codes

| Code | Meaning |
|---|---|
| 200 / 201 / 202 / 204 | OK / created / accepted (pick queued) / deleted |
| 400 | Something in the request is wrong. `detail` says what. |
| 401 | Not logged in, session expired, or a wrong or missing device token or camera key |
| 403 | Logged in, but the current password is wrong or missing (changing your email) |
| 404 | No such camera, shelf or photo |
| 409 | Already exists (email, camera ID, shelf name), or the camera is already on another shelf |
| 413 | Photo over 4 MB |
| 429 | Too many chat questions; wait a minute |
| 502 / 503 | OpenAI unreachable / a server feature isn't configured |

---

## 14. All endpoints at a glance

| # | Method | Path | Auth |
|---|---|---|---|
| 1 | POST | `/api/auth/register` | None |
| 2 | POST | `/api/auth/login` | None |
| 3 | POST | `/api/auth/logout` | Login |
| 4 | GET | `/api/auth/me` | Login |
| 5 | PATCH | `/api/auth/me` | Login |
| 6 | POST | `/api/auth/forgot-password` | None |
| 7 | POST | `/api/auth/reset-password` | None |
| 8 | GET | `/api/inventory` | Login |
| 9 | GET | `/api/events` | Login |
| 10 | GET | `/api/nodes` | Login |
| 11 | POST | `/api/cameras` | Login |
| 12 | PATCH | `/api/cameras/{node_id}` | Login |
| 13 | POST | `/api/cameras/{node_id}/key` | Login |
| 14 | DELETE | `/api/cameras/{node_id}` | Login |
| 15 | GET | `/api/shelves` | Login |
| 16 | POST | `/api/shelves` | Login |
| 17 | PATCH | `/api/shelves/{shelf_id}` | Login |
| 18 | DELETE | `/api/shelves/{shelf_id}` | Login |
| 19 | GET | `/api/settings` | Login |
| 20 | PATCH | `/api/settings` | Login |
| 21 | GET | `/api/shelf-views` | Login |
| 22 | GET | `/api/photos/{reading_id}` | Login |
| 23 | GET | `/api/photos/{reading_id}/compare` | Login |
| 24 | POST | `/api/nodes/{node_id}/removals/seen` | Login |
| 25 | POST | `/api/nodes/{node_id}/pick` | Device or Login |
| 26 | GET | `/api/nodes/{node_id}/picks` | Login |
| 27 | GET | `/api/nodes/{node_id}/stream` | Login |
| 28 | POST | `/api/assistant/chat` | Login |
| 29 | POST | `/api/cameras/enroll` | Device (shared token) |
| 30 | POST | `/api/nodes/{node_id}/heartbeat` | Device |
| 31 | POST | `/api/nodes/{node_id}/readings` | Device |
| 32 | POST | `/api/nodes/{node_id}/readings/{reading_id}/photo` | Device |
| 33 | GET | `/api/nodes/{node_id}/live/wait` | Device |
| 34 | WS | `/api/nodes/{node_id}/live/ws` | Device |
| 35 | POST | `/api/nodes/{node_id}/live/frame` | Device |
| 36 | GET | `/api/wifi` | Login |
| 37 | POST | `/api/wifi` | Login |
| 38 | DELETE | `/api/wifi/{node_id}` | Login |
| 39 | POST | `/api/nodes/{node_id}/wifi/result` | Device |
