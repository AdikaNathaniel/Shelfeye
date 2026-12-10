# ShelfEye setup and development

ShelfEye gives pharmacy teams a view of what is on the shelf between manual stock checks. This guide covers running the backend and dashboard, testing a count with a photo, and connecting hardware.

## Run ShelfEye locally

You need Python, a MongoDB connection, and Node.js 20.9 or later. An OpenAI API key is required for photo counting and for the dashboard chat assistant. The dashboard can load with the backend and MongoDB before any camera is connected.

The copy commands are for a fresh setup. If you already have a configuration file, edit that copy in place.

### 1. Start the backend

From the `shelfeye` directory, run these commands in a terminal.

```bash
cd server
python -m pip install -r requirements.txt
cp .env.example .env
```

In `server/.env`, set `MONGODB_URI` and choose a strong random `SHELFEYE_DEVICE_TOKEN`. Use the same shared token in your device configuration so a new camera can enroll. Set `OPENAI_API_KEY` on the server if you want to use the chat assistant.

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

FastAPI serves its interactive API reference at `http://localhost:8000/docs`. MongoDB stores users, stock counts, activity, node status, and shelf photos. Run a single backend process for live view because it relays frames in memory.

### 2. Start the dashboard

Open a second terminal in the `shelfeye` directory.

```bash
cd dashboard
npm ci
cp .env.example .env.local
npm run dev
```

On PowerShell you can use `Copy-Item .env.example .env` and `Copy-Item .env.example .env.local` in the corresponding directories.

Open `http://localhost:3000` and create a local test account. The dashboard forwards `/api/*` to the backend URL in `SHELFEYE_API_URL`. The default is `http://localhost:8000`.

### 3. Test a shelf count with a photo

You can test the rest of the pipeline before connecting a camera. Run these commands from the `shelfeye` directory.

```bash
cd device
python -m pip install -r requirements.txt
cp shelfeye.env.example shelfeye.env
cp catalog.example.json catalog.json
```

Edit `shelfeye.env` and set the following values.

| Setting | Local test value |
|---|---|
| `SHELFEYE_NODE_ID` | An unused ID such as `shelf-demo` |
| `SHELFEYE_SERVER_URL` | `http://127.0.0.1:8000` |
| `SHELFEYE_DEVICE_TOKEN` | The shared token from `server/.env` |
| `OPENAI_API_KEY` | The OpenAI key you want to use for the device's image analysis |
| `SHELFEYE_DATA_DIR` | `./shelfeye-data` |
| `SHELFEYE_CATALOG` | `./catalog.json` |

```bash
python -m shelfeye_device --config shelfeye.env --image path/to/shelf-photo.jpg
```

Run it with a second photo of the same shelf after removing an item. Check **Inventory** for the new count and **Activity** for the change. The stock changes originate from counted photos, so test with well-lit images and visible labels.

## Connect camera hardware

When a physical device runs on a different machine from the backend, use a backend URL reachable from that device. For a private LAN test, bind Uvicorn to the server machine's LAN IP and use that address in the device config. For a hosted setup, use your backend's HTTPS URL. Keep the server behind private access during testing.

### ESP32-S3 with PlatformIO

The firmware has profiles for the DFRobot camera board (`dfrobot`) and a generic ESP32-S3 CAM pin layout (`esp32s3cam`). Choose the profile that matches your board. Read the [ESP32-S3 firmware guide](device/esp32s3/README.md) and [board flashing guide](documentation/ShelfEye_ESP32S3_12_Board_Flashing_Guide.docx) before provisioning.

From `shelfeye/device/esp32s3`, copy `.env.example` to `data/.env`, then fill in Wi-Fi and server settings. On a fresh DFRobot board, use a unique device ID and point `--port` at its actual USB serial port.

```powershell
Copy-Item .env.example data/.env
python flash.py --id shelf-demo --env dfrobot --port COM6
```

The example uses `COM6`. Check available ports with `python -m platformio device list`. `flash.py` uploads firmware and a filesystem image. On an existing board, use the firmware-only upload described in the firmware guide if you want to keep its saved settings and local data.

### Raspberry Pi

Use a Pi with a supported camera and internet access. A Pi Zero W or Zero 2 W has built-in Wi-Fi. An original Pi Zero needs a compatible network adapter, and early board revisions need a camera that matches their available ports. See the [Raspberry Pi setup guide](documentation/ShelfEye_Raspberry_Pi_Node_12_Setup.pdf).

Check whether the Pi detects its ribbon-cable camera before starting ShelfEye.

```bash
rpicam-hello --list-cameras
```

The Pi runs the `shelfeye` systemd service. Confirm it is active and inspect recent check-in and count logs.

```bash
sudo systemctl status shelfeye --no-pager
sudo journalctl -u shelfeye -n 40 --no-pager
```

### iWFCam

The iWFCam integration uses a relay on the camera's local network. In the project setup it appears as **Node-13** and provides live video. A Windows or Intel mini PC can host the relay, while the DFRobot relay is a firmware trial with a lower measured frame rate. See the [iWFCam relay guide](documentation/ShelfEye_iWFCam_Node_13_Relay.md) for the feed path and host options.

## Count quality and device behavior

- Mount the camera firmly and keep labels facing it. Use even lighting and cover a shelf area small enough for the labels to stay legible.
- Counts represent visible stock. Products behind the front row or obscured by glare may be missed.
- ESP32-S3 can count on a schedule and after a pick event. In pick-only mode, it counts at startup and on requested picks. The Pi client currently uses automatic counts.
- Devices queue readings that cannot be uploaded. Browser live view needs an active device connection.
- A device ID such as `shelf-demo` identifies stored readings. The server assigns the numbered dashboard label separately during enrollment.

## Deployment and credentials

The current registration flow gives every signed-in account access to the same dashboard data. Keep deployments private until registration is restricted and device management is limited to authorized operators.

Keep OpenAI keys, MongoDB credentials, the shared device token, and camera keys in local configuration or deployment secrets. The device sends shelf images to OpenAI for counting. If you enable the chat assistant, the backend sends relevant ShelfEye data to OpenAI to answer questions.

## Reference

- [Project photos and diagrams](../Images/)
- [API reference in Markdown](documentation/API.md)
- [API reference in PDF](documentation/ShelfEye_Documentation.pdf)
- [Board setup and flashing](device/esp32s3/README.md)
- [iWFCam video relay guide in PDF](documentation/ShelfEye_iWFCam_Node_13_Relay.pdf)
