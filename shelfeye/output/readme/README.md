# ShelfEye

**Camera-based stock checks for pharmacy shelves.** ShelfEye counts visible products, records stock changes, and shows staff which shelves need attention.

<img src="shelfeye/Shelfeye.jpg" alt="Pharmacy aisle with stocked shelves on both sides" width="760">

## The problem

A shelf can run out of a product between manual stock checks. Staff may only notice when a customer asks for it. Walking the aisles takes time, and a count written down earlier can quickly go stale.

ShelfEye gives staff a shared view of what's visible on each shelf, when it was last counted, and what needs restocking. If a count drops from **6 boxes to 2**, the dashboard shows the new count, flags low stock, and records the change in **Activity**. A staff member can see which shelf needs attention before doing another round of manual checks.

## What staff can do

| Dashboard area | What it shows |
|---|---|
| **Inventory** | Product counts by shelf or node, restocking status, and the time of the last reading |
| **Activity** | Stock increases and decreases over time |
| **Shelf view** | Uploaded shelf photos, with markers for possible removals and a way to mark them as seen |
| **Nodes** | Camera check-in status and live views for connected nodes |
| **Chat** | Answers to questions about stock, recent activity, and node status |

## ShelfEye in practice

| Live shelf view | Prototype setup | Assembled hardware |
| --- | --- | --- |
| ![ShelfEye live view showing medicine boxes on a shelf](shelfeye/images/ESP32_2MP-Cam.png) | ![ShelfEye prototype setup with camera boards and a Raspberry Pi](shelfeye/images/Setup_Image_1.jpg) | ![Assembled ShelfEye hardware](shelfeye/images/Component-Built.jpg) |

| Camera enclosure | Front casing | Back casing |
| --- | --- | --- |
| ![Render of the ShelfEye camera enclosure](shelfeye/images/casing.png) | ![Front of the ShelfEye camera casing](shelfeye/images/Front_Casing.png) | ![Back of the ShelfEye camera casing](shelfeye/images/Back_Casing.png) |

**Component breakdown**

![Itemized view of the ShelfEye components](shelfeye/images/Itemized.png)

[Browse project images](shelfeye/images/).

## How it works

```mermaid
flowchart LR
    A["ESP32-S3 or Raspberry Pi"] -->|Shelf photo| B["OpenAI vision"]
    B -->|Product names and counts| A
    A -->|Readings and check-ins| C["FastAPI backend"]
    C -->|Inventory and activity| D["MongoDB"]
    C -->|Stock data and live video| E["Next.js dashboard"]
    F["iWFCam camera"] -->|Local video| G["Relay"]
    G -->|Live frames| C
```

1. A counting node captures a shelf image on its configured schedule or when a supported pick event requests a count.
2. The device checks for movement before submitting an image for analysis. OpenAI returns product names and counts from what's visible.
3. The device compares the result with the previous count and sends a reading to ShelfEye. If the network is down, it queues the reading for retry.
4. The backend updates the inventory and stock history. The dashboard also shows the last check-in, so staff can distinguish a recent reading from an offline node.

A camera can only count products it can see. ShelfEye works best with steady mounting, even lighting, and labels facing the camera.

## Hardware and software

- **ESP32-S3** firmware supports the DFRobot and generic camera-board profiles. It handles shelf counting and live view, with pick-triggered counts on supported configurations.
- **Raspberry Pi** runs a Python camera client with automatic counts and live view.
- **iWFCam** uses a relay on the same local network. The [Node-13 integration](shelfeye/device/iwfcam-rtsp-main/README.md) includes the Pi relay and the optional local RTSP bridge.
- **FastAPI and MongoDB** handle the API, camera enrollment, accounts, inventory, and activity. **Next.js** serves the dashboard.

## Run it locally

Start MongoDB and follow the [backend setup](shelfeye/server/README.md#local-startup). In a separate PowerShell window, start the dashboard from the repository root:

```powershell
cd shelfeye/dashboard
npm ci
npm run dev
```

Open `http://localhost:3000`. For a backend running at another address, set `SHELFEYE_API_URL` using [the dashboard environment example](shelfeye/dashboard/.env.example).

Keep deployments private until you restrict registration and device-management permissions. Use environment files or your hosting platform's secret settings for credentials.

## Project files

| Path | Where it runs or is used |
|---|---|
| [`shelfeye/server/`](shelfeye/server/README.md) | **Render.** Complete FastAPI backend, including dependencies, MongoDB integration, model files, and the firewall policy API. |
| [`shelfeye/dashboard/`](shelfeye/dashboard/) | **Vercel.** Next.js web dashboard and the API proxy to Render. |
| [`shelfeye/device/esp32s3/`](shelfeye/device/esp32s3/README.md) | **ESP32-S3 boards.** Camera firmware and flashing tools. |
| [`shelfeye/device/shelfeye_device/`](shelfeye/device/shelfeye_device/) | **Raspberry Pi.** ShelfEye counting client and optional iWFCam RTSP relay. |
| [`shelfeye/device/iwfcam-rtsp-main/`](shelfeye/device/iwfcam-rtsp-main/README.md) | **Local camera network.** Node-13 Pi relay, Go RTSP bridge, and original iWFCam references. |
| [`shelfeye/device/firewall-service/`](shelfeye/device/firewall-service/README.md) | **Windows hotspot PC.** Applies the approved firewall rule and reports its state to Render. |
| [`shelfeye/documentation/`](shelfeye/documentation/) | API reference, startup guides, and test reports. |
| [`shelfeye/images/`](shelfeye/images/) and [`Casing/`](Casing/) | ShelfEye hardware images and enclosure designs. |

Use the [Render configuration reference](shelfeye/server/README.md#render-configuration-reference) for the backend root directory, build command, and start command.

## Documentation

- [API reference](shelfeye/documentation/API.md) and [PDF edition](shelfeye/documentation/ShelfEye_Documentation.pdf)
- [ESP32-S3 firmware and flashing](shelfeye/device/esp32s3/README.md)
- [Raspberry Pi setup](shelfeye/documentation/ShelfEye_Raspberry_Pi_Node_12_Setup.pdf)
- [Why the iWFCam needs a relay](shelfeye/documentation/ShelfEye_iWFCam_Node_13_Relay.md)
- [Windows firewall startup guide](shelfeye/documentation/ShelfEye_Windows_Firewall_Startup_Guide.md)
