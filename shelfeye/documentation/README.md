# ShelfEye documentation

ShelfEye counts medicine boxes on a shelf with a camera and shows the stock on a web dashboard.

| Part | Where it runs | Address |
|---|---|---|
| Camera board | DFRobot ESP32-S3 (or a Raspberry Pi) on the shelf | Local Wi-Fi |
| Server (API) | FastAPI on Render | `https://shelfeye-server.onrender.com` |
| Database | MongoDB | (connection string in the server's `MONGODB_URI`) |
| Dashboard | Next.js on Vercel | `https://shelfeye-gogoplus.vercel.app` |
| Counting | OpenAI vision model, called by the board | — |

## Documents

- **[API.md](API.md)**: every server endpoint, with authentication, request and response examples, and error codes.

## Cameras are numbered

Each camera gets a permanent number (Camera 1, 2, 3, …) when it first joins, and the dashboard shows it. Numbers work in place of camera IDs in every endpoint (`/api/nodes/1/...`), and they're never reused.

## How a count flows

```
 pick event ──► Server ──(answers the board's open /live/wait)──► Board
 (sensor, till,                                                      │
  "Count now")                                       photo ─► wait 10 s ─► photo
                                                                     │
                                                         OpenAI counts the boxes
                                                                     │
 Dashboard ◄── MongoDB ◄── Server ◄── /readings + /photo ◄───────────┘
 (Inventory, Activity, Shelf view with red marks)
```

1. **Trigger.** Something sends `POST /api/nodes/{camera}/pick`. With `COUNT_MODE=auto` on the board, a visible change in the shelf also starts a count, checked every 180 s.
2. **Capture.** The board takes a photo, waits 10 s for the hand to leave, and checks that the shelf has settled.
3. **Count.** The board sends the photo to OpenAI, which returns the product names and counts.
4. **Report.** The board posts the reading (counts and changes) and the photo to the server, which stores them in MongoDB.
5. **Show.** The dashboard reloads its data every 10 s:
    - Inventory and Activity update;
    - the Shelf view draws red marks where boxes were taken;
    - the top bar shows each camera as **Online** or **Offline**.

## Settings at a glance

**Board:** `device/esp32s3/data/.env`. Upload it with `python -m platformio run -t uploadfs`; uploading resets the board's saved counts.

| Setting | Meaning |
|---|---|
| `COUNT_MODE` | `pick` = count only on pick events (plus once at start-up); `auto` = also check every `CAPTURE_INTERVAL_SECONDS` |
| `CATALOG` | The products expected on this shelf |
| `ROTATE` | Picture rotation: 0 / 90 / 180 / 270 |
| `LIVE_VIEW`, `LOCAL_VIEW` | Video through the server, and on the same Wi-Fi |
| `WIFI_SSID`, `WIFI_PASSWORD` | The board's Wi-Fi network. A network sent from **Settings → Camera Wi-Fi** is tried first, and this one stays as the fallback. |
| `OPENAI_API_KEY`, `SHELFEYE_DEVICE_TOKEN` | Secrets: never share these |

**Server:** environment variables on Render.

| Variable | Meaning |
|---|---|
| `MONGODB_URI` | The database connection string |
| `SHELFEYE_DEVICE_TOKEN` | The shared token boards use to add themselves |
| `OPENAI_API_KEY` | Used by the chat assistant |
